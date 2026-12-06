from django.urls import path
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.utils import timezone
import json
import os
import re
import urllib.request

from apps.tasks.models import Task, Subtask, TaskStatusHistory
from apps.projects.models import Project
from apps.notifications.models import Notification


def _notify_api_task_participants(task, actor, notification_type, title, message):
    recipients = {}
    for u in task.assignees.all():
        recipients[u.id] = u
    if task.created_by_id and task.created_by:
        recipients[task.created_by_id] = task.created_by
    if task.project_id and task.project and task.project.manager_id and task.project.manager:
        recipients[task.project.manager_id] = task.project.manager

    notifs = [
        Notification(
            recipient=u,
            actor=actor,
            notification_type=notification_type,
            title=title,
            message=message,
            url=f'/tasks/{task.pk}/',
            related_object_type='Task',
            related_object_id=task.pk,
        )
        for uid, u in recipients.items()
        if not actor or uid != actor.id
    ]
    if notifs:
        Notification.objects.bulk_create(notifs)


@login_required
@csrf_exempt
def update_task_status_api(request, task_id):
    if request.method == 'POST':
        try:
            data = json.loads(request.body)
            new_status = data.get('status')
            if new_status not in dict(Task.STATUS_CHOICES):
                return JsonResponse({'error': 'Invalid status'}, status=400)
            task = Task.objects.select_related('created_by', 'project__manager').prefetch_related('assignees').get(id=task_id)

            if request.user in task.assignees.all() or request.user == task.created_by or request.user.is_lead_or_above:
                old_status = task.status
                task.status = new_status
                if new_status == 'completed':
                    task.progress = 100
                    task.completed_at = timezone.now()
                task.save()
                if old_status != new_status:
                    TaskStatusHistory.objects.create(
                        task=task,
                        from_status=old_status,
                        to_status=new_status,
                        changed_by=request.user,
                        reason='Status updated via Kanban board',
                    )
                    _notify_api_task_participants(
                        task,
                        request.user,
                        'task_completed' if new_status == 'completed' else 'task_updated',
                        f'Task Status Updated: {task.title}',
                        f'{request.user.get_full_name() or request.user.email} moved "{task.title}" to {task.get_status_display()}.',
                    )
                return JsonResponse({'success': True, 'task_id': task.id, 'status': task.status, 'progress': task.progress})
            return JsonResponse({'error': 'Unauthorized'}, status=403)
        except Exception as e:
            return JsonResponse({'error': str(e)}, status=400)
    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
@csrf_exempt
def toggle_subtask_api(request, subtask_id):
    if request.method == 'POST':
        try:
            subtask = Subtask.objects.select_related('task__created_by', 'task__project__manager').get(id=subtask_id)
            task = subtask.task
            if request.user.is_student and request.user not in task.assignees.all():
                return JsonResponse({'error': 'Unauthorized'}, status=403)
            subtask.is_completed = not subtask.is_completed
            subtask.completed_at = timezone.now() if subtask.is_completed else None
            subtask.save()

            old_status = task.status
            new_pct = task.get_subtask_progress()
            if task.status != 'completed':
                task.progress = new_pct
                if new_pct > 0 and task.status == 'assigned':
                    task.status = 'in_progress'
                task.save(update_fields=['progress', 'status', 'updated_at'])
                if old_status != task.status:
                    TaskStatusHistory.objects.create(
                        task=task,
                        from_status=old_status,
                        to_status=task.status,
                        changed_by=request.user,
                        reason=f'Subtask "{subtask.title}" toggled ({new_pct}%)',
                    )
                if new_pct == 100 or old_status != task.status:
                    _notify_api_task_participants(
                        task,
                        request.user,
                        'task_updated',
                        f'Task Progress Updated: {task.title}',
                        f'{request.user.get_full_name() or request.user.email} updated "{task.title}" to {new_pct}%.',
                    )
            return JsonResponse({'success': True, 'is_completed': subtask.is_completed, 'progress': task.progress, 'status': task.status})
        except Exception as e:
            return JsonResponse({'error': str(e)}, status=400)
    return JsonResponse({'error': 'Method not allowed'}, status=405)


@login_required
def mark_notification_read_api(request, notification_id):
    try:
        notif = Notification.objects.get(id=notification_id, recipient=request.user)
        notif.mark_read()
        return JsonResponse({'success': True})
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=400)


def _keyword_expand(title, keywords, mode='task', project_name=''):
    """Deterministic keyword-aware academic description & summary builder."""
    raw = (keywords or '').strip()
    clean_title = (title or '').strip() or ('Project Deliverable' if mode == 'project' else 'Assigned Task')
    tokens = [w.strip('.,;:!?()[]').lower() for w in re.split(r'[\s,/]+', raw) if len(w.strip('.,;:!?()[]')) >= 3]
    stop = {'the', 'and', 'for', 'with', 'that', 'this', 'from', 'into', 'your', 'will', 'need', 'make', 'create', 'task', 'project', 'students', 'faculty', 'using'}
    key_terms = []
    for t in tokens:
        if t not in stop and t not in key_terms:
            key_terms.append(t)
    key_terms = key_terms[:8]

    domain_deliverables = []
    lower_all = f'{clean_title} {raw}'.lower()
    if any(k in lower_all for k in ('api', 'backend', 'django', 'server', 'endpoint', 'auth')):
        domain_deliverables.append('Implement clean, well-documented backend endpoints with validation and error handling.')
    if any(k in lower_all for k in ('ui', 'ux', 'frontend', 'page', 'html', 'css', 'design', 'dashboard', 'figma')):
        domain_deliverables.append('Build a responsive, accessible user interface with clear navigation and visual hierarchy.')
    if any(k in lower_all for k in ('db', 'database', 'sql', 'schema', 'model', 'migration')):
        domain_deliverables.append('Design normalized database models/schema and verify migrations and data integrity.')
    if any(k in lower_all for k in ('test', 'qa', 'debug', 'bug', 'verify')):
        domain_deliverables.append('Write and run verification tests covering primary workflows and edge cases.')
    if any(k in lower_all for k in ('report', 'doc', 'pdf', 'ppt', 'slides', 'presentation', 'research', 'paper', 'survey')):
        domain_deliverables.append('Prepare structured documentation/report (or slides) summarizing methodology, findings, and references.')
    if any(k in lower_all for k in ('ml', 'ai', 'model', 'dataset', 'train', 'analysis', 'analytics', 'chart')):
        domain_deliverables.append('Preprocess dataset, evaluate model/analytics metrics, and present clear visualizations.')
    if not domain_deliverables:
        focus_str = ', '.join(key_terms[:4]) if key_terms else clean_title
        domain_deliverables = [
            f'Plan and execute the core implementation covering: {focus_str}.',
            'Document the approach, intermediate milestones, and verification results.',
            'Upload the completed deliverable for faculty review before the deadline.',
        ]

    scope_label = 'Project' if mode == 'project' else 'Task'
    proj_ctx = f' under project "{project_name}"' if project_name else ''
    kw_line = f'Key Focus Keywords: {", ".join(key_terms)}.\n' if key_terms else ''
    deliverables_text = '\n'.join(f'- {d}' for d in domain_deliverables)

    expanded = (
        f'{scope_label} Objective ({clean_title}{proj_ctx}):\n'
        f'{raw or clean_title}\n\n'
        f'{kw_line}'
        f'Key Deliverables & Action Steps:\n'
        f'{deliverables_text}\n\n'
        f'Submission & Review Guidelines:\n'
        f'- Keep progress updated regularly so faculty and team members stay aligned.\n'
        f'- Attach final files/PDFs or submit work directly through TaskWave for review.'
    )

    summary_focus = ', '.join(key_terms[:5]) if key_terms else (raw[:100] or clean_title)
    overall_summary = (
        f'{scope_label} Summary — "{clean_title}"{proj_ctx}: Focuses on {summary_focus}. '
        f'Expected outcome: {domain_deliverables[0]}'
    )
    return expanded, overall_summary


@login_required
def ai_expand_description_api(request):
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body or '{}')
    except Exception:
        data = {}

    title = (data.get('title') or '').strip()
    keywords = (data.get('keywords') or '').strip()
    mode = (data.get('mode') or 'task').strip().lower()
    project_id = data.get('project_id')
    project_name = ''
    if project_id and str(project_id).isdigit():
        proj = Project.objects.filter(id=int(project_id)).first()
        if proj:
            project_name = proj.name

    if not title and not keywords:
        return JsonResponse({'error': 'Please enter a title or keywords first.'}, status=400)

    expanded = ''
    summary = ''
    gemini_key = os.environ.get('GEMINI_API_KEY', '').strip()
    if gemini_key:
        try:
            prompt = (
                f'You are an academic assistant for faculty creating a {mode} titled "{title}"'
                f'{" in project " + project_name if project_name else ""}. '
                f'Faculty keywords/notes: "{keywords}". '
                f'Return valid JSON with two keys: "expanded_description" (concise structured objective, deliverables, and guidelines) '
                f'and "overall_summary" (1-2 clear sentences summarizing what must be delivered).'
            )
            req = urllib.request.Request(
                f'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={gemini_key}',
                data=json.dumps({
                    'contents': [{'parts': [{'text': prompt}]}],
                    'generationConfig': {'responseMimeType': 'application/json'},
                }).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                method='POST',
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                body = json.loads(resp.read().decode('utf-8'))
                raw_txt = body['candidates'][0]['content']['parts'][0]['text']
                parsed = json.loads(raw_txt)
                expanded = (parsed.get('expanded_description') or '').strip()
                summary = (parsed.get('overall_summary') or '').strip()
        except Exception:
            expanded = ''
            summary = ''

    if not expanded or not summary:
        expanded, summary = _keyword_expand(title, keywords, mode=mode, project_name=project_name)

    return JsonResponse({
        'success': True,
        'expanded_description': expanded,
        'overall_summary': summary,
    })


urlpatterns = [
    path('tasks/<int:task_id>/update-status/', update_task_status_api, name='api_update_task_status'),
    path('subtasks/<int:subtask_id>/toggle/', toggle_subtask_api, name='api_toggle_subtask'),
    path('notifications/<int:notification_id>/read/', mark_notification_read_api, name='api_mark_notification_read'),
    path('ai/expand-description/', ai_expand_description_api, name='api_ai_expand_description'),
]
