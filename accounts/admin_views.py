from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from .permissions import IsAdminRole
from .serializers import (
    UserSerializer,
    UserCreateSerializer,
    UserUpdateSerializer,
    PasswordResetSerializer,
)

User = get_user_model()


@api_view(["GET", "POST"])
@permission_classes([IsAdminRole])
def user_list_create(request):
    if request.method == "GET":
        users = User.objects.all().order_by("id")
        return Response(UserSerializer(users, many=True).data, status=status.HTTP_200_OK)

    serializer = UserCreateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    user = User(
        username=serializer.validated_data["username"],
        role=serializer.validated_data["role"],
    )
    user.set_password(serializer.validated_data["password"])
    user.save()
    return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)


@api_view(["PATCH", "DELETE"])
@permission_classes([IsAdminRole])
def user_detail(request, pk):
    try:
        target = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response(
            {"error": {"code": "NOT_FOUND", "message": "User not found."}},
            status=status.HTTP_404_NOT_FOUND,
        )

    if request.method == "DELETE":
        if target.pk == request.user.pk:
            return Response(
                {"error": {"code": "SELF_LOCKOUT_FORBIDDEN", "message": "Cannot delete your own account."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from warehouse.models import Pallet, PalletMovement

        has_refs = (
            Pallet.objects.filter(loaded_by=target).exists()
            or Pallet.objects.filter(unloaded_by=target).exists()
            or PalletMovement.objects.filter(actor=target).exists()
        )
        if has_refs:
            target.is_active = False
            target.set_unusable_password()
            target.save()
        else:
            target.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    serializer = UserUpdateSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    new_role = serializer.validated_data.get("role")
    new_active = serializer.validated_data.get("is_active")

    if target.pk == request.user.pk:
        if new_active is False:
            return Response(
                {"error": {"code": "SELF_LOCKOUT_FORBIDDEN", "message": "Cannot deactivate your own account."}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if new_role and new_role != "ADMIN":
            admin_count = User.objects.filter(role="ADMIN", is_active=True).count()
            if admin_count <= 1:
                return Response(
                    {"error": {"code": "SELF_LOCKOUT_FORBIDDEN", "message": "Cannot demote the last active admin."}},
                    status=status.HTTP_400_BAD_REQUEST,
                )

    if new_role is not None:
        if target.role == "ADMIN" and new_role != "ADMIN":
            admin_count = User.objects.filter(role="ADMIN", is_active=True).count()
            if admin_count <= 1:
                return Response(
                    {"error": {"code": "SELF_LOCKOUT_FORBIDDEN", "message": "Cannot demote the last active admin."}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        target.role = new_role

    if new_active is not None:
        if target.role == "ADMIN" and not new_active:
            admin_count = User.objects.filter(role="ADMIN", is_active=True).exclude(pk=target.pk).count()
            if admin_count < 1:
                return Response(
                    {"error": {"code": "SELF_LOCKOUT_FORBIDDEN", "message": "Cannot deactivate the last active admin."}},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        target.is_active = new_active

    target.save()
    return Response(UserSerializer(target).data, status=status.HTTP_200_OK)


@api_view(["POST"])
@permission_classes([IsAdminRole])
def user_reset_password(request, pk):
    try:
        target = User.objects.get(pk=pk)
    except User.DoesNotExist:
        return Response(
            {"error": {"code": "NOT_FOUND", "message": "User not found."}},
            status=status.HTTP_404_NOT_FOUND,
        )
    serializer = PasswordResetSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    target.set_password(serializer.validated_data["password"])
    target.save()
    return Response({"detail": "Password updated."}, status=status.HTTP_200_OK)

