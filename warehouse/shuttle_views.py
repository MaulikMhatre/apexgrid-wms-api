from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import Shuttle
from .serializers import ShuttleSerializer


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def shuttle_status(request):
    shuttle = Shuttle.objects.first()
    if not shuttle:
        return Response(
            {"error": {"code": "NOT_FOUND", "message": "No shuttle found."}},
            status=status.HTTP_404_NOT_FOUND,
        )
    return Response(ShuttleSerializer(shuttle).data, status=status.HTTP_200_OK)

