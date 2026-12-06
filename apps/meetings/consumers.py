import json
from channels.generic.websocket import AsyncWebsocketConsumer


class MeetingSignalingConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.meeting_id = self.scope['url_route']['kwargs']['meeting_id']
        self.room_group_name = f'meeting_{self.meeting_id}'
        user = self.scope.get('user')
        if not user or not user.is_authenticated:
            await self.close()
            return

        self.user_id = str(user.id)
        self.user_name = user.get_full_name() or user.email

        await self.channel_layer.group_add(self.room_group_name, self.channel_name)
        await self.accept()

        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'signal_message',
                'payload': {
                    'type': 'user-joined',
                    'sender_id': self.user_id,
                    'sender_name': self.user_name,
                },
                'sender_channel': self.channel_name,
            },
        )

    async def disconnect(self, close_code):
        if hasattr(self, 'room_group_name'):
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    'type': 'signal_message',
                    'payload': {
                        'type': 'user-left',
                        'sender_id': getattr(self, 'user_id', ''),
                    },
                    'sender_channel': self.channel_name,
                },
            )
            await self.channel_layer.group_discard(self.room_group_name, self.channel_name)

    async def receive(self, text_data):
        data = json.loads(text_data)
        data['sender_id'] = self.user_id
        data['sender_name'] = self.user_name
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'signal_message',
                'payload': data,
                'sender_channel': self.channel_name,
            },
        )

    async def signal_message(self, event):
        if event.get('sender_channel') == self.channel_name:
            return
        payload = event['payload']
        target_id = payload.get('target_id')
        if target_id and str(target_id) != self.user_id:
            return
        await self.send(text_data=json.dumps(payload))
