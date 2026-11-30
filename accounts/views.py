from django.contrib.auth import authenticate, get_user_model
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken

from .serializers import LoginSerializer, RegisterSerializer, UserSerializer

User = get_user_model()


@api_view(["POST"])
@permission_classes([AllowAny])
def login_view(request):
    serializer = LoginSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    username = serializer.validated_data["username"].strip().lower()
    password = serializer.validated_data["password"]
    existing = User.objects.filter(username=username).first()
    if existing and not existing.is_active and existing.check_password(password):
        return Response(
            {
                "error": {
                    "code": "ACCOUNT_PENDING_APPROVAL",
                    "message": "Your account is pending administrator approval. An Admin must activate it in /users before you can sign in.",
                }
            },
            status=status.HTTP_403_FORBIDDEN,
        )
    user = authenticate(
        request,
        username=username,
        password=password,
    )
    if user is None or not user.is_active:
        return Response(
            {"error": {"code": "INVALID_CREDENTIALS", "message": "Invalid username or password."}},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    refresh = RefreshToken.for_user(user)
    return Response(
        {
            "access": str(refresh.access_token),
            "refresh": str(refresh),
            "user": UserSerializer(user).data,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def register_view(request):
    serializer = RegisterSerializer(data=request.data)
    serializer.is_valid(raise_exception=True)
    user = User(
        username=serializer.validated_data["username"],
        email=serializer.validated_data.get("email", ""),
        role="AUDITOR",
        is_active=False,
    )
    user.set_password(serializer.validated_data["password"])
    user.save()
    return Response(
        {
            "id": user.id,
            "username": user.username,
            "role": user.role,
            "is_active": user.is_active,
            "status": "PENDING_APPROVAL",
            "created_at": user.created_at.isoformat(),
            "message": "Account created in inactive state awaiting administrator activation and role assignment.",
            "user": UserSerializer(user).data,
        },
        status=status.HTTP_201_CREATED,
    )


@api_view(["POST"])
@permission_classes([AllowAny])
def refresh_view(request):
    refresh_token = request.data.get("refresh")
    if not refresh_token:
        return Response(
            {"error": {"code": "VALIDATION_ERROR", "message": "Refresh token is required."}},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        refresh = RefreshToken(refresh_token)
        user_id = refresh.get("user_id")
        user = User.objects.filter(pk=user_id, is_active=True).first()
        if not user:
            return Response(
                {"error": {"code": "INVALID_TOKEN", "message": "User account is inactive or does not exist."}},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return Response({"access": str(refresh.access_token)}, status=status.HTTP_200_OK)
    except Exception:
        return Response(
            {"error": {"code": "INVALID_TOKEN", "message": "Invalid or expired refresh token."}},
            status=status.HTTP_401_UNAUTHORIZED,
        )


@api_view(["POST"])
@permission_classes([AllowAny])
def logout_view(request):
    return Response({"detail": "Logged out."}, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me_view(request):
    return Response(UserSerializer(request.user).data, status=status.HTTP_200_OK)
