from django.urls import path
from . import shuttle_views

urlpatterns = [
    path("", shuttle_views.shuttle_status, name="shuttle-status"),
]

