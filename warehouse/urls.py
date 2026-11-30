from django.urls import path
from . import views

urlpatterns = [
    path("state/", views.warehouse_state, name="warehouse-state"),
    path("load/", views.warehouse_load, name="warehouse-load"),
    path("unload/", views.warehouse_unload, name="warehouse-unload"),
    path("movements/", views.warehouse_movements, name="warehouse-movements"),
]

