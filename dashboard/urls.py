from django.urls import path
from . import views

urlpatterns = [
    path("dashboard/", views.auditor_dashboard, name="auditor-dashboard"),
]

