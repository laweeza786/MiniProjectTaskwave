"""
TaskWave ASGI - WebSocket + HTTP
"""
import os
from django.core.asgi import get_asgi_application
from channels.routing import ProtocolTypeRouter, URLRouter
from channels.auth import AuthMiddlewareStack
from channels.security.websocket import AllowedHostsOriginValidator

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

django_asgi_app = get_asgi_application()

try:
    from apps.messaging.routing import websocket_urlpatterns as chat_ws
except ImportError:
    chat_ws = []

try:
    from apps.notifications.routing import websocket_urlpatterns as notif_ws
except ImportError:
    notif_ws = []

try:
    from apps.meetings.routing import websocket_urlpatterns as meeting_ws
except ImportError:
    meeting_ws = []

websocket_urlpatterns = chat_ws + notif_ws + meeting_ws

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': AllowedHostsOriginValidator(
        AuthMiddlewareStack(
            URLRouter(websocket_urlpatterns)
        )
    ),
})
