from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q
from django.utils import timezone
from django.http import JsonResponse

from datetime import timedelta
from decimal import Decimal, InvalidOperation
from apps.tasks.models import (
    Task, TaskAssignee, Subtask, TaskComment, TaskAttachment,
    TaskSubmission, TaskSubmissionFile, TaskReview, TaskStatusHistory, TaskCategory
)
from apps.tasks.forms import TaskForm, SubtaskForm, TaskCommentForm, TaskSubmissionForm, TaskReviewForm
from apps.projects.models import Project
from apps.departments.models import Department
from apps.users.models import User
from apps.files.models import ProjectFile
from apps.notifications.models import Notification
from apps.audit.models import ActivityLog
from apps.audit.middleware import log_activity


def _notify_task_participants(task, actor, notification_type, title, message, exclude_ids=None):
    """Notify all assignees, creator, and project manager (excluding actor & exclude_ids) via bulk_create."""
    recipients = {}
    for u in task.assignees.all():
        recipients[u.id] = u
    if task.created_by_id and task.created_by:
        recipients[task.created_by_id] = task.created_by
    if task.project_id and task.project and task.project.manager_id and task.project.manager:
        recipients[task.project.manager_id] = task.project.manager

    skip = set(exclude_ids or [])
    if actor:
        skip.add(actor.id)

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
        if uid not in skip
    ]
    if notifs:
        Notification.objects.bulk_create(notifs)


@login_required
def task_list_view(request):
    user = request.user
    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    project_filter = request.GET.get('project', '').strip()
    assignee_filter = request.GET.get('assignee', '').strip()
    my_tasks = request.GET.get('my_tasks', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    base_tasks = Task.objects.select_related('project', 'department', 'category', 'created_by').prefetch_related('assignees').all()
    if user.is_student:
        base_tasks = base_tasks.filter(assignees=user).distinct()

    # Dynamic KPI counts
    total_tasks = base_tasks.count()
    my_tasks_count = base_tasks.filter(assignees=user).distinct().count()
    in_progress_count = base_tasks.filter(status='in_progress').count()
    completed_count = base_tasks.filter(status='completed').count()
    overdue_count = base_tasks.filter(
        Q(status='overdue') | Q(due_date__lt=timezone.now().date(), status__in=['assigned', 'in_progress', 'under_review'])
    ).count()

    tasks_qs = base_tasks

    # Filter by user if requested
    if my_tasks in ['true', '1', True]:
        tasks_qs = tasks_qs.filter(assignees=user).distinct()

    if query:
        tasks_qs = tasks_qs.filter(
            Q(title__icontains=query) | Q(description__icontains=query) | Q(task_number__icontains=query) | Q(project__name__icontains=query)
        )

    if status_filter:
        s_norm = status_filter.lower().replace('-', '_').replace(' ', '_').strip()
        if s_norm == 'in_progress':
            tasks_qs = tasks_qs.filter(status='in_progress')
        elif s_norm in ['completed', 'overdue', 'under_review', 'assigned', 'draft', 'cancelled']:
            tasks_qs = tasks_qs.filter(status=s_norm)
        else:
            tasks_qs = tasks_qs.filter(status__icontains=status_filter)

    if priority_filter:
        tasks_qs = tasks_qs.filter(priority=priority_filter.lower())

    if project_filter:
        if project_filter.isdigit():
            tasks_qs = tasks_qs.filter(project_id=int(project_filter))
        else:
            tasks_qs = tasks_qs.filter(project__name__icontains=project_filter)

    if assignee_filter:
        if assignee_filter.isdigit():
            tasks_qs = tasks_qs.filter(assignees__id=int(assignee_filter))
        else:
            tasks_qs = tasks_qs.filter(Q(assignees__first_name__icontains=assignee_filter) | Q(assignees__last_name__icontains=assignee_filter))

    if start_date:
        tasks_qs = tasks_qs.filter(due_date__gte=start_date)

    if end_date:
        tasks_qs = tasks_qs.filter(due_date__lte=end_date)

    tasks_qs = tasks_qs.order_by('-created_at').distinct()

    from django.core.paginator import Paginator
    try:
        per_page = int(request.GET.get('per_page', 10))
    except (ValueError, TypeError):
        per_page = 10

    paginator = Paginator(tasks_qs, per_page)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    # Format only current page tasks for template using prefetched assignees
    formatted_tasks = []
    for t in page_obj:
        assignees_list = list(t.assignees.all())
        first_assignee = assignees_list[0] if assignees_list else None
        assignee_avatar = first_assignee.profile_picture.url if first_assignee and first_assignee.profile_picture else ''
        assignee_initials = (first_assignee.first_name[:1] + first_assignee.last_name[:1]) if first_assignee and first_assignee.first_name else 'NA'
        assignee_name = first_assignee.get_full_name() or first_assignee.email if first_assignee else 'Unassigned'

        prio_display = t.get_priority_display() if hasattr(t, 'get_priority_display') else t.priority.title()
        prio_class = 'badge-high' if t.priority in ['high', 'critical'] else ('badge-medium' if t.priority == 'medium' else 'badge-low')

        status_display = t.get_status_display() if hasattr(t, 'get_status_display') else t.status.replace('_', ' ').title()
        if t.status == 'completed':
            status_class = 'badge-completed'
        elif t.status == 'in_progress':
            status_class = 'badge-in-progress'
        elif t.status == 'overdue':
            status_class = 'badge-overdue'
        elif t.status == 'under_review':
            status_class = 'badge-review'
        else:
            status_class = 'badge-assigned'

        prog = t.progress or 0
        bar_color = '#22c55e' if prog >= 75 else ('#f59e0b' if prog >= 30 else '#cbd5e1')

        if t.status == 'completed':
            icon_class = 'ri-checkbox-circle-line'
            icon_bg = '#dcfce7'
            icon_color = '#16a34a'
        elif t.status == 'in_progress':
            icon_class = 'ri-play-circle-line'
            icon_bg = '#fef3c7'
            icon_color = '#d97706'
        elif t.status == 'under_review':
            icon_class = 'ri-eye-line'
            icon_bg = '#ccfbf1'
            icon_color = '#0f766e'
        else:
            icon_class = 'ri-file-text-line'
            icon_bg = '#f0fdfa'
            icon_color = '#0d9488'

        formatted_tasks.append({
            'id': t.id,
            'task_number': t.task_number,
            'title': t.title,
            'subtitle': (t.description[:45] + '...') if t.description and len(t.description) > 45 else (t.description or 'No description'),
            'project': t.project.name if t.project else 'General',
            'project_id': t.project_id,
            'assignees': assignees_list,
            'assignee': assignee_name,
            'assignee_initials': assignee_initials,
            'assignee_avatar': assignee_avatar,
            'priority': prio_display,
            'priority_class': prio_class,
            'status': status_display,
            'status_class': status_class,
            'due_date': t.due_date.strftime('%d %b %Y') if t.due_date else 'No Due Date',
            'progress': prog,
            'bar_color': bar_color,
            'icon_class': icon_class,
            'icon_bg': icon_bg,
            'icon_color': icon_color,
        })

    page_obj.object_list = formatted_tasks

    projects = Project.objects.all().order_by('name')
    users = User.objects.filter(is_active=True).order_by('first_name')

    is_lead_or_above = user.is_lead_or_above

    context = {
        'tasks': page_obj,
        'page_obj': page_obj,
        'sample_tasks': page_obj,
        'total_tasks': total_tasks,
        'my_tasks_count': my_tasks_count,
        'in_progress_count': in_progress_count,
        'completed_count': completed_count,
        'overdue_count': overdue_count,
        'projects': projects,
        'users': users,
        'status_filter': status_filter,
        'priority_filter': priority_filter,
        'project_filter': project_filter,
        'assignee_filter': assignee_filter,
        'query': query,
        'start_date': start_date,
        'end_date': end_date,
        'my_tasks': my_tasks,
        'per_page': per_page,
        'is_lead_or_above': is_lead_or_above,
    }
    return render(request, 'tasks/task_list.html', context)


@login_required
def task_detail_view(request, pk):
    task = get_object_or_404(
        Task.objects.select_related('project', 'department', 'category', 'created_by')
        .prefetch_related('assignees', 'subtasks', 'comments__user', 'attachments', 'submissions__files'),
        pk=pk
    )
    if request.user.is_student and request.user not in task.assignees.all():
        messages.error(request, 'Students can only view and work on tasks assigned to them.')
        return redirect('tasks:task_list')
    comments = task.comments.all().order_by('created_at')
    subtasks = task.subtasks.all().order_by('order', 'created_at')
    attachments = task.attachments.all().order_by('-uploaded_at')
    task_files = ProjectFile.objects.filter(task=task, is_deleted=False).select_related('uploaded_by').order_by('-uploaded_at')
    submissions = task.submissions.all().order_by('-submitted_at')
    status_history = task.status_history.all().order_by('-changed_at')
    activities = ActivityLog.objects.filter(
        Q(object_type='Task', object_id=task.pk) | Q(object_repr__icontains=task.title)
    ).select_related('user').order_by('-timestamp')[:25]

    related_tasks = list(task.related_tasks.select_related('project').all())
    if not related_tasks and task.project:
        related_tasks = list(
            Task.objects.filter(project=task.project).exclude(pk=task.pk).select_related('project').order_by('-created_at')[:5]
        )

    subtasks_total = subtasks.count()
    subtasks_completed = subtasks.filter(is_completed=True).count()
    subtasks_overdue = subtasks.filter(is_completed=False, due_date__lt=timezone.now().date()).count()
    subtasks_pending_raw = max(0, subtasks_total - subtasks_completed - subtasks_overdue)
    if task.status == 'in_progress' and subtasks_pending_raw > 0:
        subtasks_in_progress = subtasks_pending_raw
        subtasks_pending = 0
    else:
        subtasks_in_progress = 0
        subtasks_pending = subtasks_pending_raw

    subtasks_pct = task.get_subtask_progress() if subtasks_total > 0 else task.progress
    progress_pct = 100 if task.status == 'completed' else (task.progress or subtasks_pct or 0)
    if subtasks_total > 0:
        chart_data = [subtasks_completed, subtasks_in_progress, subtasks_pending, subtasks_overdue]
    else:
        chart_data = [
            1 if task.status == 'completed' else 0,
            1 if task.status == 'in_progress' else 0,
            1 if task.status in ('assigned', 'submitted', 'under_review', 'changes_requested') else 0,
            1 if task.is_overdue() else 0,
        ]

    estimated_hrs = float(task.estimated_hours or 0)
    actual_hrs = float(task.actual_hours or 0)
    hours_pct = min(100, int((actual_hrs / estimated_hrs) * 100)) if estimated_hrs > 0 else (100 if actual_hrs > 0 else 0)
    tags_list = [t.strip() for t in task.tags.split(',') if t.strip()] if task.tags else []

    comment_form = TaskCommentForm()
    subtask_form = SubtaskForm()
    submission_form = TaskSubmissionForm()
    review_form = TaskReviewForm()

    all_users = User.objects.filter(is_active=True).exclude(id__in=[a.id for a in task.assignees.all()])
    can_manage_task = request.user.is_lead_or_above or task.created_by == request.user

    context = {
        'task': task,
        'comments': comments,
        'subtasks': subtasks,
        'attachments': attachments,
        'task_files': task_files,
        'all_files_count': attachments.count() + task_files.count(),
        'submissions': submissions,
        'status_history': status_history,
        'activities': activities,
        'related_tasks': related_tasks,
        'subtasks_total': subtasks_total,
        'subtasks_completed': subtasks_completed,
        'subtasks_in_progress': subtasks_in_progress,
        'subtasks_pending': subtasks_pending,
        'subtasks_overdue': subtasks_overdue,
        'subtasks_pct': subtasks_pct,
        'progress_pct': progress_pct,
        'chart_data': chart_data,
        'estimated_hrs': estimated_hrs,
        'actual_hrs': actual_hrs,
        'hours_pct': hours_pct,
        'tags_list': tags_list,
        'days_remaining': task.days_remaining(),
        'is_overdue': task.is_overdue(),
        'can_manage_task': can_manage_task,
        'comment_form': comment_form,
        'subtask_form': subtask_form,
        'submission_form': submission_form,
        'review_form': review_form,
        'all_users': all_users,
    }
    return render(request, 'tasks/task_detail.html', context)


@login_required
def task_create_view(request):
    if not request.user.is_lead_or_above:
        messages.error(request, 'Permission denied. Only Teachers, Professors, Team Leads, Project Managers, and Administrators can create and assign tasks.')
        return redirect('tasks:task_list')

    if request.method == 'POST':
        create_mode = request.POST.get('create_mode', 'task').strip().lower()

        if create_mode == 'project':
            from apps.projects.models import ProjectMember, ProjectMilestone
            from apps.messaging.models import Conversation, ConversationMember, Message
            from datetime import datetime
            import random

            proj_name = (request.POST.get('project_name') or request.POST.get('title') or '').strip()
            proj_desc = (request.POST.get('project_description') or request.POST.get('description') or '').strip()
            ai_summary = (request.POST.get('ai_summary') or '').strip()
            if ai_summary and ai_summary not in proj_desc:
                proj_desc = f"{proj_desc}\n\nOverall Summary:\n{ai_summary}".strip()

            if not proj_name:
                messages.error(request, 'Please provide a Project Name.')
                return redirect('tasks:task_create')

            pkey = (request.POST.get('project_key') or '').strip()
            if pkey:
                if Project.objects.filter(project_key=pkey).exists():
                    pkey = f"{pkey}-{random.randint(10, 99)}"
            else:
                slug = ''.join([w[0].upper() for w in proj_name.split()[:3]]) or 'PRJ'
                pkey = f"TW-{slug}{random.randint(10, 99)}"

            dept_id = request.POST.get('department') or ''
            dept_obj = Department.objects.filter(id=int(dept_id)).first() if str(dept_id).isdigit() else Department.objects.first()

            def _parse_d(raw_d):
                if not raw_d:
                    return None
                for fmt in ('%Y-%m-%d', '%d %b %Y', '%d/%m/%Y'):
                    try:
                        return datetime.strptime(raw_d.strip(), fmt).date()
                    except ValueError:
                        pass
                return None

            s_date = _parse_d(request.POST.get('start_date'))
            e_date = _parse_d(request.POST.get('due_date') or request.POST.get('end_date'))
            proj_priority = request.POST.get('priority') or 'medium'
            if proj_priority not in ('low', 'medium', 'high', 'critical'):
                proj_priority = 'medium'
            proj_status = request.POST.get('project_status') or 'active'
            if proj_status not in ('planning', 'active', 'on_hold', 'completed', 'archived'):
                proj_status = 'active'
            proj_category = request.POST.get('project_category') or 'other'
            proj_visibility = request.POST.get('visibility') or 'project_members'
            if proj_visibility not in ('project_members', 'department', 'organization'):
                proj_visibility = 'project_members'

            project = Project.objects.create(
                name=proj_name,
                project_key=pkey,
                description=proj_desc,
                department=dept_obj,
                manager=request.user,
                created_by=request.user,
                priority=proj_priority,
                status=proj_status,
                category=proj_category,
                visibility=proj_visibility,
                start_date=s_date,
                end_date=e_date,
            )

            member_ids = [int(uid) for uid in request.POST.getlist('assignees') if str(uid).isdigit()]
            for m_user in User.objects.filter(id__in=member_ids):
                ProjectMember.objects.get_or_create(project=project, user=m_user, defaults={'role': 'member'})
            ProjectMember.objects.get_or_create(project=project, user=request.user, defaults={'role': 'manager'})

            if request.POST.get('create_project_group') in ('1', 'true', 'on', 'yes'):
                g_name = (request.POST.get('group_name') or '').strip() or f"{project.name} Group"
                init_msg = (request.POST.get('initial_group_message') or '').strip()
                group_convo = Conversation.objects.create(
                    name=g_name,
                    description=ai_summary or f"Project group for {project.name}",
                    conversation_type='group',
                    project=project,
                    created_by=request.user,
                )
                for pm in project.members.all():
                    ConversationMember.objects.get_or_create(
                        conversation=group_convo, user=pm, defaults={'is_admin': pm == request.user}
                    )
                if init_msg:
                    Message.objects.create(conversation=group_convo, sender=request.user, content=init_msg)

            for m_title, m_date in zip(request.POST.getlist('milestone_titles[]'), request.POST.getlist('milestone_dates[]')):
                if m_title.strip():
                    ProjectMilestone.objects.create(project=project, title=m_title.strip(), due_date=_parse_d(m_date))

            notifs = [
                Notification(
                    recipient=pm,
                    actor=request.user,
                    notification_type='project_update',
                    title=f'Assigned to Project: {project.name}',
                    message=ai_summary[:200] if ai_summary else f'{request.user.get_full_name() or request.user.email} added you to project "{project.name}".',
                    url=f'/projects/{project.id}/',
                )
                for pm in project.members.exclude(id=request.user.id)
            ]
            if notifs:
                Notification.objects.bulk_create(notifs)

            log_activity(request.user, 'created', 'Projects', object_type='Project', object_id=project.id, object_repr=project.name, request=request)
            messages.success(request, f'Project "{project.name}" created and updated on Projects!')
            return redirect('projects:project_detail', pk=project.pk)

        form = TaskForm(request.POST)
        if form.is_valid():
            task = form.save(commit=False)
            task.created_by = request.user
            ai_summary = (request.POST.get('ai_summary') or '').strip()
            if ai_summary and ai_summary not in (task.description or ''):
                task.description = f"{(task.description or '').strip()}\n\nOverall Summary:\n{ai_summary}".strip()
            task.save()

            # Optionally update linked project's description/summary so project details stay clear
            if task.project and (request.POST.get('update_project_summary') in ('1', 'true', 'on', 'yes') or ai_summary):
                summary_line = ai_summary or (task.description or '')[:220]
                if summary_line:
                    update_note = f"[Task Update - {task.title}]: {summary_line}"
                    existing_desc = (task.project.description or '').strip()
                    if update_note not in existing_desc:
                        task.project.description = f"{existing_desc}\n\n{update_note}".strip()
                        task.project.save(update_fields=['description', 'updated_at'])

            # Handle assignees and notify all participants
            assignee_ids = [int(uid) for uid in request.POST.getlist('assignees') if str(uid).isdigit()]
            for assignee_user in User.objects.filter(id__in=assignee_ids):
                TaskAssignee.objects.get_or_create(task=task, user=assignee_user, defaults={'assigned_by': request.user})
            _notify_task_participants(
                task,
                request.user,
                'task_assigned',
                'New Task Assigned',
                f'{request.user.get_full_name() or request.user.email} assigned you to "{task.title}".',
            )

            # Save any uploaded attachments
            for f in request.FILES.getlist('attachments'):
                TaskAttachment.objects.create(
                    task=task,
                    uploaded_by=request.user,
                    file=f,
                    original_filename=f.name,
                    file_size=f.size,
                )

            # Sync task due date to Calendar
            if task.due_date:
                from apps.calendar_app.models import CalendarEvent
                from datetime import datetime, time
                due_dt = timezone.make_aware(datetime.combine(task.due_date, time(10, 0)))
                end_dt = timezone.make_aware(datetime.combine(task.due_date, time(11, 0)))
                cal_ev = CalendarEvent.objects.create(
                    title=f"Task Due: {task.title}",
                    description=task.description or f"Deadline for task {task.title}",
                    event_type='task_deadline',
                    start_datetime=due_dt,
                    end_datetime=end_dt,
                    project=task.project,
                    color='#0d9488',
                    created_by=request.user,
                )
                assigned_users = list(task.assignees.all())
                if assigned_users:
                    cal_ev.attendees.set(assigned_users)

            # Record status history
            TaskStatusHistory.objects.create(
                task=task,
                from_status='',
                to_status=task.status,
                changed_by=request.user,
                reason='Task created'
            )

            log_activity(request.user, 'created', 'Tasks', object_type='Task', object_id=task.id, object_repr=task.title, request=request)
            messages.success(request, f'Task "{task.title}" has been created and assigned!')
            return redirect('tasks:task_detail', pk=task.pk)
        else:
            messages.error(request, 'Please check the task details and fix any errors below.')
    else:
        initial = {}
        project_id = request.GET.get('project')
        if project_id:
            initial['project'] = project_id
        form = TaskForm(initial=initial)

    users = User.objects.filter(is_active=True).select_related('role').order_by('first_name', 'last_name')
    projects = Project.objects.all().order_by('name')
    departments = Department.objects.all().order_by('name')
    categories = TaskCategory.objects.all().order_by('name')
    today = timezone.now().date()
    return render(request, 'tasks/task_form.html', {
        'form': form,
        'users': users,
        'projects': projects,
        'departments': departments,
        'categories': categories,
        'today_iso': today.strftime('%Y-%m-%d'),
        'due_iso': (today + timedelta(days=7)).strftime('%Y-%m-%d'),
        'title': 'Create New Task',
    })


@login_required
def task_edit_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if not (request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied. You do not have permission to edit this task configuration.')
        return redirect('tasks:task_detail', pk=task.pk)

    old_status = task.status

    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task)
        if form.is_valid():
            updated_task = form.save()

            if old_status != updated_task.status:
                TaskStatusHistory.objects.create(
                    task=updated_task,
                    from_status=old_status,
                    to_status=updated_task.status,
                    changed_by=request.user,
                    reason='Status updated during task edit'
                )

            # Update assignees
            new_assignee_ids = {int(uid) for uid in request.POST.getlist('assignees') if str(uid).isdigit()}
            current_assignee_ids = set(task.assignees.values_list('id', flat=True))

            to_add = new_assignee_ids - current_assignee_ids
            to_remove = current_assignee_ids - new_assignee_ids

            for u in User.objects.filter(id__in=to_add):
                TaskAssignee.objects.get_or_create(task=task, user=u, defaults={'assigned_by': request.user})
                if u.id != request.user.id:
                    Notification.objects.create(
                        recipient=u,
                        actor=request.user,
                        notification_type='task_assigned',
                        title='New Task Assigned',
                        message=f'{request.user.get_full_name() or request.user.email} assigned you to "{task.title}".',
                        url=f'/tasks/{task.pk}/',
                        related_object_type='Task',
                        related_object_id=task.pk,
                    )

            TaskAssignee.objects.filter(task=task, user_id__in=to_remove).delete()

            # Notify existing assignees, creator & project manager about task update
            _notify_task_participants(
                updated_task,
                request.user,
                'task_updated',
                f'Task Updated: {updated_task.title}',
                f'{request.user.get_full_name() or request.user.email} updated "{updated_task.title}" ({updated_task.get_status_display()}).',
                exclude_ids=to_add,
            )

            log_activity(request.user, 'updated', 'Tasks', object_type='Task', object_id=task.id, object_repr=task.title, request=request)
            messages.success(request, f'Task "{task.title}" updated!')
            return redirect('tasks:task_detail', pk=task.pk)
        else:
            messages.error(request, 'Please check the task details and fix any errors below.')
    else:
        form = TaskForm(instance=task)

    users = User.objects.filter(is_active=True).select_related('role').order_by('first_name', 'last_name')
    projects = Project.objects.all().order_by('name')
    departments = Department.objects.all().order_by('name')
    categories = TaskCategory.objects.all().order_by('name')
    current_assignee_ids = list(task.assignees.values_list('id', flat=True))
    return render(request, 'tasks/task_form.html', {
        'form': form,
        'task': task,
        'is_edit': True,
        'users': users,
        'projects': projects,
        'departments': departments,
        'categories': categories,
        'current_assignee_ids': current_assignee_ids,
        'title': f'Edit Task: {task.title}'
    })


@login_required
def task_delete_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if not (request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied. Only Teachers, Professors, Administrators, Managers, and Team Leads can delete tasks.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':

        title = task.title
        log_activity(request.user, 'deleted', 'Tasks', object_type='Task', object_id=task.id, object_repr=title, request=request)
        task.delete()
        messages.success(request, f'Task "{title}" deleted.')
        return redirect('tasks:task_list')
    return render(request, 'tasks/task_confirm_delete.html', {'task': task})


@login_required
def add_task_comment_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        form = TaskCommentForm(request.POST)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.task = task
            comment.user = request.user
            comment.save()
            _notify_task_participants(
                task,
                request.user,
                'task_comment',
                f'New Comment on "{task.title}"',
                f'{request.user.get_full_name() or request.user.email}: {comment.content[:150]}',
            )
            log_activity(request.user, 'created', 'Tasks', object_type='TaskComment', object_id=comment.id, object_repr=f'Comment on {task.title}', request=request)
            messages.success(request, 'Comment added.')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def add_subtask_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        form = SubtaskForm(request.POST)
        if form.is_valid():
            subtask = form.save(commit=False)
            subtask.task = task
            subtask.save()
            messages.success(request, 'Subtask added.')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def submit_task_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if request.method == 'POST':
        form = TaskSubmissionForm(request.POST)
        if form.is_valid():
            submission = form.save(commit=False)
            submission.task = task
            submission.submitted_by = request.user
            submission.version = task.submissions.count() + 1
            submission.status = 'pending'
            submission.save()

            # Handle file uploads if any
            files = request.FILES.getlist('submission_files')
            for f in files:
                TaskSubmissionFile.objects.create(
                    submission=submission,
                    file=f,
                    original_filename=f.name,
                    file_size=f.size
                )

            # Update task status to submitted
            old_status = task.status
            task.status = 'submitted'
            task.save()

            TaskStatusHistory.objects.create(
                task=task,
                from_status=old_status,
                to_status='submitted',
                changed_by=request.user,
                reason='Submitted for review'
            )

            _notify_task_participants(
                task,
                request.user,
                'task_submitted',
                'Task Work Submitted',
                f'{request.user.get_full_name() or request.user.email} submitted work for "{task.title}".',
            )

            log_activity(request.user, 'submitted', 'Tasks', object_type='TaskSubmission', object_id=submission.id, object_repr=f'Submission for {task.title}', request=request)
            messages.success(request, 'Work submitted for review!')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def review_task_view(request, pk, submission_id):
    task = get_object_or_404(Task, pk=pk)
    submission = get_object_or_404(TaskSubmission, pk=submission_id, task=task)
    if not (request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied. Only Teachers, Professors, Administrators, Managers, and Team Leads can review deliverables.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':

        form = TaskReviewForm(request.POST)
        if form.is_valid():
            review = form.save(commit=False)
            review.submission = submission
            review.reviewer = request.user
            review.save()

            decision = form.cleaned_data['decision']
            submission.status = decision
            submission.save()

            old_status = task.status
            if decision == 'approved':
                task.status = 'completed'
                task.progress = 100
                task.completed_at = timezone.now()
            elif decision == 'changes_requested':
                task.status = 'changes_requested'
            elif decision == 'rejected':
                task.status = 'in_progress'
            task.save()

            TaskStatusHistory.objects.create(
                task=task,
                from_status=old_status,
                to_status=task.status,
                changed_by=request.user,
                reason=f'Review decision: {decision}'
            )

            notif_type = 'task_approved' if decision == 'approved' else 'changes_requested'
            _notify_task_participants(
                task,
                request.user,
                notif_type,
                f'Submission {decision.replace("_", " ").title()}',
                f'{request.user.get_full_name() or request.user.email} marked your submission on "{task.title}" as {decision.replace("_", " ")}.',
            )

            log_activity(request.user, decision, 'Tasks', object_type='TaskReview', object_id=review.id, object_repr=f'Review of {task.title}', request=request)
            messages.success(request, f'Review submitted: {decision.replace("_", " ").title()}!')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def update_task_progress_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if not (request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied. Only Teachers, Professors, Team Leads, and Administrators can update final task progress.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':
        old_status = task.status
        action = request.POST.get('action', '').strip()
        raw_progress = request.POST.get('progress', '').strip()
        new_status = request.POST.get('status', '').strip()

        if action == 'mark_finished':
            task.status = 'completed'
            task.progress = 100
            task.completed_at = timezone.now()
            reason = 'Teacher marked task as finished (100%)'
        else:
            if raw_progress.isdigit():
                pct = max(0, min(100, int(raw_progress)))
                task.progress = pct
            if new_status and new_status in dict(Task.STATUS_CHOICES):
                task.status = new_status
            if task.progress == 100 or task.status == 'completed':
                task.status = 'completed'
                task.progress = 100
                task.completed_at = timezone.now()
            elif task.status == 'assigned' and task.progress > 0:
                task.status = 'in_progress'
            reason = f'Progress updated to {task.progress}%'

        task.save()
        TaskStatusHistory.objects.create(
            task=task,
            from_status=old_status,
            to_status=task.status,
            changed_by=request.user,
            reason=reason,
        )
        log_activity(
            request.user, 'updated', 'Tasks',
            object_type='Task', object_id=task.pk, object_repr=task.title,
            details=reason, request=request
        )
        _notify_task_participants(
            task,
            request.user,
            'task_completed' if task.status == 'completed' else 'task_updated',
            'Task Marked Finished' if task.status == 'completed' else f'Task Progress Updated: {task.title}',
            f'{request.user.get_full_name() or request.user.email} updated "{task.title}" to {task.progress}% ({task.get_status_display()}).',
        )
        messages.success(request, f'Task progress updated to {task.progress}% ({task.get_status_display()}).')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def toggle_subtask_view(request, pk, subtask_id):
    task = get_object_or_404(Task, pk=pk)
    subtask = get_object_or_404(Subtask, pk=subtask_id, task=task)
    is_assigned = request.user in task.assignees.all()
    if not (is_assigned or request.user.is_lead_or_above or task.created_by == request.user):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'status': 'error', 'message': 'Permission denied.'}, status=403)
        messages.error(request, 'Permission denied.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':
        subtask.is_completed = not subtask.is_completed
        subtask.completed_at = timezone.now() if subtask.is_completed else None
        subtask.save()
        new_pct = task.get_subtask_progress()
        if task.status != 'completed':
            old_status = task.status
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
                _notify_task_participants(
                    task,
                    request.user,
                    'task_updated',
                    f'Task Progress Updated: {task.title}',
                    f'{request.user.get_full_name() or request.user.email} updated "{task.title}" subtasks to {new_pct}%.',
                )
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({
                'status': 'success',
                'is_completed': subtask.is_completed,
                'subtask_progress': new_pct,
                'task_progress': task.progress,
            })
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def log_task_hours_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    is_assigned = request.user in task.assignees.all()
    if not (is_assigned or request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':
        raw_hours = request.POST.get('hours', '').strip()
        work_note = request.POST.get('note', '').strip()
        try:
            hrs = Decimal(raw_hours)
            if hrs <= 0:
                raise InvalidOperation()
        except Exception:
            messages.error(request, 'Please enter a valid positive number of hours.')
            return redirect('tasks:task_detail', pk=task.pk)

        current = task.actual_hours or Decimal('0.0')
        task.actual_hours = current + hrs
        task.save(update_fields=['actual_hours', 'updated_at'])
        TaskStatusHistory.objects.create(
            task=task,
            from_status=task.status,
            to_status=task.status,
            changed_by=request.user,
            reason=f'Logged {hrs}h' + (f': {work_note}' if work_note else ''),
        )
        log_activity(
            request.user, 'updated', 'Tasks',
            object_type='Task', object_id=task.pk, object_repr=task.title,
            details=f'Logged {hrs} hrs', request=request
        )
        messages.success(request, f'Logged {hrs} hrs on "{task.title}".')
    return redirect('tasks:task_detail', pk=task.pk)


@login_required
def upload_task_attachment_view(request, pk):
    task = get_object_or_404(Task, pk=pk)
    is_assigned = request.user in task.assignees.all()
    if not (is_assigned or request.user.is_lead_or_above or task.created_by == request.user):
        messages.error(request, 'Permission denied.')
        return redirect('tasks:task_detail', pk=task.pk)

    if request.method == 'POST':
        uploaded_files = request.FILES.getlist('attachments') or ([request.FILES['file']] if 'file' in request.FILES else [])
        if not uploaded_files:
            messages.error(request, 'Please choose a file to upload.')
            return redirect('tasks:task_detail', pk=task.pk)

        for f in uploaded_files:
            TaskAttachment.objects.create(
                task=task,
                uploaded_by=request.user,
                file=f,
                original_filename=f.name,
                file_size=f.size,
                file_type=getattr(f, 'content_type', '')[:100],
            )
            log_activity(
                request.user, 'uploaded', 'Tasks',
                object_type='Task', object_id=task.pk, object_repr=task.title,
                details=f'Attached file {f.name}', request=request
            )
        messages.success(request, f'Uploaded {len(uploaded_files)} file(s) to task.')
    return redirect('tasks:task_detail', pk=task.pk)


# Kanban board view
@login_required
def kanban_board_view(request):
    user = request.user
    project_filter = request.GET.get('project', '').strip()
    assignee_filter = request.GET.get('assignee', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    status_filter = request.GET.get('status', '').strip()
    query = request.GET.get('q', '').strip()
    start_date = request.GET.get('start_date', '').strip()
    end_date = request.GET.get('end_date', '').strip()

    # Base columns structure (populated exclusively from real database tasks)
    columns = [
        {'id': 'todo', 'status_value': 'assigned', 'title': 'To Do', 'dot_color': '#94a3b8', 'tasks': []},
        {'id': 'in_progress', 'status_value': 'in_progress', 'title': 'In Progress', 'dot_color': '#f59e0b', 'tasks': []},
        {'id': 'review', 'status_value': 'submitted', 'title': 'Review', 'dot_color': '#3b82f6', 'tasks': []},
        {'id': 'completed', 'status_value': 'completed', 'title': 'Completed', 'dot_color': '#22c55e', 'tasks': []},
    ]

    # Map real database tasks into columns
    status_to_col = {
        'assigned': 'todo',
        'todo': 'todo',
        'pending': 'todo',
        'not_started': 'todo',
        'in_progress': 'in_progress',
        'submitted': 'review',
        'changes_requested': 'review',
        'review': 'review',
        'completed': 'completed',
        'approved': 'completed',
    }
    col_map = {c['id']: c for c in columns}

    db_tasks = Task.objects.select_related('project').prefetch_related('assignees').all()
    if user.is_student:
        db_tasks = db_tasks.filter(assignees=user).distinct()
    for t in db_tasks:
        target_col_id = status_to_col.get(t.status, 'todo')
        assignees_list = list(t.assignees.all())
        avatars = []
        for a in assignees_list[:2]:
            if a.profile_picture:
                avatars.append(a.profile_picture.url)
            else:
                avatars.append('img/avatars/rahul_kumar.jpg')
        if not avatars:
            avatars = ['img/avatars/rahul_kumar.jpg']

        assignee_names = ', '.join([a.get_full_name() for a in assignees_list]) or 'Unassigned'
        proj_name = t.project.name if t.project else 'TaskWave'
        prio_title = t.get_priority_display() if hasattr(t, 'get_priority_display') else t.priority.capitalize()

        task_item = {
            'id': t.id,
            'title': t.title,
            'desc': (t.description[:70] + '...') if len(t.description) > 70 else (t.description or 'Task deliverable'),
            'project': proj_name,
            'tags': [proj_name, prio_title],
            'priority': prio_title,
            'priority_class': f"badge-{t.priority.lower()}",
            'date': t.due_date.strftime('%d %b %Y') if t.due_date else 'No deadline',
            'date_iso': t.due_date.strftime('%Y-%m-%d') if t.due_date else '',
            'assignee_names': assignee_names,
            'avatars': avatars,
            'extra': max(0, len(assignees_list) - 2),
            'is_real': True,
        }
        # Prepend real tasks to column
        if target_col_id in col_map:
            col_map[target_col_id]['tasks'].insert(0, task_item)

    # Calculate counts
    for col in columns:
        col['count'] = len(col['tasks'])

    # Aggregate all distinct projects and assignees for dropdowns from real data
    all_projects = sorted(list({p.name for p in Project.objects.all()}))
    all_assignees = sorted(list({u.get_full_name() for u in User.objects.filter(is_active=True) if u.get_full_name()}))

    context = {
        'columns': columns,
        'all_projects': all_projects,
        'all_assignees': all_assignees,
        'selected_project': project_filter,
        'selected_assignee': assignee_filter,
        'selected_priority': priority_filter,
        'selected_status': status_filter,
        'query': query,
        'start_date': start_date,
        'end_date': end_date,
    }
    return render(request, 'tasks/kanban_board.html', context)
