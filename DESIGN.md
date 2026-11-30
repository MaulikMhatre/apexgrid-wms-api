# System Design — ApexGrid Logistics Backend API

## 1. Tech Stack & Runtime Versions
- **Python:** `3.13+` (virtualenv at `venv/`)
- **Web Framework:** `Django 5.x` + `Django REST Framework (DRF)`
- **ASGI & Real-Time:** `Django Channels` + `Daphne`
- **Authentication:** `djangorestframework-simplejwt` (HS256 JWT access/refresh tokens)
- **Database:** `SQLite` (WAL mode + `busy_timeout=5000` for local/dev) / `PostgreSQL` (production)

---

## 2. File System Structure

```text
backend/
├── accounts/
│   ├── admin_urls.py       # /api/v1/admin/users/ routes
│   ├── admin_views.py      # User CRUD, role assignment, self-lockout protection
│   ├── permissions.py      # IsAdminRole, IsTechnicianOrAdmin, IsAuditorOrAdmin
│   ├── serializers.py      # User, Login, Register serializers
│   └── views.py            # /auth/login/, /register/, /refresh/, /me/
├── dashboard/
│   ├── urls.py             # /api/v1/auditor/dashboard/
│   └── views.py            # Read-only KPIs + 7-day occupancy history
├── services/
│   ├── exceptions.py       # Standardized {"error": {"code", "message", "field_errors"}}
│   ├── health.py           # Unauthenticated /health/ readiness probe
│   ├── locking.py          # atomic_warehouse_write() using transaction.atomic()
│   └── warehouse_ops.py    # load_pallet() & unload_pallet() domain logic
├── warehouse/
│   ├── consumers.py        # WebSocket consumer (/ws/warehouse/)
│   ├── middleware.py       # JWT WebSocket authentication middleware
│   ├── models.py           # Location, Pallet, PalletMovement, Shuttle, DailyOccupancySnapshot
│   ├── signals.py          # SQLite WAL + busy_timeout=5000 pragma setup
│   └── management/commands/seed_demo.py  # Idempotent demo data seeder
├── tests/
│   ├── test_auth_rbac.py
│   ├── test_warehouse_ops.py
│   └── test_dashboard_shuttle.py
└── wms_api/
    ├── asgi.py             # HTTP + WebSocket ASGI router
    ├── settings.py
    └── urls.py
```

---

## 3. Architecture & Domain Diagrams

```mermaid
flowchart TB
  Client["React + TypeScript Client"] -->|HTTPS / REST + JWT| DRF["Django REST Framework Views"]
  Client <-->|WSS /ws/warehouse/?token=...| Channels["Django Channels Consumer"]
  DRF --> Perms["RBAC Permissions<br/>(ADMIN / TECHNICIAN / AUDITOR)"]
  Perms --> Ops["services/warehouse_ops.py<br/>load_pallet() / unload_pallet()"]
  Ops --> Lock["services/locking.py<br/>transaction.atomic() + select_for_update()"]
  Lock --> DB[("SQLite (WAL) / PostgreSQL")]
  Ops -->|channel_layer.group_send| Channels
```

```mermaid
sequenceDiagram
  autonumber
  actor Tech as Technician / Admin
  participant API as DRF View
  participant Ops as warehouse_ops.py
  participant DB as Database (atomic)
  participant WS as Channels Group

  Tech->>API: POST /api/v1/warehouse/load/ (X-Idempotency-Key)
  API->>Ops: load_pallet(actor, payload, idempotency_key)
  Ops->>DB: BEGIN transaction.atomic() + select_for_update()
  DB-->>Ops: Lock bay & check active pallet
  Ops->>DB: Create Pallet (STORED) + PalletMovement (LOAD) + Sync DailyOccupancySnapshot
  DB-->>Ops: COMMIT
  Ops->>WS: Broadcast updated WarehouseState (#revision)
  Ops-->>API: Return 201 Created + snapshot
```

---

## 4. Key Engineering Patterns & Code Snippets

### Atomic Locking (`services/locking.py`)
```python
from contextlib import contextmanager
from django.db import transaction

@contextmanager
def atomic_warehouse_write():
    # Plain transaction.atomic() avoids SQLite nested-transaction errors
    # while WAL mode + busy_timeout=5000 handles concurrent writers.
    with transaction.atomic():
        yield
```

### Core Invariants
1. **Transfer Point (`A1`) Protection:** `A1` never stores inventory; `LOAD` to `A1` or `UNLOAD` from `A1` returns `400 Bad Request`.
2. **24 Storage Bays (`A2–E5`):** `occupied_count + free_count == 24` at all times.
3. **Collision & Duplicate Safety:** Occupied bay or duplicate active `pallet_number` returns `409 Conflict`.
4. **Idempotency:** `X-Idempotency-Key` prevents duplicate `LOAD` mutations on retries.

---

## 5. Commands Reference

```bash
cd backend
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
python manage.py test tests --verbosity=2
```
