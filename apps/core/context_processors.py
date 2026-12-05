"""
TaskWave - Global Context Processors
Provides user data, notification count, unread message count, and system settings to all templates.
"""
from apps.audit.models import SystemSettings
from apps.notifications.models import Notification
from apps.messaging.models import Conversation
from apps.files.models import ProjectFile
from django.db.models import Q


def global_context(request):
    context = {
        'system_settings': SystemSettings.get_settings() if hasattr(SystemSettings, 'get_settings') else None,
        'unread_notifications_count': 0,
        'unread_messages_count': 0,
        'pending_file_reviews_count': 0,
    }
    
    if request.user.is_authenticated:
        user = request.user
        context['is_admin'] = user.is_admin_user
        context['is_pm'] = user.is_project_manager
        context['is_team_lead'] = user.is_team_lead
        context['is_employee'] = user.is_employee
        context['is_manager_or_above'] = user.is_manager_or_above
        context['is_lead_or_above'] = user.is_lead_or_above
        context['is_student'] = user.is_student
        context['is_faculty'] = user.designation in ('teacher', 'professor', 'assistant_professor')

        try:
            context['unread_notifications_count'] = Notification.objects.filter(
                recipient=request.user, is_read=False
            ).count()
        except Exception:
            context['unread_notifications_count'] = 0

        try:
            context['unread_messages_count'] = Conversation.objects.filter(
                members=request.user
            ).filter(
                messages__messagestatus__user=request.user,
                messages__messagestatus__is_read=False
            ).distinct().count()
        except Exception:
            context['unread_messages_count'] = 0

        try:
            if user.is_lead_or_above:
                pending_qs = ProjectFile.objects.filter(
                    is_deleted=False,
                    submission_status='submitted_for_review',
                )
                if not user.is_admin_user:
                    pending_qs = pending_qs.filter(
                        Q(assigned_reviewer=user) |
                        Q(project__manager=user) |
                        Q(project__created_by=user)
                    ).distinct()
                context['pending_file_reviews_count'] = pending_qs.count()
        except Exception:
            context['pending_file_reviews_count'] = 0
    else:
        context['is_admin'] = False
        context['is_pm'] = False
        context['is_team_lead'] = False
        context['is_employee'] = False
        context['is_manager_or_above'] = False
        context['is_lead_or_above'] = False
        context['is_student'] = False
        context['is_faculty'] = False
        context['pending_file_reviews_count'] = 0

    return context

