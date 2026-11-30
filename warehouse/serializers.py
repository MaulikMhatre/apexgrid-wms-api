from rest_framework import serializers
from .models import Location, Pallet, Shuttle


class PalletSummarySerializer(serializers.ModelSerializer):
    loaded_by = serializers.CharField(source="loaded_by.username", read_only=True)

    class Meta:
        model = Pallet
        fields = ["id", "pallet_number", "barcode", "item_name", "quantity", "loaded_at", "loaded_by"]


class LocationSerializer(serializers.ModelSerializer):
    state = serializers.SerializerMethodField()
    pallet = serializers.SerializerMethodField()

    class Meta:
        model = Location
        fields = ["code", "row", "col", "is_transfer_point", "state", "version", "pallet"]

    def get_state(self, obj):
        if obj.is_transfer_point:
            return "TRANSFER"
        active = getattr(obj, "_active_pallet", None)
        if active is None:
            active_pallets = obj.pallets.filter(status="STORED")
            active = active_pallets.first()
        return "OCCUPIED" if active else "FREE"

    def get_pallet(self, obj):
        active = getattr(obj, "_active_pallet", None)
        if active is None:
            active_pallets = obj.pallets.filter(status="STORED").select_related("loaded_by")
            active = active_pallets.first()
        if active:
            return PalletSummarySerializer(active).data
        return None


class ShuttleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Shuttle
        fields = ["identifier", "status", "battery_pct", "last_location_code", "updated_at"]


class LoadPalletSerializer(serializers.Serializer):
    pallet_number = serializers.CharField(max_length=64)
    barcode = serializers.CharField(max_length=128)
    item_name = serializers.CharField(max_length=120)
    quantity = serializers.IntegerField(min_value=1)
    destination_location = serializers.CharField(max_length=4)

    def validate_pallet_number(self, value):
        return value.strip().upper()

    def validate_barcode(self, value):
        return value.strip()

    def validate_item_name(self, value):
        v = value.strip()
        if not v:
            raise serializers.ValidationError("Item name must not be empty.")
        return v

    def validate_destination_location(self, value):
        return value.strip().upper()


class UnloadPalletSerializer(serializers.Serializer):
    location_code = serializers.CharField(max_length=4)

    def validate_location_code(self, value):
        return value.strip().upper()

