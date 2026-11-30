# ApexGrid Logistics — Automated 5×5 WMS Backend API

Django + Django REST Framework + Channels (ASGI) backend for **ApexGrid Logistics**, powering a deterministic `5×5` automated Warehouse Management System (`A1–E5`) with ACID-locked pallet transactions, JWT authentication, RBAC, and real-time WebSocket broadcasts.

---

## System Overview

- **Grid Topology:** `25` bays (`A1–E5`), where **`A1`** is the sole transient entry/exit transfer point (never holds stored inventory) and **`A2–E5`** are `24` physical storage bays.
- **ACID Concurrency:** `load_pallet()` and `unload_pallet()` execute inside `transaction.atomic()` with `select_for_update()` and `X-Idempotency-Key` replay protection.
- **RBAC:** `ADMIN`, `TECHNICIAN`, and `AUDITOR` roles enforced at the DRF permission layer. Self-registered accounts are created inactive (`is_active=False`) until approved by an `ADMIN`.
- **Real-Time Sync:** Django Channels WebSocket (`/ws/warehouse/`) authenticated via JWT query/header middleware, broadcasting state revisions on every `LOAD` or `UNLOAD`.

---

## Architecture Diagram

```mermaid
flowchart LR
  Client["React + TypeScript UI"] -->|REST + JWT + X-Idempotency-Key| DRF["Django REST Framework"]
  Client <-->|WebSocket /ws/warehouse/| Channels["Django Channels (ASGI)"]
  DRF --> Services["services/warehouse_ops.py<br/>transaction.atomic() + select_for_update()"]
  Services --> DB[("SQLite (WAL) / PostgreSQL")]
  Services -->|Broadcast Revision| Channels
```

---

## Key API Endpoints

| Method & Path | Description | Roles |
| --- | --- | --- |
| `GET /health/` | Unauthenticated health check | Public |
| `POST /api/v1/auth/login/` | JWT login (`403 ACCOUNT_PENDING_APPROVAL` if inactive) | Public |
| `POST /api/v1/auth/register/` | Self-registration (creates pending inactive user) | Public |
| `POST /api/v1/auth/refresh/` | Refresh JWT access token | Authenticated |
| `GET /api/v1/auth/me/` | Current user profile & role | Authenticated |
| `GET /api/v1/warehouse/state/` | Full `5×5` grid state + revision | `ADMIN`, `AUDITOR`, `TECHNICIAN` |
| `POST /api/v1/warehouse/load/` | Load pallet via `A1` into `A2–E5` | `ADMIN`, `TECHNICIAN` |
| `POST /api/v1/warehouse/unload/` | Unload pallet from `A2–E5` via `A1` | `ADMIN`, `TECHNICIAN` |
| `GET /api/v1/warehouse/movements/` | Paginated, filterable (`action`, `location`, `q`) ledger | `ADMIN`, `AUDITOR`, `TECHNICIAN` |
| `GET /api/v1/pallets/<pallet_number>/` | Pallet lifecycle & movement history | `ADMIN`, `AUDITOR`, `TECHNICIAN` |
| `GET /api/v1/shuttle/` | Shuttle `SH-01` DB state | `ADMIN`, `AUDITOR`, `TECHNICIAN` |
| `GET /api/v1/auditor/dashboard/` | Occupancy KPIs & 7-day history (`history_7_days`) | `ADMIN`, `AUDITOR` |
| `GET/POST/PATCH/DELETE /api/v1/admin/users/` | User & role administration | `ADMIN` |

---

## Setup, Run & Test

```bash
cd backend
python -m venv ../venv
# Activate venv, then:
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000 --noreload
```

**Demo Usernames:** `demo_admin`, `demo_auditor`, `demo_technician` (seeded idempotently by `seed_demo`).

### Automated Tests

```bash
cd backend
python manage.py test tests --verbosity=2
```
