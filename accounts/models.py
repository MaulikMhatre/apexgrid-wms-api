from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    ROLE_CHOICES = [
        ("ADMIN", "Admin"),
        ("AUDITOR", "Auditor"),
        ("TECHNICIAN", "Technician"),
    ]

    role = models.CharField(max_length=16, choices=ROLE_CHOICES, default="AUDITOR")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    email = models.EmailField(blank=True, default="")
    first_name = None
    last_name = None

    class Meta:
        db_table = "users_user"
        constraints = [
            models.CheckConstraint(
                check=models.Q(role__in=["ADMIN", "AUDITOR", "TECHNICIAN"]),
                name="user_role_valid",
            ),
        ]

    def __str__(self):
        return f"{self.username} ({self.role})"

