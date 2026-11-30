from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient
from rest_framework import status

from warehouse.models import Location, Pallet, Shuttle, DailyOccupancySnapshot

User = get_user_model()

TEST_CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels.layers.InMemoryChannelLayer",
    },
}


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class HealthCheckTest(TestCase):
    def test_health_returns_ok(self):
        client = APIClient()
        resp = client.get("/health/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "ok")
        self.assertEqual(resp.data["db"], "ok")


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class AuthTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(username="testuser", password="testpass123", role="TECHNICIAN")

    def test_login_success(self):
        resp = self.client.post("/api/v1/auth/login/", {"username": "testuser", "password": "testpass123"})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("access", resp.data)
        self.assertIn("refresh", resp.data)
        self.assertEqual(resp.data["user"]["username"], "testuser")
        self.assertEqual(resp.data["user"]["role"], "TECHNICIAN")

    def test_login_bad_password(self):
        resp = self.client.post("/api/v1/auth/login/", {"username": "testuser", "password": "wrong"})
        self.assertEqual(resp.status_code, 401)

    def test_me_authenticated(self):
        resp = self.client.post("/api/v1/auth/login/", {"username": "testuser", "password": "testpass123"})
        token = resp.data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        resp = self.client.get("/api/v1/auth/me/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["username"], "testuser")

    def test_me_unauthenticated(self):
        resp = self.client.get("/api/v1/auth/me/")
        self.assertEqual(resp.status_code, 401)


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class RBACTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self._seed_grid()
        Shuttle.objects.get_or_create(identifier="SH-01", defaults={"status": "IDLE", "battery_pct": 92})
        self.admin = User.objects.create_user(username="admin1", password="admin-pass-123", role="ADMIN")
        self.technician = User.objects.create_user(username="tech1", password="tech-pass-1234", role="TECHNICIAN")
        self.auditor = User.objects.create_user(username="audit1", password="audit-pass-123", role="AUDITOR")

    def _seed_grid(self):
        for col in ["A", "B", "C", "D", "E"]:
            for row in range(1, 6):
                code = f"{col}{row}"
                Location.objects.get_or_create(
                    code=code,
                    defaults={"row": row, "col": col, "is_transfer_point": (col == "A" and row == 1)},
                )

    def _login(self, username, password):
        resp = self.client.post("/api/v1/auth/login/", {"username": username, "password": password})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['access']}")

    def test_auditor_cannot_load(self):
        self._login("audit1", "audit-pass-123")
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-X1", "barcode": "123", "item_name": "Test", "quantity": 1, "destination_location": "B2",
        })
        self.assertEqual(resp.status_code, 403)

    def test_auditor_cannot_unload(self):
        self._login("audit1", "audit-pass-123")
        resp = self.client.post("/api/v1/warehouse/unload/", {"location_code": "B2"})
        self.assertEqual(resp.status_code, 403)

    def test_technician_cannot_access_dashboard(self):
        self._login("tech1", "tech-pass-1234")
        resp = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(resp.status_code, 403)

    def test_technician_cannot_manage_users(self):
        self._login("tech1", "tech-pass-1234")
        resp = self.client.get("/api/v1/admin/users/")
        self.assertEqual(resp.status_code, 403)

    def test_auditor_can_access_dashboard(self):
        self._login("audit1", "audit-pass-123")
        resp = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(resp.status_code, 200)

    def test_admin_can_access_dashboard(self):
        self._login("admin1", "admin-pass-123")
        resp = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(resp.status_code, 200)

    def test_admin_can_load(self):
        self._login("admin1", "admin-pass-123")
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-ADMIN1", "barcode": "456", "item_name": "Admin Test", "quantity": 5, "destination_location": "B2",
        })
        self.assertEqual(resp.status_code, 201)

    def test_technician_can_load(self):
        self._login("tech1", "tech-pass-1234")
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-TECH1", "barcode": "789", "item_name": "Tech Test", "quantity": 3, "destination_location": "C3",
        })
        self.assertEqual(resp.status_code, 201)


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class WarehouseOperationsTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        for col in ["A", "B", "C", "D", "E"]:
            for row in range(1, 6):
                code = f"{col}{row}"
                Location.objects.get_or_create(
                    code=code,
                    defaults={"row": row, "col": col, "is_transfer_point": (col == "A" and row == 1)},
                )
        Shuttle.objects.get_or_create(identifier="SH-01", defaults={"status": "IDLE", "battery_pct": 92})
        self.tech = User.objects.create_user(username="tech_ops", password="tech-pass-1234", role="TECHNICIAN")
        resp = self.client.post("/api/v1/auth/login/", {"username": "tech_ops", "password": "tech-pass-1234"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['access']}")

    def test_load_to_a1_rejected(self):
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-A1X", "barcode": "111", "item_name": "Bad", "quantity": 1, "destination_location": "A1",
        })
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["error"]["code"], "TRANSFER_POINT_NOT_STORABLE")

    def test_load_unload_cycle(self):
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-CYCLE1", "barcode": "222", "item_name": "Cycle Item", "quantity": 10, "destination_location": "D4",
        })
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(Pallet.objects.filter(pallet_number="PLT-CYCLE1", status="STORED").exists())

        resp = self.client.post("/api/v1/warehouse/unload/", {"location_code": "D4"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Pallet.objects.filter(pallet_number="PLT-CYCLE1", status="STORED").exists())
        self.assertTrue(Pallet.objects.filter(pallet_number="PLT-CYCLE1", status="UNLOADED").exists())

    def test_load_occupied_location_conflict(self):
        self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-OCC1", "barcode": "333", "item_name": "First", "quantity": 1, "destination_location": "B2",
        })
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-OCC2", "barcode": "444", "item_name": "Second", "quantity": 1, "destination_location": "B2",
        })
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["error"]["code"], "LOCATION_OCCUPIED")

    def test_duplicate_active_pallet_number(self):
        self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-DUP1", "barcode": "555", "item_name": "Dup", "quantity": 1, "destination_location": "C2",
        })
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-DUP1", "barcode": "666", "item_name": "Dup2", "quantity": 1, "destination_location": "C3",
        })
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["error"]["code"], "DUPLICATE_PALLET_NUMBER")

    def test_unload_free_location(self):
        resp = self.client.post("/api/v1/warehouse/unload/", {"location_code": "E1"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["error"]["code"], "LOCATION_ALREADY_FREE")

    def test_load_zero_quantity_rejected(self):
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-ZERO", "barcode": "000", "item_name": "Zero", "quantity": 0, "destination_location": "D3",
        })
        self.assertEqual(resp.status_code, 400)

    def test_load_negative_quantity_rejected(self):
        resp = self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-NEG", "barcode": "000", "item_name": "Neg", "quantity": -5, "destination_location": "D3",
        })
        self.assertEqual(resp.status_code, 400)

    def test_warehouse_state_endpoint(self):
        resp = self.client.get("/api/v1/warehouse/state/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("revision", resp.data)
        self.assertIn("summary", resp.data)
        self.assertIn("locations", resp.data)
        self.assertEqual(len(resp.data["locations"]), 25)
        self.assertEqual(resp.data["summary"]["total_capacity"], 24)

    def test_shuttle_endpoint(self):
        resp = self.client.get("/api/v1/shuttle/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["identifier"], "SH-01")

    def test_idempotency_key(self):
        resp1 = self.client.post(
            "/api/v1/warehouse/load/",
            {"pallet_number": "PLT-IDEMP", "barcode": "999", "item_name": "Idemp", "quantity": 1, "destination_location": "E3"},
            HTTP_X_IDEMPOTENCY_KEY="test-key-123",
        )
        self.assertEqual(resp1.status_code, 201)
        resp2 = self.client.post(
            "/api/v1/warehouse/load/",
            {"pallet_number": "PLT-IDEMP2", "barcode": "998", "item_name": "Idemp2", "quantity": 1, "destination_location": "E4"},
            HTTP_X_IDEMPOTENCY_KEY="test-key-123",
        )
        self.assertEqual(resp2.status_code, 201)
        self.assertEqual(Pallet.objects.filter(idempotency_key="test-key-123").count(), 1)


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class AdminUserManagementTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(username="admin_mgr", password="admin-pass-123", role="ADMIN")
        resp = self.client.post("/api/v1/auth/login/", {"username": "admin_mgr", "password": "admin-pass-123"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['access']}")

    def test_create_user(self):
        resp = self.client.post("/api/v1/admin/users/", {"username": "newuser", "password": "newpass12345", "role": "TECHNICIAN"})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["username"], "newuser")
        self.assertEqual(resp.data["role"], "TECHNICIAN")

    def test_list_users(self):
        resp = self.client.get("/api/v1/admin/users/")
        self.assertEqual(resp.status_code, 200)
        self.assertGreaterEqual(len(resp.data), 1)

    def test_delete_self_forbidden(self):
        resp = self.client.delete(f"/api/v1/admin/users/{self.admin.pk}/")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["error"]["code"], "SELF_LOCKOUT_FORBIDDEN")

    def test_update_user_role(self):
        user = User.objects.create_user(username="target_role", password="pass12345678", role="AUDITOR")
        resp = self.client.patch(f"/api/v1/admin/users/{user.pk}/", {"role": "TECHNICIAN"})
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.role, "TECHNICIAN")

    def test_reset_password(self):
        user = User.objects.create_user(username="target_pw", password="oldpass12345", role="AUDITOR")
        resp = self.client.post(f"/api/v1/admin/users/{user.pk}/reset-password/", {"password": "newpass12345"})
        self.assertEqual(resp.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.check_password("newpass12345"))

    def test_deactivate_self_forbidden(self):
        resp = self.client.patch(f"/api/v1/admin/users/{self.admin.pk}/", {"is_active": False})
        self.assertEqual(resp.status_code, 400)

    def test_demote_last_admin_forbidden(self):
        resp = self.client.patch(f"/api/v1/admin/users/{self.admin.pk}/", {"role": "AUDITOR"})
        self.assertEqual(resp.status_code, 400)


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class DashboardTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        for col in ["A", "B", "C", "D", "E"]:
            for row in range(1, 6):
                code = f"{col}{row}"
                Location.objects.get_or_create(
                    code=code,
                    defaults={"row": row, "col": col, "is_transfer_point": (col == "A" and row == 1)},
                )
        Shuttle.objects.get_or_create(identifier="SH-01", defaults={"status": "IDLE", "battery_pct": 92})
        self.auditor = User.objects.create_user(username="dash_auditor", password="audit-pass-123", role="AUDITOR")
        self.tech = User.objects.create_user(username="dash_tech", password="tech-pass-1234", role="TECHNICIAN")

    def _login(self, username, password):
        resp = self.client.post("/api/v1/auth/login/", {"username": username, "password": password})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {resp.data['access']}")

    def test_dashboard_7_day_history(self):
        from datetime import timedelta
        from django.utils import timezone

        today = timezone.now().date()
        for i, occ in enumerate([10, 12, 9, 14, 11, 8]):
            d = today - timedelta(days=6 - i)
            DailyOccupancySnapshot.objects.create(
                date=d, occupied_count=occ, free_count=24 - occ, is_synthetic_seed=True,
            )

        self._login("dash_auditor", "audit-pass-123")
        resp = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data["history_7_days"]), 7)
        self.assertEqual(resp.data["occupied_count"], 0)
        self.assertEqual(resp.data["free_count"], 24)
        self.assertEqual(resp.data["total_capacity"], 24)

        for entry in resp.data["history_7_days"]:
            self.assertEqual(entry["occupied_count"] + entry["free_count"], 24)

    def test_dashboard_reflects_live_count(self):
        self._login("dash_tech", "tech-pass-1234")
        self.client.post("/api/v1/warehouse/load/", {
            "pallet_number": "PLT-DASH1", "barcode": "111", "item_name": "Dashboard Test", "quantity": 5, "destination_location": "B2",
        })
        self._login("dash_auditor", "audit-pass-123")
        resp = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(resp.data["occupied_count"], 1)
        self.assertEqual(resp.data["free_count"], 23)


@override_settings(CHANNEL_LAYERS=TEST_CHANNEL_LAYERS)
class SeedDemoIdempotencyTest(TestCase):
    def test_seed_demo_twice_idempotent(self):
        from django.core.management import call_command
        call_command("seed_demo")
        user_count_1 = User.objects.count()
        pallet_count_1 = Pallet.objects.count()
        location_count_1 = Location.objects.count()

        call_command("seed_demo")
        user_count_2 = User.objects.count()
        pallet_count_2 = Pallet.objects.count()
        location_count_2 = Location.objects.count()

        self.assertEqual(user_count_1, user_count_2)
        self.assertEqual(pallet_count_1, pallet_count_2)
        self.assertEqual(location_count_1, location_count_2)
        self.assertEqual(location_count_2, 25)

