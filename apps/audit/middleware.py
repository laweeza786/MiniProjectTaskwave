"""
TaskWave - Audit Log Middleware
Logs user actions and provides helper utilities for request-scoped auditing.
"""
from apps.audit.models import ActivityLog


class AuditLogMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Extract IP address
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            request.client_ip = x_forwarded_for.split(',')[0].strip()
        else:
            request.client_ip = request.META.get('REMOTE_ADDR')

        request.user_agent_str = request.META.get('HTTP_USER_AGENT', '')[:500]

        response = self.get_response(request)
        return response


def log_activity(user, action, module, object_type='', object_id=None, object_repr='', details='', request=None, status='success'):
    """
    Utility function to log an activity in the database.
    """
    ip_address = None
    user_agent = ''
    if request:
        ip_address = getattr(request, 'client_ip', None) or request.META.get('REMOTE_ADDR')
        user_agent = getattr(request, 'user_agent_str', '') or request.META.get('HTTP_USER_AGENT', '')[:500]

    try:
        log_entry = ActivityLog.objects.create(
            user=user if user and user.is_authenticated else None,
            action=action,
            module=module,
            object_type=object_type,
            object_id=object_id,
            object_repr=str(object_repr)[:500],
            details=details,
            ip_address=ip_address,
            user_agent=user_agent,
            status=status
        )
        # Notify active Administrators about key workspace & account activities
        tracked_modules = {'Tasks', 'Projects', 'Files', 'Meetings', 'Overtime', 'Authentication', 'User Management'}
        if module in tracked_modules:
            from django.db.models import Q
            from apps.users.models import User
            from apps.notifications.models import Notification
            actor = user if user and getattr(user, 'is_authenticated', False) else None
            actor_name = (actor.get_full_name() or actor.email) if actor else 'System'
            admins = User.objects.filter(
                Q(is_superuser=True) | Q(role__name='Administrator'),
                is_active=True,
            ).distinct()
            if actor:
                admins = admins.exclude(id=actor.id)

            url_map = {
                'Tasks': f'/tasks/{object_id}/' if object_id and object_type == 'Task' else '/tasks/',
                'Projects': f'/projects/{object_id}/' if object_id and object_type == 'Project' else '/projects/',
                'Files': '/files/',
                'Meetings': '/meetings/',
                'Overtime': '/overtime/',
                'User Management': '/members/',
                'Authentication': '/audit/logs/',
            }
            admin_notifs = [
                Notification(
                    recipient=adm,
                    actor=actor,
                    notification_type='system',
                    title=f'{module}: {actor_name} {action}',
                    message=f'{object_repr or module}' + (f' — {details}' if details else ''),
                    url=url_map.get(module, '/admin-dashboard/'),
                    related_object_type=object_type,
                    related_object_id=object_id,
                )
                for adm in admins
            ]
            if admin_notifs:
                Notification.objects.bulk_create(admin_notifs)
        return log_entry
    except Exception as e:
        # Don't let audit log failure break the request
        return None
