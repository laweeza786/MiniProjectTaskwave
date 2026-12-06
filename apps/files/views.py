from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.contrib import messages
from django.http import HttpResponse, Http404, FileResponse, JsonResponse
from django.db.models import Sum, Q, Count
from django.core.paginator import Paginator
from django.utils import timezone
import os

from apps.files.models import ProjectFile, FileShare
from apps.projects.models import Project
from apps.tasks.models import Task
from apps.users.models import User
from apps.notifications.models import Notification
from apps.audit.middleware import log_activity


def _accessible_projects_qs(user):
    if user.is_admin_user:
        return Project.objects.all()
    return Project.objects.filter(
        Q(manager=user) | Q(created_by=user) | Q(members=user)
    ).distinct()


def _accessible_files_qs(user):
    qs = ProjectFile.objects.select_related(
        'uploaded_by', 'project', 'task', 'assigned_reviewer', 'reviewed_by'
    ).prefetch_related('shares')
    if user.is_admin_user:
        return qs
    return qs.filter(
        Q(uploaded_by=user) |
        Q(assigned_reviewer=user) |
        Q(project__manager=user) |
        Q(project__created_by=user) |
        Q(project__members=user) |
        Q(shares__shared_with=user)
    ).distinct()


def _available_reviewers_qs(user):
    qs = User.objects.filter(is_active=True).filter(
        Q(designation__in=['teacher', 'professor', 'assistant_professor']) |
        Q(role__name__in=['Administrator', 'Project Manager', 'Team Lead']) |
        Q(is_superuser=True)
    )
    if not user.is_admin_user and getattr(user, 'institution', ''):
        college_qs = qs.filter(institution__iexact=user.institution.strip())
        if college_qs.exists():
            return college_qs.order_by('first_name', 'last_name')
    return qs.order_by('first_name', 'last_name')


def format_bytes(size):
    if size < 1024:
        return f"{size} B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    elif size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    else:
        return f"{size / (1024 * 1024 * 1024):.1f} GB"


@login_required
def file_list_view(request):
    base_files = _accessible_files_qs(request.user)

    # Top KPI Metrics
    total_files = base_files.filter(is_deleted=False).count()
    total_bytes = base_files.filter(is_deleted=False).aggregate(s=Sum('file_size'))['s'] or 0
    total_storage_display = format_bytes(total_bytes)
    shared_files_count = base_files.filter(is_deleted=False, shares__isnull=False).distinct().count()
    deleted_files_count = base_files.filter(is_deleted=True).count()
    pending_review_count = base_files.filter(is_deleted=False, submission_status='submitted_for_review').count()

    # Filters
    type_filter = request.GET.get('type', '').strip().lower()
    if type_filter == 'deleted':
        files_qs = base_files.filter(is_deleted=True)
    elif type_filter == 'shared':
        files_qs = base_files.filter(is_deleted=False, shares__isnull=False).distinct()
    elif type_filter == 'pending_review':
        files_qs = base_files.filter(is_deleted=False, submission_status='submitted_for_review')
    elif type_filter == 'my_submissions':
        files_qs = base_files.filter(is_deleted=False, uploaded_by=request.user).exclude(submission_status='general')
    else:
        files_qs = base_files.filter(is_deleted=False)

    project_filter = request.GET.get('project', '').strip()
    if project_filter:
        if project_filter.isdigit():
            files_qs = files_qs.filter(project_id=int(project_filter))
        else:
            files_qs = files_qs.filter(project__name__iexact=project_filter)

    file_type_filter = request.GET.get('file_type', '').strip()
    if file_type_filter:
        files_qs = files_qs.filter(file_type__iexact=file_type_filter)

    member_filter = request.GET.get('member', '').strip()
    if member_filter:
        if member_filter.isdigit():
            files_qs = files_qs.filter(uploaded_by_id=int(member_filter))
        else:
            files_qs = files_qs.filter(
                Q(uploaded_by__first_name__icontains=member_filter) |
                Q(uploaded_by__last_name__icontains=member_filter)
            )

    query = request.GET.get('q', '').strip()
    if query:
        files_qs = files_qs.filter(
            Q(name__icontains=query) |
            Q(original_filename__icontains=query) |
            Q(project__name__icontains=query)
        )

    # Project Folders Data
    folder_colors = {
        'TaskWave API': ('#fef3c7', '#d97706'),
        'Mobile App': ('#e0f2fe', '#0284c7'),
        'UI Design': ('#dcfce7', '#16a34a'),
        'Documentation': ('#f3e8ff', '#9333ea'),
        'QA & Testing': ('#ffedd5', '#ea580c'),
    }

    all_projects = _accessible_projects_qs(request.user).order_by('name')
    project_folders = []
    for p in all_projects:
        p_files = base_files.filter(project=p, is_deleted=False)
        p_count = p_files.count()
        p_size = p_files.aggregate(s=Sum('file_size'))['s'] or 0
        bg_color, icon_color = folder_colors.get(p.name, ('#f1f5f9', '#475569'))
        project_folders.append({
            'id': p.id,
            'name': p.name,
            'files_count': p_count,
            'size_display': format_bytes(p_size),
            'bg_color': bg_color,
            'icon_color': icon_color,
            'is_selected': (project_filter == str(p.id) or project_filter.lower() == p.name.lower()),
        })

    # View Mode (list vs grid)
    view_mode = request.GET.get('view', 'list').strip().lower()
    if view_mode not in ['list', 'grid']:
        view_mode = 'list'

    # Pagination
    try:
        per_page = int(request.GET.get('per_page', 10))
    except (ValueError, TypeError):
        per_page = 10

    paginator = Paginator(files_qs, per_page)
    page_number = request.GET.get('page', 1)
    page_obj = paginator.get_page(page_number)

    # First file for preview drawer default
    first_file = page_obj[0] if page_obj else None

    # Available File Types, Visible Members & Reviewers
    all_file_types = ['PDF', 'SQL', 'FIG', 'DOCX', 'XLSX', 'ZIP', 'PNG', 'JPG']
    all_members = User.objects.filter(is_active=True).order_by('first_name', 'last_name')
    if not request.user.is_admin_user and getattr(request.user, 'institution', ''):
        college_members = all_members.filter(institution__iexact=request.user.institution.strip())
        if college_members.exists():
            all_members = college_members
    reviewers = _available_reviewers_qs(request.user)
    user_tasks = Task.objects.filter(
        Q(assignees=request.user) | Q(project__in=all_projects)
    ).distinct().order_by('-created_at')[:50]

    context = {
        'page_obj': page_obj,
        'files': page_obj.object_list,
        'first_file': first_file,
        'total_files': total_files,
        'total_storage_display': total_storage_display,
        'shared_files_count': shared_files_count,
        'deleted_files_count': deleted_files_count,
        'pending_review_count': pending_review_count,
        'project_folders': project_folders,
        'projects': all_projects,
        'all_file_types': all_file_types,
        'all_members': all_members,
        'reviewers': reviewers,
        'user_tasks': user_tasks,
        'selected_type': type_filter or 'all',
        'selected_project': project_filter,
        'selected_file_type': file_type_filter,
        'selected_member': member_filter,
        'view_mode': view_mode,
        'per_page': per_page,
        'q': query,
        'total_filtered_count': files_qs.count(),
    }
    return render(request, 'files/file_list.html', context)


@login_required
def file_upload_view(request):
    if request.method == 'POST':
        uploaded_files = request.FILES.getlist('file') or request.FILES.getlist('files')
        if not uploaded_files and request.FILES.get('file'):
            uploaded_files = [request.FILES['file']]

        project_id = request.POST.get('project') or None
        if project_id and str(project_id).isdigit():
            project = Project.objects.filter(id=int(project_id)).first()
        elif project_id:
            project = Project.objects.filter(name__iexact=project_id).first()
        else:
            project = None

        task_id = request.POST.get('task') or None
        task = Task.objects.filter(id=int(task_id)).first() if (task_id and str(task_id).isdigit()) else None

        submit_for_review = request.POST.get('submit_for_review') in ('1', 'true', 'on', 'yes')
        reviewer_id = request.POST.get('assigned_reviewer') or ''
        reviewer = User.objects.filter(id=int(reviewer_id)).first() if reviewer_id.isdigit() else None
        if submit_for_review and not reviewer and project:
            reviewer = project.manager or project.created_by
        if submit_for_review and not reviewer and task:
            reviewer = task.created_by

        count = 0
        for uploaded in uploaded_files:
            ext = uploaded.name.split('.')[-1].upper() if '.' in uploaded.name else 'FILE'
            status = 'submitted_for_review' if submit_for_review else 'general'
            f = ProjectFile.objects.create(
                name=uploaded.name,
                original_filename=uploaded.name,
                file=uploaded,
                file_type=ext,
                file_size=uploaded.size,
                project=project,
                task=task,
                uploaded_by=request.user,
                submission_status=status,
                assigned_reviewer=reviewer if submit_for_review else None,
                is_deleted=False,
            )
            if submit_for_review and reviewer and reviewer != request.user:
                FileShare.objects.get_or_create(
                    file=f,
                    shared_with=reviewer,
                    defaults={'shared_by': request.user, 'can_download': True},
                )
                Notification.objects.create(
                    recipient=reviewer,
                    actor=request.user,
                    notification_type='file_shared',
                    title='Completed File Sent for Review',
                    message=(
                        f'{request.user.get_full_name() or request.user.email} submitted "{f.name}"'
                        f'{" for " + project.name if project else ""} for review.'
                    ),
                    url='/files/?type=pending_review',
                )
            count += 1
            log_activity(request.user, 'uploaded', 'Files', object_type='ProjectFile', object_id=f.id, object_repr=f.name, request=request)

        if count > 0:
            if submit_for_review:
                messages.success(request, f'{count} completed file(s) uploaded and sent to teacher for review.')
            else:
                messages.success(request, f'{count} file(s) uploaded successfully!')
        else:
            messages.error(request, 'Please select a file to upload.')

    next_url = request.POST.get('next')
    if next_url:
        return redirect(next_url)
    return redirect('files:list')


@login_required
def folder_create_view(request):
    if not request.user.is_lead_or_above:
        messages.error(request, 'Permission denied. Only faculty or administrators can create project folders.')
        return redirect('files:list')
    if request.method == 'POST':
        folder_name = request.POST.get('folder_name', '').strip()
        description = request.POST.get('description', '').strip()
        if not folder_name:
            messages.error(request, 'Folder name is required.')
            return redirect('files:list')

        # Check if project folder already exists
        import secrets
        p, created = Project.objects.get_or_create(
            name=folder_name,
            defaults={
                'project_key': f"P-{secrets.token_hex(2).upper()}",
                'description': description or f"Folder for {folder_name} documents.",
                'status': 'active',
                'created_by': request.user,
            }
        )
        if not created and not request.user.is_admin_user:
            p.members.add(request.user)
        log_activity(request.user, 'created', 'Files', object_type='Folder', object_id=p.id, object_repr=p.name, request=request)
        messages.success(request, f'Folder "{p.name}" created successfully!')
    return redirect('files:list')


@login_required
@xframe_options_sameorigin
def file_download_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if not file_obj.file:
        raise Http404('File not found.')

    try:
        inline = request.GET.get('inline') == '1'
        filename = file_obj.original_filename or file_obj.name
        response = FileResponse(
            file_obj.file.open('rb'),
            as_attachment=not inline,
            filename=filename,
        )
        if inline and (file_obj.file_type == 'PDF' or str(filename).lower().endswith('.pdf')):
            response['Content-Type'] = 'application/pdf'
        if not inline:
            log_activity(request.user, 'downloaded', 'Files', object_type='ProjectFile', object_id=file_obj.id, object_repr=file_obj.name, request=request)
        return response
    except Exception as e:
        messages.error(request, f'Could not download file: {str(e)}')
        return redirect('files:list')


@login_required
def file_delete_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if not (request.user.is_lead_or_above or file_obj.uploaded_by == request.user):
        messages.error(request, 'Permission denied. You can only delete files you uploaded.')
        return redirect('files:list')
    if file_obj.is_deleted:
        # Permanent delete
        file_obj.delete()
        messages.success(request, f'File "{file_obj.name}" permanently deleted.')
    else:
        file_obj.is_deleted = True
        file_obj.deleted_at = timezone.now()
        file_obj.save()
        log_activity(request.user, 'deleted', 'Files', object_type='ProjectFile', object_id=file_obj.id, object_repr=file_obj.name, request=request)
        messages.success(request, f'File "{file_obj.name}" moved to trash.')

    return redirect('files:list')


@login_required
def file_restore_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if not (request.user.is_lead_or_above or file_obj.uploaded_by == request.user):
        messages.error(request, 'Permission denied. You can only restore files you uploaded.')
        return redirect('files:list')
    file_obj.is_deleted = False
    file_obj.deleted_at = None
    file_obj.save()
    log_activity(request.user, 'updated', 'Files', object_type='ProjectFile', object_id=file_obj.id, object_repr=f'Restored {file_obj.name}', request=request)
    messages.success(request, f'File "{file_obj.name}" restored successfully!')
    return redirect('files:list')


@login_required
def file_rename_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if not (request.user.is_lead_or_above or file_obj.uploaded_by == request.user):
        messages.error(request, 'Permission denied. You can only rename files you uploaded.')
        return redirect('files:list')
    if request.method == 'POST':
        new_name = request.POST.get('new_name', '').strip()
        if new_name:
            file_obj.name = new_name
            file_obj.save()
            log_activity(request.user, 'updated', 'Files', object_type='ProjectFile', object_id=file_obj.id, object_repr=f'Renamed to {new_name}', request=request)
            messages.success(request, f'File renamed to "{new_name}".')
        else:
            messages.error(request, 'File name cannot be empty.')
    return redirect('files:list')


@login_required
def file_share_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if not (request.user.is_lead_or_above or file_obj.uploaded_by == request.user):
        messages.error(request, 'Permission denied. You can only share files you uploaded or manage.')
        return redirect('files:list')
    if request.method == 'POST':
        user_ids = request.POST.getlist('users')
        if user_ids:
            for uid in user_ids:
                if uid.isdigit():
                    u = User.objects.filter(id=int(uid)).first()
                    if u and u != request.user:
                        FileShare.objects.get_or_create(
                            file=file_obj,
                            shared_with=u,
                            defaults={'shared_by': request.user, 'can_download': True}
                        )
            log_activity(request.user, 'shared', 'Files', object_type='ProjectFile', object_id=file_obj.id, object_repr=f'Shared {file_obj.name}', request=request)
            messages.success(request, f'File "{file_obj.name}" shared successfully!')
        else:
            messages.error(request, 'Please select members to share with.')
    return redirect('files:list')


@login_required
def file_submit_for_review_view(request, pk):
    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if request.method == 'POST':
        project_id = request.POST.get('project') or ''
        if project_id.isdigit():
            project = Project.objects.filter(id=int(project_id)).first()
            if project:
                file_obj.project = project

        reviewer_id = request.POST.get('assigned_reviewer') or ''
        reviewer = User.objects.filter(id=int(reviewer_id)).first() if reviewer_id.isdigit() else None
        if not reviewer and file_obj.project:
            reviewer = file_obj.project.manager or file_obj.project.created_by
        if not reviewer:
            reviewer = _available_reviewers_qs(request.user).first()

        file_obj.submission_status = 'submitted_for_review'
        file_obj.assigned_reviewer = reviewer
        file_obj.save()

        if reviewer and reviewer != request.user:
            FileShare.objects.get_or_create(
                file=file_obj,
                shared_with=reviewer,
                defaults={'shared_by': request.user, 'can_download': True},
            )
            Notification.objects.create(
                recipient=reviewer,
                actor=request.user,
                notification_type='file_shared',
                title='File Sent for Teacher Review',
                message=(
                    f'{request.user.get_full_name() or request.user.email} sent "{file_obj.name}"'
                    f'{" (" + file_obj.project.name + ")" if file_obj.project else ""} for review.'
                ),
                url='/files/?type=pending_review',
            )
        log_activity(
            request.user, 'updated', 'Files',
            object_type='ProjectFile', object_id=file_obj.id,
            object_repr=f'Submitted {file_obj.name} for review', request=request,
        )
        messages.success(request, f'"{file_obj.name}" has been sent to teacher for review.')
    next_url = request.POST.get('next')
    return redirect(next_url or 'files:list')


@login_required
def file_review_view(request, pk):
    if not request.user.is_lead_or_above:
        messages.error(request, 'Permission denied. Only teachers, professors, or administrators can review student files.')
        return redirect('files:list')

    file_obj = get_object_or_404(_accessible_files_qs(request.user), pk=pk)
    if request.method == 'POST':
        decision = request.POST.get('decision', '').strip()
        notes = request.POST.get('review_notes', '').strip()
        if decision not in ('approved', 'changes_requested', 'rejected'):
            messages.error(request, 'Please choose a valid review decision.')
            return redirect(request.POST.get('next') or 'files:list')

        file_obj.submission_status = decision
        file_obj.review_notes = notes
        file_obj.reviewed_by = request.user
        file_obj.reviewed_at = timezone.now()
        file_obj.save()

        if file_obj.uploaded_by and file_obj.uploaded_by != request.user:
            decision_label = dict(ProjectFile.SUBMISSION_STATUS_CHOICES).get(decision, decision)
            Notification.objects.create(
                recipient=file_obj.uploaded_by,
                actor=request.user,
                notification_type='file_shared',
                title=f'File Review: {decision_label}',
                message=(
                    f'{request.user.get_full_name() or request.user.email} marked "{file_obj.name}" as {decision_label}.'
                    f'{" Note: " + notes if notes else ""}'
                ),
                url='/files/?type=my_submissions',
            )

        log_activity(
            request.user, 'updated', 'Files',
            object_type='ProjectFile', object_id=file_obj.id,
            object_repr=f'Reviewed {file_obj.name}: {decision}', request=request,
        )
        messages.success(request, f'Review saved for "{file_obj.name}".')
    next_url = request.POST.get('next')
    return redirect(next_url or 'files:list')
