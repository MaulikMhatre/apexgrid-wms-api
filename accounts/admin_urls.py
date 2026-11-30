from django.urls import path
from . import admin_views

urlpatterns = [
    path("users/", admin_views.user_list_create, name="admin-user-list-create"),
    path("users/<int:pk>/", admin_views.user_detail, name="admin-user-detail"),
    path("users/<int:pk>/reset-password/", admin_views.user_reset_password, name="admin-user-reset-password"),
]

