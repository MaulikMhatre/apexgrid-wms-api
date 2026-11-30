# AI Usage Disclosure — ApexGrid Logistics Backend API

This document provides a transparent, engineering-level breakdown of how AI coding assistants were used during the development of the **ApexGrid Logistics** backend (`backend/`), alongside the work driven, debugged, and verified directly by the developer.

**Overall Split:** Approximately **60% AI-assisted** (boilerplate scaffolding, serializer/view templates, test stubs, documentation) and **40% developer-driven** (domain invariants, SQLite/transaction concurrency debugging, RBAC enforcement, and live verification).

---

## 1. Breakdown by Engineering Area

| Area | AI-Assisted (~60%) | Developer-Driven (~40%) |
| --- | --- | --- |
| **Models, Serializers & Views** | Initial DRF view/serializer scaffolding and URL routing boilerplate. | `A1` transfer-point invariants, `409` conflict handling, `X-Idempotency-Key` replay safety, and standardized error envelopes. |
| **Concurrency & Locking** | Initial `atomic_warehouse_write()` context manager draft. | Diagnosing and fixing SQLite `cannot start a transaction within a transaction` (`BEGIN IMMEDIATE` inside `transaction.atomic()`), configuring WAL mode + `busy_timeout=5000`. |
| **Auth & RBAC** | SimpleJWT configuration and initial permission class templates. | Inactive-user `403 ACCOUNT_PENDING_APPROVAL` login handling, admin self-lockout protection, and strict role matrix enforcement. |
| **Testing & Docs** | Initial `TestCase` / `APIClient` test structure and `README.md` formatting. | Fixing `history_7_days` response assertions, verifying `seed_demo` idempotency, and running `manage.py test`. |

---

## 2. Quality Gates Applied to All AI-Assisted Output

Every AI-generated or AI-modified file was reviewed and validated through:
- **Django System & Migration Checks:** `python manage.py check` and `python manage.py migrate`
- **Automated Integration & Domain Tests:** `python manage.py test tests --verbosity=2`
- **Live End-to-End Verification:** Exercised against the React/Playwright frontend suite (`127.0.0.1:8000`)
- **Security & Hygiene:** Environment-based secrets, `.gitignore` rules for `*.sqlite3` and `.env`, and strict role-based permissions.
