from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count, Q
from django.utils import timezone
from datetime import timedelta
from django.http import JsonResponse

from apps.projects.models import Project
from apps.tasks.models import Task, TaskSubmission, Subtask
from apps.users.models import User
from apps.departments.models import Department
from apps.meetings.models import Meeting
from apps.audit.models import ActivityLog
from apps.overtime.models import OvertimeRequest



@login_required
def dashboard_view(request):
    user = request.user
    today = timezone.now().date()

    # Determine user permissions / role
    is_admin_or_pm = user.is_superuser or bool(user.role and user.role.name in ['Administrator', 'Project Manager'])

    if is_admin_or_pm:
        all_tasks_qs = Task.objects.select_related('project').prefetch_related('assignees').all()
        total_tasks = all_tasks_qs.count()
        completed_tasks = all_tasks_qs.filter(status='completed').count()
        in_progress_tasks = all_tasks_qs.filter(status='in_progress').count()
        assigned_tasks = all_tasks_qs.filter(status__in=['assigned', 'submitted']).count()
        overdue_tasks = all_tasks_qs.filter(status__in=['assigned', 'in_progress'], due_date__lt=today).count()

        if total_tasks > 0:
            completed_percent = int(completed_tasks / total_tasks * 100)
            in_progress_percent = int(in_progress_tasks / total_tasks * 100)
            assigned_percent = int(assigned_tasks / total_tasks * 100)
            overdue_percent = int(overdue_tasks / total_tasks * 100)
        else:
            completed_percent = in_progress_percent = assigned_percent = overdue_percent = 0

        priority_map = {
            'urgent': ('Urgent', 'badge-urgent', '#ef4444'),
            'critical': ('Critical', 'badge-urgent', '#ef4444'),
            'high': ('High', 'badge-high', '#ef4444'),
            'medium': ('Medium', 'badge-medium', '#f59e0b'),
            'low': ('Low', 'badge-low', '#10b981'),
        }
        deadlines = []
        for t in all_tasks_qs.exclude(status='completed').order_by('due_date')[:5]:
            if t.due_date:
                if t.due_date == today:
                    time_label, time_class = 'Today', 'text-danger'
                elif t.due_date == today + timedelta(days=1):
                    time_label, time_class = 'Tomorrow', 'text-orange'
                elif t.due_date < today:
                    time_label, time_class = f'{(today - t.due_date).days}d Overdue', 'text-danger'
                else:
                    time_label, time_class = t.due_date.strftime('%d %b %Y'), 'text-muted'
            else:
                time_label, time_class = 'No Due Date', 'text-muted'
            p_label, p_class, p_color = priority_map.get(t.priority, ('Medium', 'badge-medium', '#3b82f6'))
            deadlines.append({
                'title': t.title,
                'project': f'Project: {t.project.name if t.project else "General"}',
                'time_label': time_label,
                'time_class': time_class,
                'priority': p_label,
                'priority_class': p_class,
                'bar_color': p_color,
            })

        activities = []
        for log in ActivityLog.objects.select_related('user').order_by('-timestamp')[:12]:
            actor_name = log.user.get_full_name() if log.user else 'System'
            activities.append({
                'icon': 'ri-check-line' if log.action in ('completed', 'approved') else 'ri-time-line',
                'icon_bg': '#0d9488' if log.action in ('completed', 'approved') else '#0f766e',
                'title': f'{actor_name} {log.action} ({log.module})',
                'subtitle': log.object_repr or log.module,
                'time': log.timestamp.strftime('%d %b, %I:%M %p'),
            })

        team_workload = []
        for u in User.objects.filter(is_active=True, assigned_tasks__isnull=False).distinct().select_related('role')[:6]:
            u_tasks = Task.objects.filter(assignees=u)
            u_total = u_tasks.count()
            if u_total == 0:
                continue
            u_done = u_tasks.filter(status='completed').count()
            total_prog = sum(100 if t.status == 'completed' else (t.progress or 0) for t in u_tasks)
            u_pct = int(total_prog / u_total)
            team_workload.append({
                'initials': u.get_initials(),
                'avatar': u.profile_picture.url if u.profile_picture else '',
                'avatar_bg': '#ea580c',
                'name': u.get_full_name() or u.email,
                'role': u.get_designation_display() if u.designation else (u.role.name if u.role else 'Member'),
                'completed': u_done,
                'total': u_total,
                'percent': u_pct,
                'bar_color': '#22c55e' if u_pct >= 65 else ('#f59e0b' if u_pct >= 30 else '#94a3b8'),
            })

        tasks_by_project = []
        for p in Project.objects.prefetch_related('tasks').all().order_by('-updated_at')[:5]:
            p_tasks = list(p.tasks.all())
            p_total = len(p_tasks)
            p_done = sum(1 for t in p_tasks if t.status == 'completed')
            p_pct = 100 if p.status == 'completed' else (int(p_done / p_total * 100) if p_total > 0 else 0)
            tasks_by_project.append({
                'name': p.name,
                'subtitle': f'{p.get_status_display()} • ' + ((p.description[:30] + '...') if p.description and len(p.description) > 30 else (p.description or 'Workspace project')),
                'icon': 'ri-folder-3-line',
                'icon_bg': '#0d9488',
                'completed': p_done,
                'total': p_total,
                'percent': p_pct,
                'bar_color': '#22c55e' if p_pct >= 65 else ('#f59e0b' if p_pct >= 30 else '#94a3b8'),
                'has_dot': p_done > 0 or p.status == 'completed',
            })
    else:
        # ============================================================
        # TEACHER / EMPLOYEE PERSONALIZED DASHBOARD
        # Teachers see tasks assigned to or created by them; students see only their assigned tasks
        # ============================================================
        if user.is_lead_or_above:
            employee_tasks = Task.objects.filter(Q(assignees=user) | Q(created_by=user)).distinct().select_related('project')
        else:
            employee_tasks = Task.objects.filter(assignees=user).select_related('project')
        total_tasks = employee_tasks.count()
        completed_tasks = employee_tasks.filter(status='completed').count()
        in_progress_tasks = employee_tasks.filter(status='in_progress').count()
        assigned_tasks = employee_tasks.filter(status__in=['assigned', 'submitted']).count()
        overdue_tasks = employee_tasks.filter(status__in=['assigned', 'in_progress'], due_date__lt=today).count()

        if total_tasks > 0:
            completed_percent = int(completed_tasks / total_tasks * 100)
            in_progress_percent = int(in_progress_tasks / total_tasks * 100)
            assigned_percent = int(assigned_tasks / total_tasks * 100)
            overdue_percent = int(overdue_tasks / total_tasks * 100)
        else:
            completed_percent = 0
            in_progress_percent = 0
            assigned_percent = 0
            overdue_percent = 0

        # Subtask progress for this employee
        subtasks_qs = Subtask.objects.filter(task__assignees=user)
        total_subtasks = subtasks_qs.count()
        completed_subtasks = subtasks_qs.filter(is_completed=True).count()
        subtask_percent = int(completed_subtasks / total_subtasks * 100) if total_subtasks > 0 else 0

        # Overtime metrics for this employee
        ot_qs = OvertimeRequest.objects.filter(employee=user)
        total_ot_hours = sum(r.requested_hours for r in ot_qs)
        approved_ot_hours = sum(r.approved_hours for r in ot_qs.filter(status='approved'))
        ot_percent = int(approved_ot_hours / total_ot_hours * 100) if total_ot_hours > 0 else 0

        # Personal Upcoming Deadlines
        deadlines = []
        for t in employee_tasks.exclude(status='completed').order_by('due_date')[:5]:
            if t.due_date:
                if t.due_date == today:
                    time_label = 'Today'
                    time_class = 'text-danger'
                elif t.due_date == today + timedelta(days=1):
                    time_label = 'Tomorrow'
                    time_class = 'text-orange'
                elif t.due_date < today:
                    diff = (today - t.due_date).days
                    time_label = f'{diff}d Overdue'
                    time_class = 'text-danger'
                else:
                    time_label = t.due_date.strftime('%d %b %Y')
                    time_class = 'text-muted'
            else:
                time_label = 'No Due Date'
                time_class = 'text-muted'

            priority_map = {
                'urgent': ('Urgent', 'badge-urgent', '#ef4444'),
                'high': ('High', 'badge-high', '#ef4444'),
                'medium': ('Medium', 'badge-medium', '#f59e0b'),
                'low': ('Low', 'badge-low', '#10b981'),
            }
            p_label, p_class, p_color = priority_map.get(t.priority, ('Medium', 'badge-medium', '#3b82f6'))
            deadlines.append({
                'title': t.title,
                'project': f'Project: {t.project.name if t.project else "General"}',
                'time_label': time_label,
                'time_class': time_class,
                'priority': p_label,
                'priority_class': p_class,
                'bar_color': p_color
            })

        if not deadlines:
            deadlines = [{
                'title': 'No pending deadlines',
                'project': 'All assigned tasks completed',
                'time_label': 'All done',
                'time_class': 'text-success',
                'priority': 'Completed',
                'priority_class': 'badge-completed',
                'bar_color': '#22c55e'
            }]

        # Personal Activities only
        activities = []
        user_logs = ActivityLog.objects.filter(user=user).order_by('-timestamp')[:6]
        for log in user_logs:
            icon = 'ri-time-line'
            icon_bg = '#3b82f6'
            if log.action in ('completed', 'approved'):
                icon = 'ri-check-line'
                icon_bg = '#22c55e'
            elif log.action == 'submitted':
                icon = 'ri-send-plane-line'
                icon_bg = '#8b5cf6'
            elif log.action in ('created', 'uploaded'):
                icon = 'ri-add-line'
                icon_bg = '#10b981'
            elif log.action == 'logged_in':
                icon = 'ri-login-box-line'
                icon_bg = '#0284c7'

            now = timezone.now()
            diff = now - log.timestamp
            if diff.days == 0:
                if diff.seconds < 3600:
                    time_str = f'{max(1, diff.seconds // 60)} mins ago'
                else:
                    time_str = f'{diff.seconds // 3600} hours ago'
            else:
                time_str = f'{diff.days} days ago'

            activities.append({
                'icon': icon,
                'icon_bg': icon_bg,
                'title': f'{log.action.title()}: {log.module}',
                'subtitle': log.object_repr,
                'time': time_str,
            })

        if not activities:
            activities = [{
                'icon': 'ri-checkbox-circle-line',
                'icon_bg': '#22c55e',
                'title': 'Welcome to TaskWave',
                'subtitle': 'Your activity will appear here as you work on tasks',
                'time': 'Just now',
            }]

        # Personal or Assigned Student Workload Breakdown
        if user.is_lead_or_above:
            team_workload = []
            assigned_student_users = User.objects.filter(
                is_active=True, assigned_tasks__in=employee_tasks
            ).distinct().select_related('role')[:6]
            for u in assigned_student_users:
                u_tasks = employee_tasks.filter(assignees=u)
                u_total = u_tasks.count()
                if u_total == 0:
                    continue
                u_done = u_tasks.filter(status='completed').count()
                total_prog = sum(100 if t.status == 'completed' else (t.progress or 0) for t in u_tasks)
                u_pct = int(total_prog / u_total)
                team_workload.append({
                    'initials': u.get_initials(),
                    'avatar': u.profile_picture.url if u.profile_picture else '',
                    'avatar_bg': '#2563eb',
                    'name': u.get_full_name() or u.email,
                    'role': u.get_designation_display() if u.designation else (u.role.name if u.role else 'Member'),
                    'completed': u_done,
                    'total': u_total,
                    'percent': u_pct,
                    'bar_color': '#22c55e' if u_pct >= 65 else ('#f59e0b' if u_pct >= 30 else '#94a3b8'),
                })
        else:
            team_workload = [
                {
                    'initials': 'AT',
                    'avatar': None,
                    'avatar_bg': '#f59e0b',
                    'name': 'In Progress Tasks',
                    'role': 'Active assignments',
                    'completed': in_progress_tasks,
                    'total': total_tasks,
                    'percent': in_progress_percent,
                    'bar_color': '#f59e0b'
                },
                {
                    'initials': 'CT',
                    'avatar': None,
                    'avatar_bg': '#22c55e',
                    'name': 'Completed Tasks',
                    'role': 'Delivered work',
                    'completed': completed_tasks,
                    'total': total_tasks,
                    'percent': completed_percent,
                    'bar_color': '#22c55e'
                },
                {
                    'initials': 'ST',
                    'avatar': None,
                    'avatar_bg': '#3b82f6',
                    'name': 'Subtask Checklist',
                    'role': 'Subtask items completed',
                    'completed': completed_subtasks,
                    'total': total_subtasks,
                    'percent': subtask_percent,
                    'bar_color': '#3b82f6'
                }
            ]

        # Tasks by Project: prioritize projects where this employee has active assigned tasks
        user_projects = Project.objects.filter(tasks__assignees=user).distinct()
        if not user_projects.exists():
            user_projects = Project.objects.filter(members=user).distinct()

        tasks_by_project = []
        icons = [
            ('ri-macbook-line', '#3b82f6'),
            ('ri-tools-line', '#d97706'),
            ('ri-smartphone-line', '#ec4899'),
            ('ri-window-line', '#0284c7'),
            ('ri-shield-check-line', '#10b981')
        ]
        for idx, p in enumerate(user_projects[:5]):
            p_tasks = employee_tasks.filter(project=p)
            p_total = p_tasks.count()
            p_completed = p_tasks.filter(status='completed').count()
            p_percent = int(p_completed / p_total * 100) if p_total > 0 else 0
            icon, icon_bg = icons[idx % len(icons)]
            tasks_by_project.append({
                'name': p.name,
                'subtitle': f'My assigned tasks in {p.name}',
                'icon': icon,
                'icon_bg': icon_bg,
                'completed': p_completed,
                'total': p_total,
                'percent': p_percent,
                'bar_color': '#22c55e' if p_percent >= 75 else ('#f59e0b' if p_percent >= 30 else '#94a3b8'),
                'has_dot': p_completed > 0
            })

        if not tasks_by_project:
            tasks_by_project = [{
                'name': 'No Project Assignments',
                'subtitle': 'Contact your Project Manager for assignments',
                'icon': 'ri-folder-info-line',
                'icon_bg': '#94a3b8',
                'completed': 0,
                'total': 0,
                'percent': 0,
                'bar_color': '#cbd5e1',
                'has_dot': False
            }]

    # Overview chart data tailored strictly to real database tasks
    scoped_tasks = all_tasks_qs if is_admin_or_pm else employee_tasks
    days_window = [today - timedelta(days=i) for i in range(6, -1, -1)]
    chart_labels = [d.strftime("%a") for d in days_window]
    chart_completed = [scoped_tasks.filter(status='completed', completed_at__date=d).count() for d in days_window]
    chart_in_progress = [scoped_tasks.filter(status='in_progress', updated_at__date=d).count() for d in days_window]
    chart_overdue = [scoped_tasks.filter(status__in=['assigned', 'in_progress'], due_date=d).count() if d < today else 0 for d in days_window]
    chart_assigned = [scoped_tasks.filter(created_at__date=d).count() for d in days_window]
    peak = max([1] + chart_completed + chart_in_progress + chart_overdue + chart_assigned)
    chart_max_y = max(5, peak + 2)

    dash_chart_data = {
        'labels': chart_labels,
        'completed': chart_completed,
        'in_progress': chart_in_progress,
        'overdue': chart_overdue,
        'assigned': chart_assigned,
        'max_y': chart_max_y,
        'step_size': 2 if chart_max_y <= 10 else 10,
        'total_tasks': total_tasks,
        'donut_data': [0, 0, 1, 0] if total_tasks == 0 else [completed_tasks, in_progress_tasks, assigned_tasks, overdue_tasks],
        'donut_colors': ['#e2e8f0', '#e2e8f0', '#e2e8f0', '#e2e8f0'] if total_tasks == 0 else ['#22c55e', '#f59e0b', '#94a3b8', '#ef4444'],
    }

    context = {
        'total_tasks': total_tasks,
        'completed_tasks': completed_tasks,
        'in_progress_tasks': in_progress_tasks,
        'assigned_tasks': assigned_tasks,
        'overdue_tasks': overdue_tasks,
        'completed_percent': completed_percent,
        'in_progress_percent': in_progress_percent,
        'assigned_percent': assigned_percent,
        'overdue_percent': overdue_percent,
        'deadlines': deadlines,
        'activities': activities,
        'team_workload': team_workload,
        'tasks_by_project': tasks_by_project,
        'is_admin_or_pm': is_admin_or_pm,
        'chart_labels': chart_labels,
        'chart_completed': chart_completed,
        'chart_in_progress': chart_in_progress,
        'chart_overdue': chart_overdue,
        'chart_assigned': chart_assigned,
        'chart_max_y': chart_max_y,
        'dash_chart_data': dash_chart_data,
    }

    if request.GET.get('view') == 'admin' and is_admin_or_pm:
        return admin_dashboard_view(request)

    return render(request, 'core/dashboard.html', context)


@login_required
def admin_dashboard_view(request):
    if not (request.user.is_superuser or (request.user.role and request.user.role.name in ['Administrator', 'Project Manager'])):
        messages.error(request, "Access denied. Administrator privileges required.")
        return redirect('core:dashboard')

    from apps.files.models import ProjectFile
    today = timezone.now().date()

    all_projects = Project.objects.select_related('department', 'manager').prefetch_related('tasks', 'members').all().order_by('-updated_at')
    total_projects = all_projects.count()
    completed_projects = all_projects.filter(status='completed').count()
    active_projects = all_projects.filter(status__in=['active', 'in_progress']).count()

    all_tasks = Task.objects.select_related('project', 'department').prefetch_related('assignees').all().order_by('-updated_at')
    total_tasks = all_tasks.count()
    completed_tasks = all_tasks.filter(status='completed').count()
    in_progress_tasks = all_tasks.filter(status='in_progress').count()
    assigned_tasks = all_tasks.filter(status__in=['assigned', 'submitted', 'under_review']).count()
    overdue_tasks = all_tasks.filter(status__in=['assigned', 'in_progress'], due_date__lt=today).count()

    def _pct(part, whole):
        return int((part / whole) * 100) if whole > 0 else 0

    active_members = User.objects.filter(is_active=True).count()
    total_files = ProjectFile.objects.filter(is_deleted=False).count()
    total_meetings = Meeting.objects.count()

    high_priority_tasks = all_tasks.filter(priority__in=['high', 'critical']).count()
    medium_priority_tasks = all_tasks.filter(priority='medium').count()
    low_priority_tasks = all_tasks.filter(priority='low').count()

    recent_activities = ActivityLog.objects.select_related('user').order_by('-timestamp')[:15]
    recent_tasks = all_tasks[:8]

    ongoing_projects = []
    for p in all_projects[:8]:
        p_tasks = list(p.tasks.all())
        p_total = len(p_tasks)
        p_done = sum(1 for t in p_tasks if t.status == 'completed')
        pct = 100 if p.status == 'completed' else (int((p_done / p_total) * 100) if p_total > 0 else 0)
        ongoing_projects.append({
            'id': p.id,
            'name': p.name,
            'status': p.get_status_display(),
            'status_code': p.status,
            'manager': p.manager.get_full_name() if p.manager else 'Unassigned',
            'completed': p_done,
            'total': p_total,
            'percent': pct,
            'end_date': p.end_date,
        })

    recent_files = ProjectFile.objects.filter(is_deleted=False).select_related('uploaded_by', 'project').order_by('-uploaded_at')[:6]
    recent_meetings = Meeting.objects.select_related('host').order_by('-scheduled_start')[:6]

    dept_stats = []
    max_dept = 1
    for dept in Department.objects.annotate(task_count=Count('tasks')).order_by('-task_count')[:5]:
        max_dept = max(max_dept, dept.task_count)
        dept_stats.append({'name': dept.name, 'count': dept.task_count})
    for d in dept_stats:
        d['percent'] = int((d['count'] / max_dept) * 100) if max_dept > 0 else 0

    admin_chart_data = {
        'task_overview': [completed_tasks, in_progress_tasks, assigned_tasks, overdue_tasks],
        'priority_dist': [high_priority_tasks, medium_priority_tasks, low_priority_tasks],
        'project_status': {
            'labels': ['Planning', 'Active', 'On Hold', 'Completed'],
            'counts': [
                all_projects.filter(status='planning').count(),
                active_projects,
                all_projects.filter(status='on_hold').count(),
                completed_projects,
            ],
        },
    }

    context = {
        'total_projects': total_projects,
        'completed_projects': completed_projects,
        'active_projects': active_projects,
        'total_tasks': total_tasks,
        'completed_tasks': completed_tasks,
        'in_progress_tasks': in_progress_tasks,
        'assigned_tasks': assigned_tasks,
        'overdue_tasks': overdue_tasks,
        'completed_pct': _pct(completed_tasks, total_tasks),
        'in_progress_pct': _pct(in_progress_tasks, total_tasks),
        'assigned_pct': _pct(assigned_tasks, total_tasks),
        'overdue_pct': _pct(overdue_tasks, total_tasks),
        'active_members': active_members,
        'total_files': total_files,
        'total_meetings': total_meetings,
        'high_priority_tasks': high_priority_tasks,
        'medium_priority_tasks': medium_priority_tasks,
        'low_priority_tasks': low_priority_tasks,
        'high_pct': _pct(high_priority_tasks, total_tasks),
        'medium_pct': _pct(medium_priority_tasks, total_tasks),
        'low_pct': _pct(low_priority_tasks, total_tasks),
        'recent_activities': recent_activities,
        'recent_tasks': recent_tasks,
        'ongoing_projects': ongoing_projects,
        'recent_files': recent_files,
        'recent_meetings': recent_meetings,
        'dept_stats': dept_stats,
        'admin_chart_data': admin_chart_data,
    }
    return render(request, 'core/admin_dashboard.html', context)


@login_required
def empty_states_view(request):
    return render(request, 'core/empty_states.html')


@login_required
def global_search_view(request):
    query = request.GET.get('q', '').strip()
    results = {
        'tasks': [],
        'projects': [],
        'users': [],
        'query': query
    }
    if query:
        results['tasks'] = Task.objects.filter(
            Q(title__icontains=query) | Q(description__icontains=query) | Q(task_number__icontains=query)
        )[:10]
        results['projects'] = Project.objects.filter(
            Q(name__icontains=query) | Q(description__icontains=query) | Q(project_key__icontains=query)
        )[:10]
        results['users'] = User.objects.filter(
            Q(first_name__icontains=query) | Q(last_name__icontains=query) | Q(email__icontains=query)
        )[:10]

    return render(request, 'core/search_results.html', results)


def home_view(request):
    """Public decorative landing page (also viewable by authenticated users without login/signup buttons)."""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        email = request.POST.get('email', '').strip()
        message_text = request.POST.get('message', '').strip()
        if name and email and message_text:
            messages.success(request, f'Thank you, {name}! Your inquiry has been received by the TaskWave team.')
            return redirect('core:home')
        messages.error(request, 'Please complete your name, email, and message.')
    return render(request, 'core/home.html')


@login_required
def help_support_view(request):
    return render(request, 'core/help_support.html')


# Error handlers
def error_404(request, exception=None):
    return render(request, 'errors/404.html', status=404)


def error_403(request, exception=None):
    return render(request, 'errors/403.html', status=403)


def error_500(request):
    return render(request, 'errors/500.html', status=500)
