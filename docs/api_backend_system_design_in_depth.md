# Backend, Database & Real-Time System Design (`wms-api`)

## 1. Architectural Overview & Execution Runtime

The backend (`wms-api`) is a **Django + Django REST Framework (DRF) + Django Channels (ASGI)** service backed by a relational database (**SQLite** via `SQLITE_PATH` for local evaluation; **PostgreSQL** for hosted production).

### 1.1 Internal Layering
```
┌────────────────────────────────────────────────────────────────────────────┐
│                        ASGI Entrypoint (Daphne / Uvicorn)                  │
├─────────────────────────────────────┬──────────────────────────────────────┤
│        HTTP / REST Router           │         WebSocket Router             │
│     (Django REST Framework)         │       (Django Channels Consumers)    │
└──────────────────┬──────────────────┴──────────────────▲───────────────────┘
                   │                                     │
                   ▼                                     │ transaction.on_commit()
┌─────────────────────────────────────┐                  │
│   Authentication & RBAC Layer       │                  │
│ (JWT / Session + Role Permissions)  │                  │
└──────────────────┬──────────────────┘                  │
                   ▼                                     │
┌─────────────────────────────────────┐                  │
│   Serializers & Input Validation    │                  │
│ (Type, Format, Business Pre-checks) │                  │
└──────────────────┬──────────────────┘                  │
                   ▼                                     │
┌─────────────────────────────────────┴──────────────────┴───────────────────┐
│                   Transactional Domain Service Layer                       │
│   • load_pallet()      • unload_pallet()      • get_warehouse_snapshot()   │
│   • manage_users()     • get_auditor_metrics() • seed_demo_environment()   │
└─────────────────────────────────────┬──────────────────────────────────────┘
                                      │ ACID + Row/Write Locks
                                      ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                   Django ORM + Database Constraints Layer                  │
│         SQLite (Local Evaluation)   │   PostgreSQL (Hosted Demo)           │
└────────────────────────────────────────────────────────────────────────────┘
```

### 1.2 Local Evaluation vs. Hosted Production Parity
| Concern | Local Evaluation Mode | Hosted Demo Mode |
| :--- | :--- | :--- |
| **Database Engine** | SQLite (`os.environ.get("SQLITE_PATH", BASE_DIR / "db.sqlite3")`) | Managed PostgreSQL (`DATABASE_URL`) |
| **Server Command** | `python manage.py runserver 127.0.0.1:<port> --noreload` (ASGI-enabled via `daphne` in `INSTALLED_APPS`) | `daphne -b 0.0.0.0 -p $PORT wms_api.asgi:application` |
| **Channel Layer** | `channels.layers.InMemoryChannelLayer` | `channels.layers.InMemoryChannelLayer` (or Redis if configured) + 3s client poll fallback |
| **Locking Strategy** | `BEGIN IMMEDIATE` write lock + `select_for_update()` | Row-level `SELECT ... FOR UPDATE` inside `transaction.atomic()` |

---

## 2. Database Schema, Indexes & Constraints

### 2.1 Detailed Table Specifications

#### A. `users_user` (Custom `AbstractUser`)
Stores operator accounts and role assignments.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Internal surrogate ID |
| `username` | `VARCHAR(150)` | `UNIQUE`, `NOT NULL`, `INDEX` | Normalized lowercase/trimmed |
| `password` | `VARCHAR(128)` | `NOT NULL` | Django PBKDF2/Argon2 password hash |
| `role` | `VARCHAR(16)` | `NOT NULL`, `CHECK IN ('ADMIN','AUDITOR','TECHNICIAN')` | Default: `'AUDITOR'` |
| `is_active` | `BOOLEAN` | `NOT NULL`, `DEFAULT TRUE` | Soft-revocation support alongside hard delete |
| `created_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `auto_now_add` | UTC creation timestamp |
| `updated_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `auto_now` | UTC last modified timestamp |

#### B. `warehouse_location`
Represents the 25 physical coordinates (`A1`–`E5`) of the warehouse floor.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Internal surrogate ID |
| `code` | `VARCHAR(4)` | `UNIQUE`, `NOT NULL`, `INDEX` | `'A1'` through `'E5'` |
| `row` | `SMALLINT` | `NOT NULL`, `CHECK (1 <= row <= 5)` | Row index `1..5` |
| `col` | `VARCHAR(1)` | `NOT NULL`, `CHECK (col IN ('A','B','C','D','E'))` | Column letter `A..E` |
| `is_transfer_point` | `BOOLEAN` | `NOT NULL`, `DEFAULT FALSE` | `TRUE` strictly for `A1`, `FALSE` for all 24 storage cells |
| `version` | `INTEGER` | `NOT NULL`, `DEFAULT 1` | Incremented on every state mutation for optimistic concurrency |
| `updated_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `auto_now` | Last occupancy transition timestamp |

*Database Check Constraint:*
`CHECK ((code = 'A1' AND is_transfer_point = TRUE) OR (code <> 'A1' AND is_transfer_point = FALSE))`

#### C. `warehouse_pallet`
Tracks both active (`STORED`) and historical (`UNLOADED`) pallets with full lifecycle timestamps.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Internal surrogate ID |
| `pallet_number` | `VARCHAR(64)` | `NOT NULL`, `INDEX` | Uppercase trimmed identifier (e.g., `PLT-1001`) |
| `barcode` | `VARCHAR(128)` | `NOT NULL`, `INDEX` | SKU/item barcode (non-unique across pallets) |
| `item_name` | `VARCHAR(120)` | `NOT NULL` | Product/item description |
| `quantity` | `INTEGER` | `NOT NULL`, `CHECK (quantity >= 1)` | Positive unit count |
| `status` | `VARCHAR(16)` | `NOT NULL`, `CHECK IN ('STORED', 'UNLOADED')` | Lifecycle state |
| `location_id` | `FK(Location)` | `NULLABLE`, `ON_DELETE=PROTECT` | Non-null iff `status = 'STORED'`; `NULL` when `UNLOADED` |
| `loaded_by_id` | `FK(User)` | `NOT NULL`, `ON_DELETE=PROTECT` | Technician/Admin who loaded the pallet |
| `unloaded_by_id` | `FK(User)` | `NULLABLE`, `ON_DELETE=PROTECT` | Technician/Admin who unloaded the pallet |
| `loaded_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `DEFAULT NOW()` | Exact UTC timestamp pallet entered storage |
| `unloaded_at` | `TIMESTAMP(TZ)` | `NULLABLE` | Exact UTC timestamp pallet exited via `A1` |
| `idempotency_key` | `VARCHAR(64)` | `UNIQUE`, `NULLABLE` | Prevents duplicate creation on retried `POST /load/` |

*Database Check & Partial Unique Constraints:*
1. **Single Pallet per Active Location:**
   `CREATE UNIQUE INDEX uq_active_pallet_per_location ON warehouse_pallet (location_id) WHERE status = 'STORED';`
2. **Unique Active Pallet Number:**
   `CREATE UNIQUE INDEX uq_active_pallet_number ON warehouse_pallet (pallet_number) WHERE status = 'STORED';`
3. **State-Location Consistency Check:**
   `CHECK ((status = 'STORED' AND location_id IS NOT NULL AND unloaded_at IS NULL) OR (status = 'UNLOADED' AND location_id IS NULL AND unloaded_at IS NOT NULL))`

#### D. `warehouse_palletmovement` (Immutable Audit Ledger)
Append-only log of every pallet entry and exit event for auditing and debugging.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Monotonic event ID |
| `pallet_id` | `FK(Pallet)` | `NOT NULL`, `ON_DELETE=PROTECT`, `INDEX` | Reference to pallet record |
| `location_id` | `FK(Location)` | `NOT NULL`, `ON_DELETE=PROTECT`, `INDEX` | Storage cell involved (`A2–E5`) |
| `actor_id` | `FK(User)` | `NOT NULL`, `ON_DELETE=PROTECT` | User who performed the action |
| `action` | `VARCHAR(16)` | `NOT NULL`, `CHECK IN ('LOAD', 'UNLOAD')` | Direction of transfer via `A1` |
| `pallet_number_snapshot` | `VARCHAR(64)` | `NOT NULL` | Denormalized for fast audit queries |
| `item_name_snapshot` | `VARCHAR(120)` | `NOT NULL` | Denormalized item name |
| `quantity_snapshot` | `INTEGER` | `NOT NULL` | Denormalized quantity |
| `occurred_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `DEFAULT NOW()`, `INDEX` | Exact UTC timestamp of operation |

#### E. `warehouse_shuttle`
Persists the single shuttle's telemetry in the database.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Internal surrogate ID |
| `identifier` | `VARCHAR(32)` | `UNIQUE`, `NOT NULL` | e.g., `'SH-01'` |
| `status` | `VARCHAR(24)` | `NOT NULL`, `CHECK IN ('IDLE', 'ACTIVE', 'CHARGING', 'MAINTENANCE')` | Default: `'IDLE'` |
| `battery_pct` | `SMALLINT` | `NOT NULL`, `CHECK (0 <= battery_pct <= 100)` | Persisted percentage (e.g., `92`) |
| `last_location_code` | `VARCHAR(4)` | `NOT NULL`, `DEFAULT 'A1'` | Last serviced cell code |
| `updated_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `auto_now` | Last state/telemetry timestamp |

#### F. `warehouse_dailyoccupancysnapshot`
Backs the 7-day Auditor Dashboard chart with deterministic daily occupancy counts.
| Column | Type | Constraints / Indexes | Notes |
| :--- | :--- | :--- | :--- |
| `id` | `BigAutoField` | `PRIMARY KEY` | Internal surrogate ID |
| `date` | `DATE` | `UNIQUE`, `NOT NULL`, `INDEX` | Calendar date (UTC) |
| `occupied_count` | `SMALLINT` | `NOT NULL`, `CHECK (0 <= occupied_count <= 24)` | Storage slots occupied |
| `free_count` | `SMALLINT` | `NOT NULL`, `CHECK (0 <= free_count <= 24)` | Storage slots free (`24 - occupied_count`) |
| `is_synthetic_seed` | `BOOLEAN` | `NOT NULL`, `DEFAULT FALSE` | Distinguishes seeded historical days (`T-6..T-1`) from live days |
| `updated_at` | `TIMESTAMP(TZ)` | `NOT NULL`, `auto_now` | Last recalculation timestamp |

*Database Check Constraint:*
`CHECK (occupied_count + free_count = 24)`

---

## 3. ACID Concurrency & Transaction Flows

### 3.1 Cross-Database Atomic Locking Helper
Because SQLite locks at the database file level on writes while PostgreSQL locks at the row level, all write service functions use a unified context manager:

```python
from contextlib import contextmanager
from django.db import connection, transaction

@contextmanager
def atomic_warehouse_write():
    with transaction.atomic():
        if connection.vendor == "sqlite":
            with connection.cursor() as cursor:
                cursor.execute("BEGIN IMMEDIATE")
        yield
```

### 3.2 `load_pallet()` Transaction Sequence
1. **Idempotency Check:** If `X-Idempotency-Key` is provided and already exists in `warehouse_pallet`, immediately return the existing pallet and current state (`200 OK`) without duplicating work.
2. **Acquire Lock:** Inside `atomic_warehouse_write()`, query `WarehouseLocation.objects.select_for_update().get(code=destination_code)`.
3. **Domain Guards:**
   - Reject if `location.is_transfer_point` is `True` (`400 INVALID_LOCATION`).
   - Reject if `Pallet.objects.filter(location=location, status='STORED').exists()` (`409 LOCATION_OCCUPIED`).
   - Reject if `Pallet.objects.filter(pallet_number=pallet_number, status='STORED').exists()` (`409 DUPLICATE_PALLET_NUMBER`).
4. **State Mutations:**
   - Create `Pallet` (`status='STORED'`, `location=location`, `loaded_by=actor`, `loaded_at=now()`).
   - Create `PalletMovement` (`action='LOAD'`, `location=location`, `actor=actor`, `occurred_at=now()`).
   - Increment `location.version += 1` and save `location.updated_at`.
   - Update `Shuttle` (`last_location_code=location.code`, `updated_at=now()`).
   - Recalculate live `occupied_count` (`Pallet.objects.filter(status='STORED').count()`) and `update_or_create` today's `DailyOccupancySnapshot` (`occupied_count`, `free_count=24 - occupied_count`, `is_synthetic_seed=False`).
5. **Post-Commit Broadcast:** Register `transaction.on_commit(lambda: broadcast_warehouse_update("LOAD", location.code))`.

### 3.3 `unload_pallet()` Transaction Sequence
1. **Acquire Lock:** Inside `atomic_warehouse_write()`, lock `WarehouseLocation` (`select_for_update()`) and fetch the active `Pallet` (`status='STORED'`) with `select_for_update()`.
2. **Domain Guards:**
   - Reject if `location.is_transfer_point` is `True` (`400 INVALID_LOCATION`).
   - Reject if no active `STORED` pallet exists at `location` (`409 LOCATION_ALREADY_FREE`).
3. **State Mutations:**
   - Update `pallet`: `status='UNLOADED'`, `location=None`, `unloaded_by=actor`, `unloaded_at=now()`.
   - Create `PalletMovement` (`action='UNLOAD'`, `location=location`, `actor=actor`, `occurred_at=now()`).
   - Increment `location.version += 1` and save `location.updated_at`.
   - Update `Shuttle` (`last_location_code='A1'`, `updated_at=now()`).
   - Recalculate live `occupied_count` and `update_or_create` today's `DailyOccupancySnapshot`.
4. **Post-Commit Broadcast:** Register `transaction.on_commit(lambda: broadcast_warehouse_update("UNLOAD", location.code))`.

---

## 4. Authentication & RBAC Enforcement

### 4.1 Authentication Strategy
- **JWT (`djangorestframework-simplejwt`)** with `Authorization: Bearer <access_token>` header (plus token passed via WebSocket query string `?token=<access_token>` for Channels authentication).
- Clean, stateless authentication that avoids cross-origin cookie/CSRF issues between separate hosted frontend (e.g., Vercel) and backend (e.g., Render) domains while working identically on `127.0.0.1` during Playwright tests.

### 4.2 Custom DRF Permission Classes
```python
class IsAdminRole(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_active and request.user.role == "ADMIN")

class IsTechnicianOrAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_active and request.user.role in ("TECHNICIAN", "ADMIN"))

class IsAuditorOrAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_active and request.user.role in ("AUDITOR", "ADMIN"))
```

### 4.3 User Management Safety Rules (`Admin` Endpoints)
- **Password Validation:** Enforce minimum password hygiene on user creation/reset while allowing the evaluator's 12–128 char non-whitespace credentials cleanly.
- **Self-Lockout Prevention:** `DELETE /api/v1/admin/users/{id}/` and `PATCH /api/v1/admin/users/{id}/` reject requests where `target_user.id == request.user.id` (cannot delete/deactivate/demote self) or where removing `ADMIN` role leaves zero active admins.
- **Deactivation vs. Deletion:** If a user has historical `Pallet` or `PalletMovement` foreign keys (`ON_DELETE=PROTECT`), `DELETE /api/v1/admin/users/{id}/` gracefully sets `is_active=False` and scrambles/unusable-marks password so login access is immediately revoked without breaking historical audit integrity.

---

## 5. Complete REST & WebSocket API Reference

### 5.1 REST Endpoints

| Method | Path | Permission | Request Body | Success Response |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/health/` | `AllowAny` | — | `200 {"status": "ok", "db": "ok"}` |
| `POST` | `/api/v1/auth/login/` | `AllowAny` | `{"username", "password"}` | `200 {"access", "refresh", "user": {"id", "username", "role"}}` |
| `POST` | `/api/v1/auth/refresh/` | `AllowAny` | `{"refresh"}` | `200 {"access"}` |
| `GET` | `/api/v1/auth/me/` | `IsAuthenticated` | — | `200 {"id", "username", "role", "is_active"}` |
| `GET` | `/api/v1/warehouse/state/` | `IsAuthenticated` | — | `200` Composite map, counts, shuttle, revision |
| `POST` | `/api/v1/warehouse/load/` | `IsTechnicianOrAdmin` | `{"pallet_number", "barcode", "item_name", "quantity", "destination_location"}` | `201` Created pallet + updated location + revision |
| `POST` | `/api/v1/warehouse/unload/` | `IsTechnicianOrAdmin` | `{"location_code"}` | `200` Unloaded pallet summary + updated location + revision |
| `GET` | `/api/v1/shuttle/` | `IsAuthenticated` | — | `200 {"identifier", "status", "battery_pct", "last_location_code", "updated_at"}` |
| `GET` | `/api/v1/auditor/dashboard/` | `IsAuditorOrAdmin` | — | `200` Current counts, 7-day history array, active pallets, recent movements |
| `GET` | `/api/v1/admin/users/` | `IsAdminRole` | — | `200` List of users |
| `POST` | `/api/v1/admin/users/` | `IsAdminRole` | `{"username", "password", "role"}` | `201` Created user |
| `PATCH` | `/api/v1/admin/users/{id}/` | `IsAdminRole` | `{"role"?, "is_active"?}` | `200` Updated user |
| `POST` | `/api/v1/admin/users/{id}/reset-password/` | `IsAdminRole` | `{"password"}` | `200 {"detail": "Password updated."}` |
| `DELETE` | `/api/v1/admin/users/{id}/` | `IsAdminRole` | — | `204 No Content` (revokes access) |

### 5.2 Composite Warehouse State Payload (`GET /api/v1/warehouse/state/`)
```json
{
  "revision": 18,
  "server_time": "2026-11-28T13:19:00Z",
  "summary": {
    "total_capacity": 24,
    "occupied_count": 6,
    "free_count": 18
  },
  "shuttle": {
    "identifier": "SH-01",
    "status": "IDLE",
    "battery_pct": 92,
    "last_location_code": "B3",
    "updated_at": "2026-11-28T13:18:45Z"
  },
  "locations": [
    {
      "code": "A1",
      "row": 1,
      "col": "A",
      "is_transfer_point": true,
      "state": "TRANSFER",
      "version": 1,
      "pallet": null
    },
    {
      "code": "A2",
      "row": 2,
      "col": "A",
      "is_transfer_point": false,
      "state": "OCCUPIED",
      "version": 2,
      "pallet": {
        "id": 101,
        "pallet_number": "PLT-1001",
        "barcode": "890123450001",
        "item_name": "Servo Drive Unit",
        "quantity": 12,
        "loaded_at": "2026-11-28T10:00:00Z",
        "loaded_by": "demo_technician"
      }
    }
  ]
}
```

### 5.3 WebSocket Protocol (`ws://<host>/ws/warehouse/?token=<jwt>`)
- **Authentication Middleware:** Custom ASGI JWT middleware validates `?token=<jwt>` on connect; closes with code `4401` if invalid/inactive.
- **Group Membership:** Validated connections join the `"warehouse_updates"` Channels group.
- **Broadcast Event Payload:**
  ```json
  {
    "type": "warehouse.updated",
    "event": "LOAD",
    "location_code": "B3",
    "revision": 19,
    "timestamp": "2026-11-28T13:20:05Z"
  }
  ```

---

## 6. Idempotent Seeding & Evaluation Configuration

### 6.1 `python manage.py seed_demo` Behavior
Designed to be completely idempotent and safe to run multiple times without duplicating demo records or destroying non-demo user data:

1. **Grid Initialization:** Iterates `cols = ['A','B','C','D','E']` and `rows = [1,2,3,4,5]` using `WarehouseLocation.objects.get_or_create(code=f"{col}{row}", defaults={"row": row, "col": col, "is_transfer_point": (col == "A" and row == 1)})`.
2. **Shuttle Initialization:** `Shuttle.objects.get_or_create(identifier="SH-01", defaults={"status": "IDLE", "battery_pct": 92, "last_location_code": "A1"})`.
3. **Demo Accounts from Environment Variables:**
   - Reads pairs:
     - `EVAL_ADMIN_USERNAME` (default `"demo_admin"`) & `EVAL_ADMIN_PASSWORD`
     - `EVAL_AUDITOR_USERNAME` (default `"demo_auditor"`) & `EVAL_AUDITOR_PASSWORD`
     - `EVAL_TECHNICIAN_USERNAME` (default `"demo_technician"`) & `EVAL_TECHNICIAN_PASSWORD`
   - For each pair where password is provided, calls `update_or_create(username=username, defaults={"role": role, "is_active": True})` and sets password via `user.set_password(password)`. Never touches user rows outside those usernames.
4. **Initial Synthetic Inventory & 7-Day History (First-Run Guarded):**
   - Only if `DailyOccupancySnapshot.objects.count() == 0` and `Pallet.objects.count() == 0`:
     - Loads 6 deterministic sample pallets (`PLT-1001` through `PLT-1006`) into cells `A2`, `B3`, `C1`, `C4`, `D2`, `E5` attributed to the demo technician.
     - Creates 6 historical `DailyOccupancySnapshot` entries for `today - 6 days` through `today - 1 day` (`occupied_count` values: `[10, 12, 9, 14, 11, 8]`, `is_synthetic_seed=True`).
     - Creates/syncs `today`'s `DailyOccupancySnapshot` to match the exact live `STORED` count (`6` occupied, `18` free, `is_synthetic_seed=False`).

### 6.2 Repository `evaluation.json` (API Root)
```json
{
  "env": {
    "DJANGO_ALLOWED_HOSTS": "127.0.0.1,localhost",
    "CORS_ALLOWED_ORIGINS": "{ui_url}"
  },
  "setup_commands": [
    "python manage.py seed_demo"
  ],
  "ready_path": "/health/"
}
```

### 6.3 Required Environment Variables (`.env.example`)
```env
DJANGO_SECRET_KEY=replace-with-random-secret-key
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost
CORS_ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
SQLITE_PATH=./db.sqlite3
# Optional for hosted PostgreSQL (overrides SQLITE_PATH when set):
# DATABASE_URL=postgres://user:password@host:5432/dbname

# Local evaluation / seed credentials (never commit real passwords):
EVAL_ADMIN_USERNAME=demo_admin
EVAL_ADMIN_PASSWORD=change-me-admin-password
EVAL_AUDITOR_USERNAME=demo_auditor
EVAL_AUDITOR_PASSWORD=change-me-auditor-password
EVAL_TECHNICIAN_USERNAME=demo_technician
EVAL_TECHNICIAN_PASSWORD=change-me-tech-password
```

---

## 7. Backend Verification & Failure-Mode Matrix

| Scenario | Expected HTTP Status | Error Code | Guarantee Verified |
| :--- | :--- | :--- | :--- |
| Two simultaneous `POST /load/` requests to cell `B2` | First: `201`, Second: `409` | `LOCATION_OCCUPIED` | `atomic_warehouse_write()` + `select_for_update()` prevents double-booking |
| `POST /load/` with `destination_location: "A1"` | `400` | `TRANSFER_POINT_NOT_STORABLE` | `A1` remains transient transfer point |
| `POST /load/` with duplicate active `pallet_number` | `409` | `DUPLICATE_PALLET_NUMBER` | Partial unique index + service validation |
| `POST /load/` with `quantity: 0` or `-5` | `400` | `VALIDATION_ERROR` | Serializer + DB `CHECK (quantity >= 1)` |
| `POST /unload/` on an already `FREE` cell | `409` | `LOCATION_ALREADY_FREE` | Idempotent/safe rejection without crashing |
| `Auditor` calling `POST /load/` or `POST /unload/` | `403` | `PERMISSION_DENIED` | `IsTechnicianOrAdmin` enforced server-side |
| `Technician` calling `GET /auditor/dashboard/` | `403` | `PERMISSION_DENIED` | `IsAuditorOrAdmin` enforced server-side |
| `Admin` deleting own account | `400` | `SELF_LOCKOUT_FORBIDDEN` | Prevents accidental lockout of admin access |
| Re-running `python manage.py seed_demo` | Exit `0` | — | Idempotent; updates demo credentials without duplicating rows |