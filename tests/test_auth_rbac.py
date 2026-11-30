from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

User = get_user_model()


class AuthAndRbacTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username="test_admin",
            email="admin@example.com",
            password="admin-pass-123",
            role="ADMIN",
            is_active=True,
        )
        self.technician = User.objects.create_user(
            username="test_tech",
            email="tech@example.com",
            password="tech-pass-1234",
            role="TECHNICIAN",
            is_active=True,
        )
        self.auditor = User.objects.create_user(
            username="test_auditor",
            email="auditor@example.com",
            password="auditor-pass-123",
            role="AUDITOR",
            is_active=True,
        )

    def _login(self, username: str, password: str) -> str:
        res = self.client.post(
            "/api/v1/auth/login/",
            {"username": username, "password": password},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        return res.data["access"]

    def test_login_refresh_and_me(self):
        res = self.client.post(
            "/api/v1/auth/login/",
            {"username": "test_admin", "password": "admin-pass-123"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        access = res.data["access"]
        refresh = res.data["refresh"]

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        me_res = self.client.get("/api/v1/auth/me/")
        self.assertEqual(me_res.status_code, status.HTTP_200_OK)
        self.assertEqual(me_res.data["username"], "test_admin")
        self.assertEqual(me_res.data["role"], "ADMIN")

        ref_res = self.client.post(
            "/api/v1/auth/refresh/",
            {"refresh": refresh},
            format="json",
        )
        self.assertEqual(ref_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", ref_res.data)

    def test_register_creates_active_user_and_returns_tokens(self):
        reg_res = self.client.post(
            "/api/v1/auth/register/",
            {
                "username": "new_operator",
                "email": "newop@example.com",
                "password": "newop-pass-123",
            },
            format="json",
        )
        self.assertEqual(reg_res.status_code, status.HTTP_201_CREATED)
        self.assertIn("access", reg_res.data)
        self.assertIn("refresh", reg_res.data)
        user = User.objects.get(username="new_operator")
        self.assertTrue(user.is_active)
        self.assertEqual(user.role, "TECHNICIAN")

        login_res = self.client.post(
            "/api/v1/auth/login/",
            {"username": "new_operator", "password": "newop-pass-123"},
            format="json",
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", login_res.data)

    def test_unauthenticated_requests_return_401(self):
        for path in [
            "/api/v1/auth/me/",
            "/api/v1/warehouse/state/",
            "/api/v1/shuttle/",
            "/api/v1/auditor/dashboard/",
            "/api/v1/admin/users/",
        ]:
            res = self.client.get(path)
            self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED, path)

    def test_rbac_enforcement_across_roles(self):
        # Auditor: allowed on auditor dashboard & warehouse state, forbidden on load/unload/admin
        auditor_token = self._login("test_auditor", "auditor-pass-123")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {auditor_token}")
        self.assertEqual(self.client.get("/api/v1/auditor/dashboard/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/v1/warehouse/state/").status_code, status.HTTP_200_OK)
        self.assertEqual(self.client.get("/api/v1/admin/users/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(
            self.client.post("/api/v1/warehouse/load/", {}, format="json").status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Technician: forbidden on auditor dashboard & admin users
        tech_token = self._login("test_tech", "tech-pass-1234")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {tech_token}")
        self.assertEqual(self.client.get("/api/v1/auditor/dashboard/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.get("/api/v1/admin/users/").status_code, status.HTTP_403_FORBIDDEN)

        # Admin: allowed on admin users & self-lockout protection
        admin_token = self._login("test_admin", "admin-pass-123")
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {admin_token}")
        self.assertEqual(self.client.get("/api/v1/admin/users/").status_code, status.HTTP_200_OK)
        lockout_res = self.client.patch(
            f"/api/v1/admin/users/{self.admin.id}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(lockout_res.status_code, status.HTTP_400_BAD_REQUEST)
