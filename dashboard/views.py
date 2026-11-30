from datetime import timedelta
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from accounts.permissions import IsAuditorOrAdmin
from warehouse.models import Pallet, PalletMovement, DailyOccupancySnapshot


@api_view(["GET"])
@permission_classes([IsAuditorOrAdmin])
def auditor_dashboard(request):
    today = timezone.now().date()
    occupied = Pallet.objects.filter(status="STORED").count()
    free = 24 - occupied

    seven_days_ago = today - timedelta(days=6)
    snapshots = DailyOccupancySnapshot.objects.filter(
        date__gte=seven_days_ago, date__lte=today
    ).order_by("date")

    snapshot_map = {s.date: s for s in snapshots}
    history = []
    for i in range(7):
        d = seven_days_ago + timedelta(days=i)
        if d == today:
            occ = occupied
            fre = free
        elif d in snapshot_map:
            occ = snapshot_map[d].occupied_count
            fre = snapshot_map[d].free_count
        else:
            occ = 0
            fre = 24
        history.append({
            "date": d.isoformat(),
            "occupied_count": occ,
            "free_count": fre,
            "utilization_pct": round(occ / 24 * 100, 1),
        })

    active_pallets = Pallet.objects.filter(status="STORED").select_related(
        "location", "loaded_by"
    ).order_by("-loaded_at")

    active_list = [
        {
            "id": p.id,
            "pallet_number": p.pallet_number,
            "barcode": p.barcode,
            "item_name": p.item_name,
            "quantity": p.quantity,
            "location_code": p.location.code if p.location else None,
            "loaded_at": p.loaded_at.isoformat(),
            "loaded_by": p.loaded_by.username,
        }
        for p in active_pallets
    ]

    recent_movements = PalletMovement.objects.select_related(
        "actor", "location"
    ).order_by("-occurred_at")[:20]

    movement_list = [
        {
            "id": m.id,
            "action": m.action,
            "pallet_number": m.pallet_number_snapshot,
            "item_name": m.item_name_snapshot,
            "quantity": m.quantity_snapshot,
            "location_code": m.location.code,
            "actor": m.actor.username,
            "occurred_at": m.occurred_at.isoformat(),
        }
        for m in recent_movements
    ]

    return Response(
        {
            "occupied_count": occupied,
            "free_count": free,
            "total_capacity": 24,
            "history_7_days": history,
            "active_pallets": active_list,
            "recent_movements": movement_list,
        },
        status=status.HTTP_200_OK,
    )

