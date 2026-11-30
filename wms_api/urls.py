from django.http import JsonResponse
from django.urls import path, include
from services.health import health_check


def api_root(request):
    return JsonResponse({
        "service": "ApexGrid WMS API",
        "status": "ok",
        "health": "/health/",
        "api_prefix": "/api/v1/",
    })


from warehouse.views import pallet_detail

urlpatterns = [
    path("", api_root, name="api-root"),
    path("health/", health_check, name="health-check"),
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/warehouse/", include("warehouse.urls")),
    path("api/v1/pallets/<str:pallet_number>/", pallet_detail, name="pallet-detail"),
    path("api/v1/shuttle/", include("warehouse.shuttle_urls")),
    path("api/v1/auditor/", include("dashboard.urls")),
    path("api/v1/admin/", include("accounts.admin_urls")),
]

