from django.utils import timezone
from django.db.models import Q
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import IsTechnicianOrAdmin
from services.warehouse_ops import load_pallet, unload_pallet, get_warehouse_snapshot
from .models import Pallet, PalletMovement


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def warehouse_state(request):
    snapshot = get_warehouse_snapshot()
    return Response(snapshot, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([IsTechnicianOrAdmin])
def warehouse_load(request):
    from .serializers import LoadPalletSerializer

    serializer = LoadPalletSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    idempotency_key = request.headers.get("X-Idempotency-Key") or request.data.get("idempotency_key")
    result = load_pallet(
        actor=request.user,
        pallet_number=serializer.validated_data["pallet_number"],
        barcode=serializer.validated_data["barcode"],
        item_name=serializer.validated_data["item_name"],
        quantity=serializer.validated_data["quantity"],
        destination_code=serializer.validated_data["destination_location"],
        idempotency_key=idempotency_key or None,
    )
    if "error" in result:
        return Response(result, status=result.pop("_status", status.HTTP_400_BAD_REQUEST))
    return Response(result, status=status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([IsTechnicianOrAdmin])
def warehouse_unload(request):
    from .serializers import UnloadPalletSerializer

    serializer = UnloadPalletSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    result = unload_pallet(
        actor=request.user,
        location_code=serializer.validated_data["location_code"],
    )
    if "error" in result:
        return Response(result, status=result.pop("_status", status.HTTP_400_BAD_REQUEST))
    return Response(result, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def warehouse_movements(request):
    qs = PalletMovement.objects.select_related("actor", "location").order_by("-occurred_at")

    action = request.query_params.get("action", "").strip().upper()
    if action in ("LOAD", "UNLOAD"):
        qs = qs.filter(action=action)

    location = request.query_params.get("location", "").strip().upper()
    if location:
        qs = qs.filter(location__code=location)

    q = request.query_params.get("q", "").strip()
    if q:
        qs = qs.filter(
            Q(pallet_number_snapshot__icontains=q)
            | Q(item_name_snapshot__icontains=q)
            | Q(actor__username__icontains=q)
        )

    try:
        page = max(1, int(request.query_params.get("page", 1)))
    except ValueError:
        page = 1
    try:
        page_size = min(100, max(1, int(request.query_params.get("page_size", 25))))
    except ValueError:
        page_size = 25

    total = qs.count()
    offset = (page - 1) * page_size
    items = qs[offset : offset + page_size]

    results = [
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
        for m in items
    ]

    return Response(
        {
            "count": total,
            "page": page,
            "page_size": page_size,
            "results": results,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def pallet_detail(request, pallet_number):
    normalized = pallet_number.strip().upper()
    pallet = (
        Pallet.objects.select_related("location", "loaded_by", "unloaded_by")
        .filter(pallet_number__iexact=normalized)
        .order_by("-loaded_at")
        .first()
    )
    if not pallet:
        return Response(
            {"error": {"code": "NOT_FOUND", "message": f"Pallet '{normalized}' not found."}},
            status=status.HTTP_404_NOT_FOUND,
        )

    end_time = pallet.unloaded_at or timezone.now()
    dwell_seconds = max(0, int((end_time - pallet.loaded_at).total_seconds()))

    movements = (
        PalletMovement.objects.filter(pallet=pallet)
        .select_related("location", "actor")
        .order_by("occurred_at")
    )

    return Response(
        {
            "id": pallet.id,
            "pallet_number": pallet.pallet_number,
            "barcode": pallet.barcode,
            "item_name": pallet.item_name,
            "quantity": pallet.quantity,
            "status": pallet.status,
            "location_code": pallet.location.code if pallet.location else None,
            "loaded_at": pallet.loaded_at.isoformat(),
            "loaded_by": pallet.loaded_by.username,
            "unloaded_at": pallet.unloaded_at.isoformat() if pallet.unloaded_at else None,
            "unloaded_by": pallet.unloaded_by.username if pallet.unloaded_by else None,
            "dwell_seconds": dwell_seconds,
            "movements": [
                {
                    "id": m.id,
                    "action": m.action,
                    "location_code": m.location.code,
                    "actor": m.actor.username,
                    "quantity_snapshot": m.quantity_snapshot,
                    "occurred_at": m.occurred_at.isoformat(),
                }
                for m in movements
            ],
        },
        status=status.HTTP_200_OK,
    )
