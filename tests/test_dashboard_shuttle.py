from django.core.management import call_command
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from warehouse.models import DailyOccupancySnapshot, Location


class DashboardAndShuttleTests(TestCase):
    def setUp(self):
        call_command("seed_demo")
        self.client = APIClient()

    def test_health_endpoint_unauthenticated(self):
        res = self.client.get("/health/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["status"], "ok")

    def test_shuttle_and_auditor_dashboard(self):
        login = self.client.post(
            "/api/v1/auth/login/",
            {"username": "demo_auditor", "password": "auditor-pass-123"},
            format="json",
        )
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

        shuttle_res = self.client.get("/api/v1/shuttle/")
        self.assertEqual(shuttle_res.status_code, status.HTTP_200_OK)
        self.assertEqual(shuttle_res.data["identifier"], "SH-01")
        self.assertIn("battery_pct", shuttle_res.data)

        dash_res = self.client.get("/api/v1/auditor/dashboard/")
        self.assertEqual(dash_res.status_code, status.HTTP_200_OK)
        self.assertEqual(dash_res.data["total_capacity"], 24)
        self.assertEqual(
            dash_res.data["occupied_count"] + dash_res.data["free_count"],
            24,
        )
        self.assertEqual(len(dash_res.data["history_7_days"]), 7)

    def test_seed_demo_is_idempotent(self):
        loc_count_before = Location.objects.count()
        snap_count_before = DailyOccupancySnapshot.objects.count()
        call_command("seed_demo")
        self.assertEqual(Location.objects.count(), loc_count_before)
        self.assertEqual(DailyOccupancySnapshot.objects.count(), snap_count_before)
