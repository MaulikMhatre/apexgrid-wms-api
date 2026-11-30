# Warehouse Management System (WMS) — End-to-End System Design

## 1. Executive Summary & Architectural Philosophy

This document defines the complete architecture, data model, concurrency guarantees, API contracts, real-time synchronization strategy, testing approach, and deployment topology for the **5×5 Automated Warehouse Management System (WMS)**.

### Core Engineering Principles
1. **Database as Single Source of Truth:** Real-time channels (WebSockets) accelerate UI updates, while PostgreSQL/SQLite ACID transactions, pessimistic row-level locking (`select_for_update`), and schema constraints guarantee data integrity under concurrent technician operations.
2. **Backend-Enforced RBAC:** Every role boundary (`Admin`, `Auditor`, `Technician`) is strictly enforced at the Django REST Framework (DRF) permission layer and mirrored in the React + TypeScript UI.
3. **Deterministic & Transparent State Lifecycle:** Pallets are never silently deleted upon unloading; they transition to an `UNLOADED` state with explicit `loaded_at` and `unloaded_at` timestamps alongside an immutable movement audit log (`PalletMovement`).
4. **Resilient Real-Time Sync (< 5s SLA):** A hybrid **WebSocket push + 3-second polling fallback** ensures multi-session state consistency well inside the 5-second requirement, even on free-tier hosting with intermittent connection drops.

---

## 2. System Architecture & Repository Topology

The solution is split into **two public GitHub repositories**, each rooted at its top-level directory for deterministic evaluation:

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        Browser Clients (Desktop & Mobile)               │
│                 React 18 + TypeScript + UI Component Library            │
│   ┌───────────────┐  ┌───────────────┐  ┌────────────┐  ┌───────────┐   │
│   │ Warehouse Map │  │ Load / Unload │  │  Auditor   │  │   Admin   │   │
│   │   (5x5 Grid)  │  │    Dialogs    │  │ Dashboard  │  │   Users   │   │
│   └───────┬───────┘  └───────┬───────┘  └─────┬──────┘  └─────┬─────┘   │
└───────────┼──────────────────┼────────────────┼───────────────┼─────────┘
            │ HTTPS REST (JSON)                 │ WSS / WS (Realtime)
            ▼                                   ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                     Django + DRF + Channels (ASGI)                      │
│   ┌───────────────────────────┐   ┌─────────────────────────────────┐   │
│   │  Auth & RBAC Middleware   │   │   WebSocket State Broadcaster   │   │
│   │ (Admin/Auditor/Technician)│   │  (Revision-tagged state events) │   │
│   └─────────────┬─────────────┘   └────────────────▲────────────────┘   │
│                 ▼                                  │                    │
│   ┌────────────────────────────────────────────────┴────────────────┐   │
│   │            Warehouse Domain Service Layer (Atomic)              │   │
│   │   load_pallet()  |  unload_pallet()  |  compute_dashboard()     │   │
│   └─────────────────────────────┬───────────────────────────────────┘   │
└─────────────────────────────────┼───────────────────────────────────────┘
                                  │ ACID Transactions + Row Locks
                                  ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                        Persistent Relational DB                         │
│        Local Evaluation: SQLite (SQLITE_PATH) | Hosted: PostgreSQL      │
└─────────────────────────────────────────────────────────────────────────┘
```

### Repository Split
* **API Repository (`wms-api`):** Django, Django REST Framework, Django Channels (ASGI via Daphne/Uvicorn), SQLite/PostgreSQL adapters, idempotent management commands (`seed_demo`), and `evaluation.json`.
* **UI Repository (`wms-ui`):** React, TypeScript, Vite (or CRA), Tailwind/component library, WebSocket + polling state manager, Playwright E2E test suite, and primary root documentation (`README.md`, `DESIGN.md`, `AI_USAGE.md`).

---

## 3. Domain Rules, Input Specification & Uniqueness Guarantees

### 3.1 Physical Grid Topology
* **Dimensions:** 5 Columns (`A`–`E`) × 5 Rows (`1`–`5`) = **25 cells**.
* **Transfer Point (`A1`):** Transient entry/exit cell. Never holds stored inventory. Unloading returns a pallet to `A1` and immediately removes it from active warehouse stock without a separate tray-clear operation.
* **Storage Locations (`A2`–`E5`, `B1`–`E1`):** **24 discrete storage cells**, each capable of storing at most **1 active pallet** at any point in time.
* **Shuttle (`SH-01`):** Single logical shuttle entity persisted in the database (`identifier`, `status`, `battery_pct`, `last_location_code`, `updated_at`). Operations execute immediately without artificial movement delays.

### 3.2 Load Dialog Input Specification
When a `Technician` or `Admin` initiates a **Load** operation, the UI collects and validates five required fields (plus an optional client-generated idempotency key):

| Field | Type | Validation Rules | Example |
| :--- | :--- | :--- | :--- |
| `pallet_number` | `string` | Required, trimmed, non-empty, max 64 chars, uppercase normalized (`^[A-Z0-9-_]+$`). Must be **unique among currently `STORED` pallets**. | `PLT-2026-001` |
| `barcode` | `string` | Required, trimmed, non-empty, max 128 chars. Allowed to repeat across pallets (represents SKU/batch barcode). | `8901234567890` |
| `item_name` | `string` | Required, trimmed, non-empty, max 120 chars. | `Hydraulic Valve Assembly` |
| `quantity` | `integer` | Required, strict positive integer (`>= 1`, `<= 1,000,000`). | `48` |
| `destination_location` | `string` | Required, valid cell code in `A1–E5`, **must not be `A1`**, and target cell must currently be `FREE`. | `C4` |
| `idempotency_key` *(optional)* | `UUID / string` | Optional header `X-Idempotency-Key` to prevent duplicate pallet creation on network retries. | `550e8400-e29b-41d4...` |

### 3.3 System-Wide Uniqueness & Transparency Rules
1. **Location Code Uniqueness:** All 25 grid codes (`A1` through `E5`) are unique primary/natural keys.
2. **One-Pallet-Per-Cell Guarantee:** Enforced both by application logic (`select_for_update`) and a database partial unique constraint on `Pallet(location_id)` where `status = 'STORED'`.
3. **Active Pallet Number Uniqueness:** Enforced via a database partial unique constraint on `Pallet(pallet_number)` where `status = 'STORED'`. Once a pallet is unloaded (`status = 'UNLOADED'`), its `pallet_number` is archived with full timestamps (`loaded_at`, `unloaded_at`) and can safely be reused in future cycles without losing historical traceability.
4. **Full Lifecycle Timestamps:** Every user, location state change, pallet, shuttle update, movement event, and daily occupancy snapshot carries explicit UTC timestamps (`created_at`, `updated_at`, `loaded_at`, `unloaded_at`, `occurred_at`).

---

## 4. Database Schema & ACID Concurrency Controls

### 4.1 Entity-Relationship Diagram

```
┌──────────────────┐       ┌────────────────────────┐       ┌─────────────────────┐
│       User       │       │     PalletMovement     │       │   WarehouseLocation │
├──────────────────┤       ├────────────────────────┤       ├─────────────────────┤
│ id (PK)          │◄──┐   │ id (PK)                │   ┌──►│ id (PK)             │
│ username (UQ)    │   │   │ pallet_id (FK)         │───┼──►│ code (UQ, A1..E5)   │
│ password_hash    │   ├───│ actor_id (FK)          │   │   │ row (1..5)          │
│ role (ENUM)      │   │   │ location_id (FK)       │───┘   │ col (A..E)          │
│ is_active (BOOL) │   │   │ action (LOAD | UNLOAD) │       │ is_transfer_point   │
│ created_at       │   │   │ quantity_snapshot      │       │ version (INT)       │
│ updated_at       │   │   │ occurred_at (UTC)      │       │ updated_at          │
└──────────────────┘   │   └────────────────────────┘       └──────────▲──────────┘
                       │                                               │
                       │   ┌────────────────────────┐                  │
                       │   │         Pallet         │                  │
                       │   ├────────────────────────┤                  │
                       │   │ id (PK)                │                  │
                       ├───│ loaded_by_id (FK)      │                  │
                       ├───│ unloaded_by_id (FK,nil)│                  │
                       │   │ location_id (FK, nil)  │──────────────────┘
                       │   │ pallet_number          │  (Partial UQ: status='STORED')
                       │   │ barcode                │
                       │   │ item_name              │
                       │   │ quantity (> 0)         │
                       │   │ status (STORED|UNLOADED│
                       │   │ loaded_at (UTC)        │
                       │   │ unloaded_at (UTC, nil) │
                       │   │ idempotency_key (UQ)   │
                       │   └────────────────────────┘

┌──────────────────────────┐       ┌──────────────────────────────┐
│         Shuttle          │       │    DailyOccupancySnapshot    │
├──────────────────────────┤       ├──────────────────────────────┤
│ id (PK)                  │       │ id (PK)                      │
│ identifier (UQ, "SH-01") │       │ date (UQ, YYYY-MM-DD)        │
│ status (IDLE|BUSY|ERROR) │       │ occupied_count (0..24)       │
│ battery_pct (0..100)     │       │ free_count (0..24)           │
│ last_location_code       │       │ total_capacity (24)          │
│ updated_at (UTC)         │       │ is_synthetic_seed (BOOL)     │
└──────────────────────────┘       │ updated_at (UTC)             │
                                   └──────────────────────────────┘
```

### 4.2 Database-Level Constraints & Safeguards
* **Check Constraints:**
  * `Pallet.quantity >= 1`
  * `Shuttle.battery_pct >= 0 AND Shuttle.battery_pct <= 100`
  * `DailyOccupancySnapshot.occupied_count + DailyOccupancySnapshot.free_count == 24`
* **Partial Unique Indexes (Supported in both SQLite 3.8+ and PostgreSQL):**
  * `UNIQUE(location_id) WHERE status = 'STORED'` — Physically impossible for two pallets to occupy one cell simultaneously.
  * `UNIQUE(pallet_number) WHERE status = 'STORED'` — Physically impossible to have duplicate active pallet numbers.
* **Pessimistic Locking (`select_for_update`):**
  * During **Load**: Lock the target `WarehouseLocation` row inside `transaction.atomic()`. Verify `is_transfer_point == False` and no `STORED` pallet exists. Insert `Pallet`, create `PalletMovement(action='LOAD')`, increment `location.version`, update `Shuttle.last_location_code` & `updated_at`, and upsert today's `DailyOccupancySnapshot`.
  * During **Unload**: Lock the target `WarehouseLocation` row and active `Pallet` row inside `transaction.atomic()`. Set `pallet.status = 'UNLOADED'`, `pallet.unloaded_at = now()`, `pallet.unloaded_by = request.user`, `pallet.location = None`, create `PalletMovement(action='UNLOAD')`, increment `location.version`, and upsert today's `DailyOccupancySnapshot`.
  * *Note on SQLite vs. PostgreSQL Locking:* In PostgreSQL, `select_for_update()` acquires a true row-level lock; in SQLite, `transaction.atomic(immediate=True)` (or `BEGIN IMMEDIATE`) acquires a database-level write lock upfront, preventing `SQLITE_BUSY` deadlocks under concurrent test workers.

---

## 5. Role-Based Access Control (RBAC) Matrix

Permissions are enforced at the API view/permission layer (`IsAdminRole`, `IsTechnicianOrAdmin`, `IsAuthenticatedUser`) and reflected in UI routing/controls.

| Capability / Endpoint | Admin | Technician | Auditor | Unauthenticated |
| :--- | :---: | :---: | :---: | :---: |
| Login / Logout / Token Refresh / `/health/` | ✅ | ✅ | ✅ | ✅ (Login/Health) |
| View 5×5 Warehouse Map & Cell Pallet Details | ✅ | ✅ | ✅ | ❌ (`401`) |
| View Shuttle Status (`ID`, `Status`, `Battery %`) | ✅ | ✅ | ✅ | ❌ (`401`) |
| **Load Pallet** (`A1` → Storage Cell) | ✅ | ✅ | ❌ (`403`) | ❌ (`401`) |
| **Unload Pallet** (Storage Cell → `A1` Exit) | ✅ | ✅ | ❌ (`403`) | ❌ (`401`) |
| **Auditor Dashboard** (Counts, 7-Day Chart, History) | ✅ | ❌ (`403`) | ✅ | ❌ (`401`) |
| **User Management** (Create, Roles, Passwords, Delete) | ✅ | ❌ (`403`) | ❌ (`403`) | ❌ (`401`) |

### Admin Self-Protection Guardrails
* An `Admin` cannot delete or deactivate their own active account, nor demote the last remaining active `Admin` user (returns `400 Bad Request` with a clear message).

---

## 6. API Contract & Real-Time Synchronization

### 6.1 REST Endpoints (`/api/v1/`)

#### Authentication & Health
* `GET /health/` — Unauthenticated readiness check returning `{"status": "ok", "database": "connected"}` (`200 OK`).
* `POST /api/v1/auth/login/` — Validates credentials; returns access/refresh tokens (or HTTP session + CSRF token) and current user profile (`id`, `username`, `role`).
* `POST /api/v1/auth/logout/` — Invalidates session/token.
* `GET /api/v1/auth/me/` — Returns authenticated user details and permissions.

#### Warehouse Operations & State
* `GET /api/v1/warehouse/state/` — **Composite Snapshot Endpoint** returning:
  * `revision`: Monotonically increasing integer/timestamp version.
  * `summary`: `{ total_capacity: 24, occupied_count, free_count }`.
  * `locations`: Ordered list of all 25 cells (`A1`–`E5`) with `code`, `row`, `col`, `is_transfer_point`, `state` (`TRANSFER` | `FREE` | `OCCUPIED`), `version`, and embedded `pallet` summary (`id`, `pallet_number`, `barcode`, `item_name`, `quantity`, `loaded_at`, `loaded_by`) when occupied.
  * `shuttle`: `{ identifier, status, battery_pct, last_location_code, updated_at }`.
* `POST /api/v1/warehouse/load/` *(Technician, Admin)* — Validates payload, locks location, stores pallet, logs movement, updates today's occupancy snapshot, broadcasts WebSocket event, and returns `201 Created` with updated state.
* `POST /api/v1/warehouse/unload/` *(Technician, Admin)* — Body `{"location_code": "B3"}`; locks location & active pallet, transitions pallet to `UNLOADED` with `unloaded_at`, logs movement, updates today's occupancy snapshot, broadcasts WebSocket event, and returns `200 OK`.

#### Shuttle & Auditor Analytics
* `GET /api/v1/shuttle/` *(All Authenticated)* — Returns current shuttle DB record.
* `GET /api/v1/auditor/dashboard/` *(Auditor, Admin)* — Returns:
  * Current `occupied_count` and `free_count`.
  * `history_7_days`: Array of the last 7 calendar days (`date`, `occupied_count`, `free_count`, `utilization_pct`), where **today's entry reflects live current occupancy** and the prior 6 days represent reproducible end-of-day snapshots.
  * `active_pallets`: Searchable/sortable list of all currently stored pallets with dwell time (`loaded_at`).
  * `recent_movements`: Latest `LOAD` and `UNLOAD` audit entries with actor username, location, and timestamp.

#### User Administration *(Admin Only)*
* `GET /api/v1/admin/users/` — List all users (`id`, `username`, `role`, `is_active`, `created_at`).
* `POST /api/v1/admin/users/` — Create user (`username`, `password`, `role`).
* `PATCH /api/v1/admin/users/{id}/` — Update `role` (`ADMIN`, `AUDITOR`, `TECHNICIAN`) or `is_active`.
* `POST /api/v1/admin/users/{id}/reset-password/` — Set/reset password (`new_password`).
* `DELETE /api/v1/admin/users/{id}/` — Revoke/remove user access (with self-lockout protection).

### 6.2 Standardized Error Response Schema
All API errors return a predictable structure so the React UI can display field-level or banner notifications cleanly:
```json
{
  "error": {
    "code": "LOCATION_OCCUPIED",
    "message": "Storage location B2 already holds pallet PLT-104.",
    "field_errors": {
      "destination_location": ["Location B2 is currently occupied."]
    }
  }
}
```
* `400 Bad Request` — Validation errors (empty fields, `quantity <= 0`, `destination_location == "A1"`).
* `401 Unauthorized` — Missing or expired credentials.
* `403 Forbidden` — Role lacks permission (e.g., `Auditor` attempting `POST /load/`).
* `404 Not Found` — Invalid location code or user ID.
* `409 Conflict` — Concurrency race / location already occupied on Load or already free on Unload / duplicate active `pallet_number`.

### 6.3 Real-Time Sync Strategy (WebSocket + Polling Hybrid)
1. **WebSocket Channel (`ws://<api>/ws/warehouse/`):**
   * Authenticated via token query param / session cookie on handshake.
   * Whenever `load_pallet()` or `unload_pallet()` commits (`transaction.on_commit`), the backend broadcasts:
     ```json
     { "type": "warehouse.updated", "revision": 42, "event": "LOAD", "location_code": "B2" }
     ```
   * Connected React clients immediately receive the push and either apply the delta or trigger an immediate `GET /api/v1/warehouse/state/` fetch.
2. **Automatic Polling Fallback (Every 3 Seconds):**
   * If the WebSocket disconnects (e.g., proxy timeout or free-tier sleep recovery), the React store automatically polls `GET /api/v1/warehouse/state/` every **3 seconds** while the browser tab is active—guaranteeing compliance with the **5-second cross-session update SLA** under all network conditions.

---

## 7. Frontend Architecture & UX Design (React + TypeScript)

### 7.1 Responsive Layout & Accessibility
* **Desktop (`>= 1024px`):** Split-pane layout—interactive **5×5 Warehouse Map** on the left (65% width) and a contextual **Inspection & Action Drawer** on the right (35% width), plus top navigation tabs (`Warehouse Map`, `Shuttle Status`, `Auditor Dashboard`, `User Admin`) filtered by user role.
* **Mobile (`< 768px`):** Compact horizontal-scroll-free 5×5 grid with minimum `48px × 48px` tap targets; tapping an occupied cell opens a bottom sheet / modal showing pallet details and the `Unload` action (for Technicians/Admins).
* **Non-Color Visual Indicators (WCAG Compliant):**
  * **`A1` (Transfer Point):** Distinct slate/blue border + `⇄ TRANSFER (A1)` badge.
  * **Free Storage (`A2–E5`):** Emerald green fill + `✓ FREE` label + dashed inner border.
  * **Occupied Storage (`A2–E5`):** Rose/red fill + `■ OCCUPIED` badge + truncated `pallet_number` label.

### 7.2 Core Workflows
1. **Load Workflow:** Clicking `Load Pallet` (or tapping a `FREE` cell, which pre-fills `destination_location`) opens a modal dialog with the 5 validated fields. Submitting disables the submit button while in-flight, displays clear success toast or inline API error on `400`/`409`, and refreshes the grid immediately.
2. **Unload Workflow:** Selecting an `OCCUPIED` cell displays pallet metadata (`pallet_number`, `barcode`, `item_name`, `quantity`, `loaded_at`). Clicking `Unload Pallet` prompts a brief confirmation (or executes directly with clear feedback banner), returns the pallet through `A1`, and marks the cell `FREE`.
3. **Auditor Dashboard:** Displays KPI cards (`Occupied: X / 24`, `Free: Y / 24`, `Capacity %`), a responsive 7-day stacked/grouped bar chart (`Occupied` vs. `Free` slots per day), a clear note explaining how daily counts are defined, and searchable active pallet + movement audit tables.

---

## 8. Historical Data Definition & Idempotent Seeding

### 8.1 How 7-Day Occupancy History is Defined
* Each day in the 7-day chart represents the **End-of-Day Occupied vs. Free Storage Capacity** out of the **24 physical storage slots** (`occupied_count + free_count = 24`).
* **Days `T-6` through `T-1`:** Deterministic, reproducible historical snapshots seeded by `seed_demo` (e.g., `10, 12, 11, 14, 13, 15` occupied slots) marked with `is_synthetic_seed=True`.
* **Day `T-0` (Today):** Dynamically synchronized with the live count of `STORED` pallets in `WarehouseLocation`. Whenever a Technician loads or unloads a pallet today, `T-0`'s `DailyOccupancySnapshot` updates atomically in the same database transaction so the dashboard chart is always consistent with the live warehouse map.

### 8.2 Reproducible & Idempotent Seeding (`seed_demo`)
Running `python manage.py seed_demo` (via `evaluation.json` `setup_commands` or manually):
1. **Demo Accounts:** Reads `EVAL_ADMIN_USERNAME` / `EVAL_ADMIN_PASSWORD`, `EVAL_AUDITOR_USERNAME` / `EVAL_AUDITOR_PASSWORD`, and `EVAL_TECHNICIAN_USERNAME` / `EVAL_TECHNICIAN_PASSWORD` from environment variables (falling back to `demo_admin`, `demo_auditor`, `demo_technician` usernames only if env vars are unset, while requiring explicit passwords). Uses `update_or_create` on `username` so re-running updates credentials cleanly without duplicating users or touching non-demo user accounts.
2. **25 Grid Cells (`A1–E5`):** Uses `get_or_create` so existing occupied cells and active pallets are preserved across repeated runs.
3. **Shuttle (`SH-01`):** Uses `get_or_create` with default `status="IDLE"` and `battery_pct=92`.
4. **Initial Sample Inventory & 7-Day History:** Seeds sample pallets and `T-6..T-1` snapshots **only if** the database has zero `DailyOccupancySnapshot` records, ensuring idempotency and preserving any operator changes made after initial setup.

---

## 9. Verification & Playwright E2E Testing Strategy

### 9.1 Evaluation Harness Compatibility
* **No Competing `webServer`:** `playwright.config.ts` inspects `process.env.CI` / `process.env.PLAYWRIGHT_SKIP_WEBSERVER` (or omits `webServer` altogether during evaluation) because the evaluation harness starts the API (`127.0.0.1:<port>`) and UI (`HOST`/`PORT`) externally before invoking `npm test`.
* **Environment Variable Mapping:**
  * UI target URL read from `process.env.UI_BASE_URL || process.env.BASE_URL`.
  * API target URL mapped in Vite/React config from `API_BASE_URL` / `VITE_API_BASE_URL` / `REACT_APP_API_BASE_URL`.
  * Test credentials read exclusively from `EVAL_ADMIN_*`, `EVAL_AUDITOR_*`, and `EVAL_TECHNICIAN_*` environment variables—zero hardcoded passwords.
* **Reporter Configuration:**
  ```ts
  reporter: [
    ['list'],
    ['json', { outputFile: process.env.PLAYWRIGHT_JSON_OUTPUT_FILE || 'playwright-report.json' }],
  ],
  ```

### 9.2 Automated End-to-End Test Coverage
1. **Authentication & RBAC Enforcement:** Verify `demo_auditor` can view the map, shuttle, and dashboard, cannot see Load/Unload or Admin controls, and receives `403` on direct API mutation attempts.
2. **Technician Load & Unload Lifecycle:** Log in as `demo_technician`, load a uniquely numbered pallet into a `FREE` cell (e.g., `D4`), assert the map updates to `OCCUPIED` with pallet details, then unload `D4` and assert it returns to `FREE` and leaves active stock.
3. **Validation & Conflict Handling:** Attempt to load into `A1` or an already-occupied cell and verify clear user-facing error feedback without corrupting state.
4. **Admin User Management & Shuttle View:** Log in as `demo_admin`, verify shuttle DB telemetry renders, create a temporary user, assign a role, and remove access cleanly.

---

## 10. Deployment Topology & Operational Trade-Offs

### 10.1 Free-Tier Hosted Architecture
* **Frontend Host (Vercel / Netlify / Cloudflare Pages):** Serves static React + TypeScript bundle over HTTPS (`VITE_API_BASE_URL` pointed to hosted API).
* **Backend Host (Render / Koyeb / Railway Free Tier):** Runs ASGI server (`daphne` or `uvicorn`) serving REST + WebSockets over HTTPS, connected to a **managed free PostgreSQL instance** (Neon / Supabase / Render Postgres) so data persists across container restarts and free-tier sleep cycles.
* **Local Evaluation Mode:** Uses SQLite (`SQLITE_PATH`) with `python manage.py migrate --noinput`, `python manage.py seed_demo`, and `python manage.py runserver 127.0.0.1:<port> --noreload` (ASGI-capable via Channels/Daphne `runserver` integration).

### 10.2 Explicit Trade-Offs & Deferred Work
| Decision | Choice Made | Rationale & Trade-Off |
| :--- | :--- | :--- |
| **Channel Layer** | In-memory channel layer (or Postgres/Redis if available) + **3s polling fallback** | Avoids paid Redis dependency on free tiers while guaranteeing `< 5s` cross-session updates even across multi-worker restarts. |
| **Shuttle Physics** | Immediate state transition | Matches brief ("operations complete immediately; physical hardware and animation not required"); avoids flaky `sleep()` timers in tests. |
| **Rate Limiting** | Omitted custom rate limiter | Keeps complexity focused on ACID row locking, RBAC, and validation within the 8–12 hour build target. |
| **Multi-Shuttle Fleet** | Single shuttle (`SH-01`) | Matches brief's single-shuttle status requirement while keeping schema extensible via `Shuttle.identifier`. |