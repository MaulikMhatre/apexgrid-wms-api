import os
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.utils import timezone

from warehouse.models import Location, Pallet, PalletMovement, Shuttle, DailyOccupancySnapshot

User = get_user_model()

SAMPLE_PALLETS = [
    {"pallet_number": "PLT-1001", "barcode": "890123450001", "item_name": "Servo Drive Unit", "quantity": 12, "location_code": "A2"},
    {"pallet_number": "PLT-1002", "barcode": "890123450002", "item_name": "Hydraulic Valve Assembly", "quantity": 48, "location_code": "B3"},
    {"pallet_number": "PLT-1003", "barcode": "890123450003", "item_name": "Linear Actuator Module", "quantity": 6, "location_code": "C1"},
    {"pallet_number": "PLT-1004", "barcode": "890123450004", "item_name": "Pneumatic Cylinder Kit", "quantity": 24, "location_code": "C4"},
    {"pallet_number": "PLT-1005", "barcode": "890123450005", "item_name": "Ball Bearing Set (6205)", "quantity": 100, "location_code": "D2"},
    {"pallet_number": "PLT-1006", "barcode": "890123450006", "item_name": "Stepper Motor NEMA-23", "quantity": 36, "location_code": "E5"},
]

HISTORICAL_OCCUPANCY = [10, 12, 9, 14, 11, 8]


class Command(BaseCommand):
    help = "Idempotently seed the warehouse with demo data."

    def handle(self, *args, **options):
        self._seed_locations()
        self._seed_shuttle()
        technician = self._seed_users()
        self._seed_inventory_and_history(technician)
        self.stdout.write(self.style.SUCCESS("seed_demo completed successfully."))

    def _seed_locations(self):
        cols = ["A", "B", "C", "D", "E"]
        rows = [1, 2, 3, 4, 5]
        for col in cols:
            for row in rows:
                code = f"{col}{row}"
                Location.objects.get_or_create(
                    code=code,
                    defaults={
                        "row": row,
                        "col": col,
                        "is_transfer_point": (col == "A" and row == 1),
                    },
                )
        self.stdout.write(f"  Locations: 25 cells ensured.")

    def _seed_shuttle(self):
        Shuttle.objects.get_or_create(
            identifier="SH-01",
            defaults={"status": "IDLE", "battery_pct": 92, "last_location_code": "A1"},
        )
        self.stdout.write(f"  Shuttle SH-01 ensured.")

    def _seed_users(self):
        demo_accounts = [
            ("ADMIN", os.environ.get("EVAL_ADMIN_USERNAME", "demo_admin"), os.environ.get("EVAL_ADMIN_PASSWORD", "admin-pass-123")),
            ("AUDITOR", os.environ.get("EVAL_AUDITOR_USERNAME", "demo_auditor"), os.environ.get("EVAL_AUDITOR_PASSWORD", "auditor-pass-123")),
            ("TECHNICIAN", os.environ.get("EVAL_TECHNICIAN_USERNAME", "demo_technician"), os.environ.get("EVAL_TECHNICIAN_PASSWORD", "tech-pass-1234")),
        ]
        technician_user = None
        for role, username, password in demo_accounts:
            user, created = User.objects.update_or_create(
                username=username,
                defaults={"role": role, "is_active": True},
            )
            if password:
                user.set_password(password)
                user.save()
            if role == "TECHNICIAN":
                technician_user = user
            action = "created" if created else "updated"
            self.stdout.write(f"  User '{username}' ({role}) {action}.")
        return technician_user

    def _seed_inventory_and_history(self, technician):
        if DailyOccupancySnapshot.objects.count() > 0 or Pallet.objects.count() > 0:
            self.stdout.write("  Inventory & history already seeded, skipping.")
            return

        if not technician:
            self.stdout.write(self.style.WARNING("  No technician user found, skipping inventory seed."))
            return

        now = timezone.now()
        for pallet_data in SAMPLE_PALLETS:
            location = Location.objects.get(code=pallet_data["location_code"])
            pallet = Pallet.objects.create(
                pallet_number=pallet_data["pallet_number"],
                barcode=pallet_data["barcode"],
                item_name=pallet_data["item_name"],
                quantity=pallet_data["quantity"],
                status="STORED",
                location=location,
                loaded_by=technician,
                loaded_at=now,
            )
            PalletMovement.objects.create(
                pallet=pallet,
                location=location,
                actor=technician,
                action="LOAD",
                pallet_number_snapshot=pallet_data["pallet_number"],
                item_name_snapshot=pallet_data["item_name"],
                quantity_snapshot=pallet_data["quantity"],
                occurred_at=now,
            )
            location.version += 1
            location.save()
        self.stdout.write(f"  {len(SAMPLE_PALLETS)} sample pallets loaded.")

        today = now.date()
        for i, occ in enumerate(HISTORICAL_OCCUPANCY):
            d = today - timedelta(days=6 - i)
            DailyOccupancySnapshot.objects.update_or_create(
                date=d,
                defaults={
                    "occupied_count": occ,
                    "free_count": 24 - occ,
                    "is_synthetic_seed": True,
                },
            )
        self.stdout.write(f"  6 historical occupancy snapshots created.")

        live_count = Pallet.objects.filter(status="STORED").count()
        DailyOccupancySnapshot.objects.update_or_create(
            date=today,
            defaults={
                "occupied_count": live_count,
                "free_count": 24 - live_count,
                "is_synthetic_seed": False,
            },
        )
        self.stdout.write(f"  Today's snapshot synced: {live_count}/24 occupied.")

