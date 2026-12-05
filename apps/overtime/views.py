from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from apps.overtime.models import OvertimeRequest
from apps.overtime.forms import OvertimeRequestForm
from apps.projects.models import Project
from apps.departments.models import Department
from apps.audit.middleware import log_activity


def _is_faculty(user):
    return user.designation in ('teacher', 'professor', 'assistant_professor')


@login_required
def overtime_list_view(request):
    user = request.user
    if not _is_faculty(user):
        messages.error(request, 'Overtime management is only accessible to teachers and professors.')
        return redirect('core:dashboard')

    is_approver = _is_faculty(user)

    if is_approver:
        base_qs = OvertimeRequest.objects.select_related('employee', 'department', 'project').all()
    else:
        base_qs = OvertimeRequest.objects.filter(employee=user).select_related('employee', 'department', 'project')

    requests_list = base_qs
    status_filter = request.GET.get('status', '').strip().lower()
    if status_filter in ('pending', 'approved', 'rejected'):
        requests_list = requests_list.filter(status=status_filter)

    total_count = base_qs.count()
    approved_count = base_qs.filter(status='approved').count()
    pending_count = base_qs.filter(status='pending').count()
    rejected_count = base_qs.filter(status='rejected').count()

    total_hours = sum(float(r.requested_hours or 0) for r in base_qs)
    approved_hours = sum(float(r.approved_hours or r.requested_hours or 0) for r in base_qs.filter(status='approved'))
    pending_hours = sum(float(r.requested_hours or 0) for r in base_qs.filter(status='pending'))
    rejected_hours = sum(float(r.requested_hours or 0) for r in base_qs.filter(status='rejected'))

    form = OvertimeRequestForm()
    projects = Project.objects.all().order_by('name')
    departments = Department.objects.all().order_by('name')

    context = {
        'requests': requests_list.order_by('-created_at'),
        'recent_requests': base_qs.order_by('-created_at')[:5],
        'form': form,
        'projects': projects,
        'departments': departments,
        'is_approver': is_approver,
        'status_filter': status_filter,
        'total_count': total_count,
        'approved_count': approved_count,
        'pending_count': pending_count,
        'rejected_count': rejected_count,
        'total_hours': round(total_hours, 1),
        'approved_hours': round(approved_hours, 1),
        'pending_hours': round(pending_hours, 1),
        'rejected_hours': round(rejected_hours, 1),
    }
    return render(request, 'overtime/overtime_list.html', context)


@login_required
def overtime_create_view(request):
    if not _is_faculty(request.user):
        messages.error(request, 'Overtime requests are only accessible to teachers and professors.')
        return redirect('core:dashboard')

    if request.method == 'POST':
        form = OvertimeRequestForm(request.POST)
        if form.is_valid():
            req = form.save(commit=False)
            req.employee = request.user
            req.status = 'pending'
            req.save()
            log_activity(request.user, 'created', 'Overtime', object_type='OvertimeRequest', object_id=req.id, object_repr=f'{req.requested_hours}h on {req.start_date}', request=request)
            messages.success(request, 'Overtime request submitted for approval.')
        else:
            messages.error(request, 'Please fill in all required overtime fields.')
    return redirect('overtime:list')


@login_required
def overtime_decision_view(request, pk, decision):
    if not _is_faculty(request.user):
        messages.error(request, 'Permission denied. Only teachers and professors can review overtime requests.')
        return redirect('core:dashboard')

    req = get_object_or_404(OvertimeRequest, pk=pk)
    if decision in ['approve', 'reject']:
        req.status = 'approved' if decision == 'approve' else 'rejected'
        if req.status == 'approved':
            req.approved_hours = req.requested_hours
        req.reviewed_by = request.user
        req.reviewed_at = timezone.now()
        req.save()

        log_activity(request.user, req.status, 'Overtime', object_type='OvertimeRequest', object_id=req.id, object_repr=f'Overtime {req.status}', request=request)
        messages.success(request, f'Overtime request {req.status}.')

    return redirect('overtime:list')
