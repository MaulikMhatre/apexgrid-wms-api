import json
from channels.generic.websocket import AsyncWebsocketConsumer


class WarehouseConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.group_name = "warehouse_updates"
        user = self.scope.get("user")
        if user is None or not getattr(user, "is_authenticated", False):
            await self.close(code=4401)
            return
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def warehouse_updated(self, event):
        await self.send(text_data=json.dumps(event))

