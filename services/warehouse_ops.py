from django.utils import timezone
from django.db import transaction
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync

from warehouse.models import Location, Pallet, PalletMovement, Shuttle, DailyOccupancySnapshot
from .locking import atomic_warehouse_write


def _broadcast(event_type, location_code):
    from warehouse.models import Pallet

    revision = Pallet.objects.count()
    channel_layer = get_channel_layer()
    if channel_layer:
        try:
            async_to_sync(channel_layer.group_send)(
                "warehouse_updates",
                {
                    "type": "warehouse.updated",
                    "event": event_type,
                    "location_code": location_code,
                    "revision": revision,
                    "timestamp": timezone.now().isoformat(),
                },
            )
        except Exception:
            pass


def _update_today_snapshot():
    today = timezone.now().date()
    occupied = Pallet.objects.filter(status="STORED").count()
    free = 24 - occupied
    DailyOccupancySnapshot.objects.update_or_create(
        date=today,
        defaults={
            "occupied_count": occupied,
            "free_count": free,
            "is_synthetic_seed": False,
        },
    )


def _get_revision():
    return Pallet.objects.count()


def load_pallet(actor, pallet_number, barcode, item_name, quantity, destination_code, idempotency_key=None):
    if idempotency_key:
        existing = Pallet.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            snapshot = get_warehouse_snapshot()
            return snapshot

    with atomic_warehouse_write():
        try:
            location = Location.objects.select_for_update().get(code=destination_code)
        except Location.DoesNotExist:
            return {
                "error": {
                    "code": "NOT_FOUND",
                    "message": f"Location '{destination_code}' does not exist.",
                },
                "_status": 404,
            }

        if location.is_transfer_point:
            return {
                "error": {
                    "code": "TRANSFER_POINT_NOT_STORABLE",
                    "message": "Cannot store a pallet at transfer point A1.",
                    "field_errors": {"destination_location": ["A1 is a transfer point, not a storage cell."]},
                },
                "_status": 400,
            }

        if Pallet.objects.filter(location=location, status="STORED").exists():
            return {
                "error": {
                    "code": "LOCATION_OCCUPIED",
                    "message": f"Storage location {location.code} is already occupied.",
                    "field_errors": {"destination_location": [f"Location {location.code} is currently occupied."]},
                },
                "_status": 409,
            }

        if Pallet.objects.filter(pallet_number=pallet_number, status="STORED").exists():
            return {
                "error": {
                    "code": "DUPLICATE_PALLET_NUMBER",
                    "message": f"An active pallet with number '{pallet_number}' already exists.",
                    "field_errors": {"pallet_number": [f"Pallet number '{pallet_number}' is already in use."]},
                },
                "_status": 409,
            }

        now = timezone.now()
        pallet = Pallet.objects.create(
            pallet_number=pallet_number,
            barcode=barcode,
            item_name=item_name,
            quantity=quantity,
            status="STORED",
            location=location,
            loaded_by=actor,
            loaded_at=now,
            idempotency_key=idempotency_key,
        )
        PalletMovement.objects.create(
            pallet=pallet,
            location=location,
            actor=actor,
            action="LOAD",
            pallet_number_snapshot=pallet_number,
            item_name_snapshot=item_name,
            quantity_snapshot=quantity,
            occurred_at=now,
        )
        location.version += 1
        location.save()

        shuttle = Shuttle.objects.first()
        if shuttle:
            shuttle.last_location_code = location.code
            shuttle.save()

        _update_today_snapshot()

        transaction.on_commit(lambda: _broadcast("LOAD", location.code))

    return get_warehouse_snapshot()


def unload_pallet(actor, location_code):
    with atomic_warehouse_write():
        try:
            location = Location.objects.select_for_update().get(code=location_code)
        except Location.DoesNotExist:
            return {
                "error": {
                    "code": "NOT_FOUND",
                    "message": f"Location '{location_code}' does not exist.",
                },
                "_status": 404,
            }

        if location.is_transfer_point:
            return {
                "error": {
                    "code": "INVALID_LOCATION",
                    "message": "Cannot unload from transfer point A1.",
                },
                "_status": 400,
            }

        pallet = Pallet.objects.select_for_update().filter(
            location=location, status="STORED"
        ).first()

        if not pallet:
            return {
                "error": {
                    "code": "LOCATION_ALREADY_FREE",
                    "message": f"No stored pallet at location {location.code}.",
                },
                "_status": 409,
            }

        now = timezone.now()
        pallet.status = "UNLOADED"
        pallet.location = None
        pallet.unloaded_by = actor
        pallet.unloaded_at = now
        pallet.save()

        PalletMovement.objects.create(
            pallet=pallet,
            location=location,
            actor=actor,
            action="UNLOAD",
            pallet_number_snapshot=pallet.pallet_number,
            item_name_snapshot=pallet.item_name,
            quantity_snapshot=pallet.quantity,
            occurred_at=now,
        )

        location.version += 1
        location.save()

        shuttle = Shuttle.objects.first()
        if shuttle:
            shuttle.last_location_code = "A1"
            shuttle.save()

        _update_today_snapshot()

        transaction.on_commit(lambda: _broadcast("UNLOAD", location.code))

    return get_warehouse_snapshot()


def get_warehouse_snapshot():
    locations = Location.objects.all().order_by("col", "row")
    active_pallets = Pallet.objects.filter(status="STORED").select_related("loaded_by", "location")
    pallet_map = {p.location_id: p for p in active_pallets}
    shuttle = Shuttle.objects.first()

    occupied_count = len(pallet_map)
    free_count = 24 - occupied_count

    loc_data = []
    for loc in locations:
        p = pallet_map.get(loc.id)
        loc._active_pallet = p
        from warehouse.serializers import LocationSerializer
        loc_data.append(LocationSerializer(loc).data)

    shuttle_data = None
    if shuttle:
        from warehouse.serializers import ShuttleSerializer
        shuttle_data = ShuttleSerializer(shuttle).data

    return {
        "revision": Pallet.objects.count(),
        "server_time": timezone.now().isoformat(),
        "summary": {
            "total_capacity": 24,
            "occupied_count": occupied_count,
            "free_count": free_count,
        },
        "shuttle": shuttle_data,
        "locations": loc_data,
    }

