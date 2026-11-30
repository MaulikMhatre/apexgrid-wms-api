from django.db import models
from django.conf import settings


class Location(models.Model):
    code = models.CharField(max_length=4, unique=True)
    row = models.SmallIntegerField()
    col = models.CharField(max_length=1)
    is_transfer_point = models.BooleanField(default=False)
    version = models.IntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "warehouse_location"
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(code="A1", is_transfer_point=True)
                    | (~models.Q(code="A1") & models.Q(is_transfer_point=False))
                ),
                name="location_transfer_point_check",
            ),
            models.CheckConstraint(
                check=models.Q(row__gte=1, row__lte=5),
                name="location_row_range",
            ),
            models.CheckConstraint(
                check=models.Q(col__in=["A", "B", "C", "D", "E"]),
                name="location_col_valid",
            ),
        ]
        ordering = ["col", "row"]

    def __str__(self):
        return self.code


class Pallet(models.Model):
    STATUS_CHOICES = [("STORED", "Stored"), ("UNLOADED", "Unloaded")]

    pallet_number = models.CharField(max_length=64, db_index=True)
    barcode = models.CharField(max_length=128, db_index=True)
    item_name = models.CharField(max_length=120)
    quantity = models.IntegerField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default="STORED")
    location = models.ForeignKey(
        Location, on_delete=models.PROTECT, null=True, blank=True, related_name="pallets"
    )
    loaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="loaded_pallets",
    )
    unloaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="unloaded_pallets",
    )
    loaded_at = models.DateTimeField(auto_now_add=True)
    unloaded_at = models.DateTimeField(null=True, blank=True)
    idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)

    class Meta:
        db_table = "warehouse_pallet"
        constraints = [
            models.CheckConstraint(
                check=models.Q(quantity__gte=1),
                name="pallet_quantity_positive",
            ),
            models.CheckConstraint(
                check=(
                    models.Q(status="STORED", location__isnull=False, unloaded_at__isnull=True)
                    | models.Q(status="UNLOADED", location__isnull=True, unloaded_at__isnull=False)
                ),
                name="pallet_state_location_consistency",
            ),
            models.CheckConstraint(
                check=models.Q(status__in=["STORED", "UNLOADED"]),
                name="pallet_status_valid",
            ),
            models.UniqueConstraint(
                fields=["location"],
                condition=models.Q(status="STORED"),
                name="uq_active_pallet_per_location",
            ),
            models.UniqueConstraint(
                fields=["pallet_number"],
                condition=models.Q(status="STORED"),
                name="uq_active_pallet_number",
            ),
        ]

    def __str__(self):
        return f"{self.pallet_number} @ {self.location_id or 'UNLOADED'}"


class PalletMovement(models.Model):
    ACTION_CHOICES = [("LOAD", "Load"), ("UNLOAD", "Unload")]

    pallet = models.ForeignKey(Pallet, on_delete=models.PROTECT, related_name="movements")
    location = models.ForeignKey(Location, on_delete=models.PROTECT, related_name="movements")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="movements"
    )
    action = models.CharField(max_length=16, choices=ACTION_CHOICES)
    pallet_number_snapshot = models.CharField(max_length=64)
    item_name_snapshot = models.CharField(max_length=120)
    quantity_snapshot = models.IntegerField()
    occurred_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "warehouse_palletmovement"
        constraints = [
            models.CheckConstraint(
                check=models.Q(action__in=["LOAD", "UNLOAD"]),
                name="movement_action_valid",
            ),
        ]
        ordering = ["-occurred_at"]

    def __str__(self):
        return f"{self.action} {self.pallet_number_snapshot} @ {self.location.code}"


class Shuttle(models.Model):
    STATUS_CHOICES = [
        ("IDLE", "Idle"),
        ("ACTIVE", "Active"),
        ("CHARGING", "Charging"),
        ("MAINTENANCE", "Maintenance"),
    ]

    identifier = models.CharField(max_length=32, unique=True)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default="IDLE")
    battery_pct = models.SmallIntegerField(default=100)
    last_location_code = models.CharField(max_length=4, default="A1")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "warehouse_shuttle"
        constraints = [
            models.CheckConstraint(
                check=models.Q(battery_pct__gte=0, battery_pct__lte=100),
                name="shuttle_battery_range",
            ),
            models.CheckConstraint(
                check=models.Q(status__in=["IDLE", "ACTIVE", "CHARGING", "MAINTENANCE"]),
                name="shuttle_status_valid",
            ),
        ]

    def __str__(self):
        return self.identifier


class DailyOccupancySnapshot(models.Model):
    date = models.DateField(unique=True)
    occupied_count = models.SmallIntegerField()
    free_count = models.SmallIntegerField()
    is_synthetic_seed = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "warehouse_dailyoccupancysnapshot"
        constraints = [
            models.CheckConstraint(
                check=models.Q(occupied_count__gte=0, occupied_count__lte=24),
                name="snapshot_occupied_range",
            ),
            models.CheckConstraint(
                check=models.Q(free_count__gte=0, free_count__lte=24),
                name="snapshot_free_range",
            ),
        ]
        ordering = ["-date"]

    def __str__(self):
        return f"{self.date}: {self.occupied_count}/24"

