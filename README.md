# Automated Warehouse Management System — Backend (`wms-api`)

An **ASGI-enabled Django + Django REST Framework + Django Channels** backend powering the **5×5 Automated Warehouse Management System (WMS)**. It provides ACID-compliant pallet load/unload operations, strict server-side Role-Based Access Control (RBAC), real-time WebSocket state synchronization, and 7-day occupancy analytics.

---

## 1. Architecture Overview

The backend is structured into a clean, layered architecture where HTTP/REST and WebSocket traffic enter through a single ASGI application (`daphne`), pass through JWT authentication and RBAC permission checks, and delegate state mutations to a dedicated transactional domain service layer (`services/`).

```mermaid
flowchart TD
    Client["Browser / API Client"] -->|HTTPS REST JSON| Daphne["ASGI Entrypoint (Daphne)"]
    Client -->|WS /ws/warehouse/?token=jwt| Daphne

    Daphne --> HTTPRouter["DRF URL Router (wms_api/urls.py)"]
    Daphne --> WSRouter["Channels ASGI Router (wms_api/asgi.py)"]

    HTTPRouter --> AuthRBAC["JWT Auth & RBAC Permissions (accounts/permissions.py)"]
    WSRouter --> WSMiddleware["JWTAuthMiddleware (warehouse/middleware.py)"]

    AuthRBAC --> Serializers["Serializers & Validation"]
    Serializers --> Services["Transactional Domain Services (services/warehouse_ops.py)"]

    Services -->|atomic_warehouse_write + select_for_update| DB[("SQLite WAL / PostgreSQL")]
    Services -->|transaction.on_commit| ChannelLayer["InMemoryChannelLayer"]
    ChannelLayer --> WSConsumer["WarehouseConsumer (warehouse/consumers.py)"]
    WSConsumer -->|warehouse.updated event| Client
```

### Core Capabilities
- **5×5 Grid Topology (`A1–E5`):** `A1` is strictly enforced as a transient transfer point (never stores inventory), while `A2–E5` (24 cells) each hold at most one active `STORED` pallet.
- **ACID Concurrency:** Uses `BEGIN IMMEDIATE` on SQLite and `select_for_update()` row locking to prevent double-booking under concurrent requests.
- **Idempotency:** Supports `X-Idempotency-Key` on `POST /api/v1/warehouse/load/` to safely handle network retries.
- **Real-Time Sync:** Broadcasts lightweight `warehouse.updated` events over `ws/warehouse/` via `transaction.on_commit()`.
- **Standardized Error Envelopes:** All API errors return `{"error": {"code", "message", "field_errors"}}` with accurate HTTP status codes (`400`, `401`, `403`, `404`, `409`).

---

## 2. Project Structure

```text
backend/
├── wms_api/                  # Project configuration, ASGI/WSGI, root URLs
│   ├── settings.py           # SQLite/PostgreSQL config, JWT, CORS, Channels
│   ├── urls.py               # /health/, /api/v1/auth/, /warehouse/, /shuttle/, /auditor/, /admin/
│   ├── asgi.py               # ProtocolTypeRouter (HTTP + WebSocket)
│   └── wsgi.py
├── accounts/                 # Custom User model, JWT auth, RBAC & Admin user management
│   ├── models.py             # AbstractUser with role (ADMIN, AUDITOR, TECHNICIAN)
│   ├── permissions.py        # IsAdminRole, IsTechnicianOrAdmin, IsAuditorOrAdmin
│   ├── views.py              # login, refresh, me
│   ├── admin_views.py        # CRUD + password reset with self-lockout protection
│   └── serializers.py
├── warehouse/                # Core domain models, REST views, WebSockets & seeding
│   ├── models.py             # Location, Pallet, PalletMovement, Shuttle, DailyOccupancySnapshot
│   ├── signals.py            # SQLite WAL, foreign_keys=ON, busy_timeout=5000 pragmas
│   ├── views.py              # state, load, unload endpoints
│   ├── shuttle_views.py      # shuttle status endpoint
│   ├── consumers.py          # AsyncWebsocketConsumer for warehouse_updates group
│   ├── middleware.py         # JWTAuthMiddleware for WebSocket ?token=<jwt>
│   └── management/commands/
│       └── seed_demo.py      # Idempotent demo seeding command
├── dashboard/                # Auditor analytics & 7-day occupancy history
│   └── views.py              # GET /api/v1/auditor/dashboard/
├── services/                 # Transactional business logic & cross-cutting helpers
│   ├── locking.py            # atomic_warehouse_write() context manager
│   ├── warehouse_ops.py      # load_pallet(), unload_pallet(), get_warehouse_snapshot()
│   ├── exceptions.py         # Standardized DRF error envelope handler
│   └── health.py             # Unauthenticated GET /health/
├── evaluation.json           # Evaluation harness config (ready_path, setup_commands)
├── requirements.txt          # Python dependencies
├── .env.example              # Environment variable template
└── manage.py
```

---

## 3. Database & Concurrency Design

### 3.1 SQLite Production Pragmas
Every SQLite connection automatically enables WAL mode, foreign key enforcement, and a 5-second busy timeout via `warehouse/signals.py`:

```python
from django.db.backends.signals import connection_created

def set_sqlite_pragmas(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA busy_timeout=5000;")

connection_created.connect(set_sqlite_pragmas)
```

### 3.2 Database-Level Constraints
All domain invariants are enforced at both the service layer and the database schema (`warehouse/models.py`):
- **`Location`:** `CheckConstraint` ensuring `A1` has `is_transfer_point=True` and all other cells `A2–E5` have `is_transfer_point=False`.
- **`Pallet`:**
  - `CheckConstraint(quantity__gte=1)`
  - `CheckConstraint` ensuring `STORED` pallets have a non-null `location` and null `unloaded_at`, while `UNLOADED` pallets have `location=None` and non-null `unloaded_at`.
  - Partial `UniqueConstraint` on `location` where `status="STORED"` (at most one active pallet per cell).
  - Partial `UniqueConstraint` on `pallet_number` where `status="STORED"` (unique active pallet numbers).
- **`Shuttle`:** `CheckConstraint` on `battery_pct` (`0..100`) and valid `status`.
- **`DailyOccupancySnapshot`:** `CheckConstraint` on `occupied_count` (`0..24`) and `free_count` (`0..24`).

### 3.3 Atomic Write Locking (`services/locking.py`)
```python
@contextmanager
def atomic_warehouse_write():
    with transaction.atomic():
        yield
```

Inside `load_pallet()` and `unload_pallet()`, the target `Location` (and active `Pallet` on unload) are locked with `select_for_update()` inside `transaction.atomic()`, mutations are applied, today's `DailyOccupancySnapshot` is updated, and `transaction.on_commit()` schedules the WebSocket broadcast. SQLite concurrency is protected via `PRAGMA journal_mode=WAL;` and `PRAGMA busy_timeout=5000;`.

---

## 4. Authentication & RBAC

Authentication uses **JWT (`djangorestframework-simplejwt`)** with `Authorization: Bearer <access_token>` for REST and `?token=<access_token>` for WebSockets.

| Role | Warehouse Map & Shuttle | Load / Unload | Auditor Dashboard | User Admin |
| :--- | :---: | :---: | :---: | :---: |
| **ADMIN** | Read | Read / Write | Read | Full CRUD |
| **TECHNICIAN** | Read | Read / Write | `403 Forbidden` | `403 Forbidden` |
| **AUDITOR** | Read | `403 Forbidden` | Read | `403 Forbidden` |

Custom DRF permissions in `accounts/permissions.py`:

```python
class IsTechnicianOrAdmin(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_active
            and request.user.role in ("TECHNICIAN", "ADMIN")
        )
```

Admin user management (`accounts/admin_views.py`) also enforces **self-lockout protection**: an admin cannot delete, deactivate, or demote themselves if they are the last active admin, and users with historical `Pallet` or `PalletMovement` records are soft-deactivated (`is_active=False` + unusable password) to preserve audit integrity.

---

## 5. REST & WebSocket API Reference

### REST Endpoints
| Method | Path | Permission | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | `AllowAny` | Service root info (`{"service": "ApexGrid WMS API", "status": "ok"}`) |
| `GET` | `/health/` | `AllowAny` | Readiness check (`{"status": "ok", "db": "ok"}`) |
| `POST` | `/api/v1/auth/login/` | `AllowAny` | Obtain JWT `access`, `refresh`, and `user` profile (`403` if pending approval) |
| `POST` | `/api/v1/auth/register/` | `AllowAny` | Self-registration creating an inactive (`is_active=False`) pending account |
| `POST` | `/api/v1/auth/refresh/` | `AllowAny` | Refresh `access` token (verifies user is still active) |
| `POST` | `/api/v1/auth/logout/` | `AllowAny` | Idempotent logout endpoint |
| `GET` | `/api/v1/auth/me/` | `IsAuthenticated` | Current user profile |
| `GET` | `/api/v1/warehouse/state/` | `IsAuthenticated` | Composite snapshot (25 cells, shuttle, counts, `revision`) |
| `POST` | `/api/v1/warehouse/load/` | `IsTechnicianOrAdmin` | Load pallet into `A2–E5` (supports `X-Idempotency-Key`) |
| `POST` | `/api/v1/warehouse/unload/` | `IsTechnicianOrAdmin` | Unload pallet from cell via `A1` |
| `GET` | `/api/v1/warehouse/movements/` | `IsAuthenticated` | Paginated, filterable (`action`, `location`, `q`, `page`) movement ledger |
| `GET` | `/api/v1/pallets/<pallet_number>/` | `IsAuthenticated` | Full pallet chain-of-custody (`STORED`/`UNLOADED`) & chronological movements |
| `GET` | `/api/v1/shuttle/` | `IsAuthenticated` | Shuttle status (`SH-01`) |
| `GET` | `/api/v1/auditor/dashboard/` | `IsAuditorOrAdmin` | Live counts, 7-day history, active pallets, recent movements |
| `GET/POST` | `/api/v1/admin/users/` | `IsAdminRole` | List or create users |
| `PATCH/DELETE` | `/api/v1/admin/users/{id}/` | `IsAdminRole` | Update role/active status or revoke access |
| `POST` | `/api/v1/admin/users/{id}/reset-password/` | `IsAdminRole` | Reset user password |

### WebSocket (`ws://<host>/ws/warehouse/?token=<access_token>`)
- Unauthenticated or invalid tokens are closed with code `4401`.
- Validated clients join the `warehouse_updates` group and receive events on every committed load/unload:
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

## 6. Setup, Seeding & Running (Inside `venv`)

1. **Create and activate a virtual environment:**
   ```powershell
   cd backend
   python -m venv venv
   .\venv\Scripts\activate
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**
   Copy `.env.example` to `.env` and set `DJANGO_SECRET_KEY` and evaluation credentials if needed.

3. **Run migrations and seed demo data:**
   ```powershell
   python manage.py migrate --noinput
   python manage.py seed_demo
   ```
   `seed_demo` is idempotent: it ensures the 25 grid cells (`A1–E5`), shuttle `SH-01`, the three demo accounts (`EVAL_ADMIN_*`, `EVAL_AUDITOR_*`, `EVAL_TECHNICIAN_*`), 6 sample pallets, and 7-day occupancy history without duplicating records.

4. **Run the test suite:**
   ```powershell
   python manage.py test
   ```

5. **Start the ASGI development server:**
   ```powershell
   python manage.py runserver 127.0.0.1:8000 --noreload
   ```
