from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

User = get_user_model()


class WarehouseOpsTests(TestCase):
    def setUp(self):
        call_command("seed_demo")
        self.client = APIClient()
        self.tech = User.objects.get(username="demo_technician")
        res = self.client.post(
            "/api/v1/auth/login/",
            {"username": "demo_technician", "password": "tech-pass-1234"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {res.data['access']}")

    def _first_free_bay(self) -> str:
        state = self.client.get("/api/v1/warehouse/state/").data
        free_bays = [loc["code"] for loc in state["locations"] if loc["state"] == "FREE"]
        self.assertTrue(len(free_bays) > 0)
        return free_bays[0]

    def test_a1_transfer_point_protection(self):
        load_a1 = self.client.post(
            "/api/v1/warehouse/load/",
            {
                "pallet_number": "PLT-A1-ERR",
                "barcode": "BC-A1-ERR",
                "item_name": "Invalid Target",
                "quantity": 1,
                "destination_location": "A1",
            },
            format="json",
        )
        self.assertEqual(load_a1.status_code, status.HTTP_400_BAD_REQUEST)

        unload_a1 = self.client.post(
            "/api/v1/warehouse/unload/",
            {"location_code": "A1"},
            format="json",
        )
        self.assertEqual(unload_a1.status_code, status.HTTP_400_BAD_REQUEST)

    def test_load_unload_lifecycle_and_audit_trail(self):
        bay = self._first_free_bay()
        load_res = self.client.post(
            "/api/v1/warehouse/load/",
            {
                "pallet_number": "PLT-TEST-100",
                "barcode": "BC-TEST-100",
                "item_name": "Test Widget",
                "quantity": 10,
                "destination_location": bay,
            },
            HTTP_X_IDEMPOTENCY_KEY="idem-test-100",
            format="json",
        )
        self.assertEqual(load_res.status_code, status.HTTP_201_CREATED)

        # Idempotency replay returns 200/201 without duplicating
        replay_res = self.client.post(
            "/api/v1/warehouse/load/",
            {
                "pallet_number": "PLT-TEST-100",
                "barcode": "BC-TEST-100",
                "item_name": "Test Widget",
                "quantity": 10,
                "destination_location": bay,
            },
            HTTP_X_IDEMPOTENCY_KEY="idem-test-100",
            format="json",
        )
        self.assertIn(replay_res.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))

        # Duplicate active pallet_number rejected with 409
        other_bay = self._first_free_bay()
        dup_res = self.client.post(
            "/api/v1/warehouse/load/",
            {
                "pallet_number": "PLT-TEST-100",
                "barcode": "BC-TEST-100-DUP",
                "item_name": "Dup Widget",
                "quantity": 5,
                "destination_location": other_bay,
            },
            format="json",
        )
        self.assertEqual(dup_res.status_code, status.HTTP_409_CONFLICT)

        # Occupied bay collision rejected with 409
        occ_res = self.client.post(
            "/api/v1/warehouse/load/",
            {
                "pallet_number": "PLT-TEST-101",
                "barcode": "BC-TEST-101",
                "item_name": "Collision Widget",
                "quantity": 5,
                "destination_location": bay,
            },
            format="json",
        )
        self.assertEqual(occ_res.status_code, status.HTTP_409_CONFLICT)

        # Unload via A1
        unload_res = self.client.post(
            "/api/v1/warehouse/unload/",
            {"location_code": bay},
            format="json",
        )
        self.assertEqual(unload_res.status_code, status.HTTP_200_OK)

        # Pallet detail endpoint
        pallet_res = self.client.get("/api/v1/pallets/PLT-TEST-100/")
        self.assertEqual(pallet_res.status_code, status.HTTP_200_OK)
        self.assertEqual(pallet_res.data["status"], "UNLOADED")
        self.assertEqual(len(pallet_res.data["movements"]), 2)

        # Movements filtering
        mov_res = self.client.get(f"/api/v1/warehouse/movements/?q=PLT-TEST-100&location={bay}")
        self.assertEqual(mov_res.status_code, status.HTTP_200_OK)
        self.assertEqual(mov_res.data["count"], 2)
