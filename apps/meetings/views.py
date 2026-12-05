import secrets
from datetime import timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.utils import timezone

from django.db.models import Q
from django.utils.dateparse import parse_datetime
from apps.meetings.models import Meeting, MeetingParticipant
from apps.meetings.forms import MeetingForm
from apps.users.models import User
from apps.notifications.models import Notification
from apps.audit.middleware import log_activity


@login_required
def meeting_list_view(request):
    user = request.user
    now = timezone.now()
    today = now.date()

    status_filter = request.GET.get('status', '').strip().lower()

    # Base counts (students see meetings they are invited to or host)
    if user.is_student:
        all_meetings = Meeting.objects.filter(Q(participants=user) | Q(host=user)).distinct()
    else:
        all_meetings = Meeting.objects.all()
    total_meetings = all_meetings.count()
    scheduled_meetings = all_meetings.filter(status='scheduled').count()
    ongoing_meetings = all_meetings.filter(status='ongoing').count()
    completed_meetings = all_meetings.filter(status='completed').count()

    # Determine main section queryset & title dynamically based on filter
    if status_filter == 'completed':
        main_qs = all_meetings.filter(status='completed').order_by('-scheduled_start')
        section_title = "Completed Meetings"
    elif status_filter == 'scheduled':
        main_qs = all_meetings.filter(status='scheduled').order_by('scheduled_start')
        section_title = "Scheduled Meetings"
    elif status_filter == 'ongoing':
        main_qs = all_meetings.filter(status='ongoing').order_by('scheduled_start')
        section_title = "Ongoing Meetings"
    elif status_filter == 'all':
        main_qs = all_meetings.order_by('-scheduled_start')
        section_title = "All Meetings"
    else:
        # Default view: shows only active upcoming meetings (ongoing + scheduled)
        main_qs = all_meetings.filter(status__in=['ongoing', 'scheduled']).order_by('-status', 'scheduled_start')
        section_title = "Upcoming Meetings"

    # Recent (Completed) meetings for the bottom history widget
    recent_qs = all_meetings.filter(status='completed').order_by('-scheduled_start')[:10]

    # Format meetings for display
    main_list = []
    bg_colors = [
        {'bg': '#e0f2fe', 'color': '#0284c7', 'icon': 'ri-video-line'},
        {'bg': '#fee2e2', 'color': '#ef4444', 'icon': 'ri-video-line'},
        {'bg': '#fef3c7', 'color': '#d97706', 'icon': 'ri-video-line'},
        {'bg': '#dcfce7', 'color': '#16a34a', 'icon': 'ri-video-line'},
        {'bg': '#f3e8ff', 'color': '#9333ea', 'icon': 'ri-team-line'},
    ]

    for idx, m in enumerate(main_qs):
        start_dt = m.scheduled_start
        end_dt = m.scheduled_end or (start_dt + timedelta(hours=1))

        if start_dt.date() == today:
            day_str = "Today"
        elif start_dt.date() == today + timedelta(days=1):
            day_str = "Tomorrow"
        elif start_dt.date() == today - timedelta(days=1):
            day_str = "Yesterday"
        else:
            day_str = start_dt.strftime("%d %b %Y")

        time_str = f"{day_str}, {start_dt.strftime('%I:%M %p')} - {end_dt.strftime('%I:%M %p')}"
        p_count = m.participants.count() or 1

        is_ongoing = (m.status == 'ongoing')
        is_completed = (m.status == 'completed')
        is_scheduled = (m.status == 'scheduled')

        within_time_window = is_ongoing or (is_scheduled and start_dt <= now <= end_dt)
        can_join = (not is_completed and m.status != 'cancelled') and (user.is_lead_or_above or within_time_window)
        if is_completed:
            join_hint = 'Ended'
        elif not can_join:
            local_start = timezone.localtime(start_dt).strftime('%I:%M %p')
            join_hint = f'Opens at {local_start}'
        else:
            join_hint = 'Join'

        main_list.append({
            'meeting': m,
            'title': m.title,
            'time_str': time_str,
            'p_count': p_count,
            'status': m.status,
            'is_ongoing': is_ongoing,
            'is_completed': is_completed,
            'is_scheduled': is_scheduled,
            'can_join': can_join,
            'join_hint': join_hint,
            'style': bg_colors[idx % len(bg_colors)]
        })

    # Format recent completed meetings
    recent_list = []
    for idx, m in enumerate(recent_qs):
        start_dt = m.scheduled_start
        end_dt = m.scheduled_end or (start_dt + timedelta(hours=1))
        time_str = f"{start_dt.strftime('%d %b %Y')}, {start_dt.strftime('%I:%M %p')} - {end_dt.strftime('%I:%M %p')}"
        p_count = m.participants.count() or 1

        recent_list.append({
            'meeting': m,
            'title': m.title,
            'time_str': time_str,
            'attendees': p_count,
            'style': bg_colors[idx % len(bg_colors)]
        })

    # Participants list (real active users)
    all_users = User.objects.filter(is_active=True).select_related('role', 'department')
    participants_data = []
    for u in all_users:
        is_current_user = (u.id == user.id)
        role_label = "You (Admin)" if (is_current_user and user.is_superuser) else ("You" if is_current_user else "Online")
        participants_data.append({
            'user': u,
            'name': u.get_full_name() or u.email.split('@')[0],
            'avatar_url': u.profile_picture.url if getattr(u, 'profile_picture', None) else None,
            'role_label': role_label,
            'is_muted': False,
            'is_video': True,
        })

    form = MeetingForm()
    selectable_users = all_users.exclude(id=user.id).order_by('first_name', 'last_name')

    context = {
        'total_meetings': total_meetings,
        'scheduled_meetings': scheduled_meetings,
        'ongoing_meetings': ongoing_meetings,
        'completed_meetings': completed_meetings,
        'status_filter': status_filter,
        'section_title': section_title,
        'main_list': main_list,
        'recent_list': recent_list,
        'participants_data': participants_data,
        'form': form,
        'users': selectable_users,
        'can_manage_meetings': user.is_lead_or_above,
    }
    return render(request, 'meetings/meeting_list.html', context)


@login_required
def instant_meeting_view(request):
    """Instantly generates a new video meeting room, adds selected members, notifies them, and joins."""
    if not request.user.is_lead_or_above:
        messages.error(request, 'Permission denied. Only teachers, professors, and team leads can appoint or start meetings.')
        return redirect('meetings:list')

    meeting_id = f"TW-{secrets.token_hex(3).upper()}"
    custom_title = request.POST.get('title', '').strip() if request.method == 'POST' else ''
    title = custom_title or f"Instant Meeting - {request.user.get_full_name() or 'Team'}"
    participant_ids = request.POST.getlist('participants') if request.method == 'POST' else request.GET.getlist('participants')

    now = timezone.now()
    meeting = Meeting.objects.create(
        title=title,
        description="Instant live video conference meeting.",
        host=request.user,
        scheduled_start=now,
        scheduled_end=now + timedelta(hours=1),
        actual_start=now,
        status='ongoing',
        meeting_id=meeting_id,
        meeting_link=f"/meetings/room/{meeting_id}/",
        allow_screen_sharing=True,
        allow_recording=True,
        allow_chat=True,
    )

    host_mp, _ = MeetingParticipant.objects.get_or_create(meeting=meeting, user=request.user)
    host_mp.joined_at = now
    host_mp.save(update_fields=['joined_at'])

    invited_count = 0
    for uid in participant_ids:
        if str(uid).isdigit():
            u = User.objects.filter(id=int(uid), is_active=True).first()
            if u and u != request.user:
                MeetingParticipant.objects.get_or_create(meeting=meeting, user=u)
                invited_count += 1
                Notification.objects.create(
                    recipient=u,
                    actor=request.user,
                    notification_type='meeting_invite',
                    title='Incoming Video Call',
                    message=f'{request.user.get_full_name() or request.user.email} started an instant video meeting "{meeting.title}". Join now!',
                    url=f'/meetings/room/{meeting_id}/',
                    related_object_type='Meeting',
                    related_object_id=meeting.id,
                )

    log_activity(request.user, 'started', 'Meetings', object_type='Meeting', object_id=meeting.id, object_repr=meeting.title, request=request)
    if invited_count > 0:
        messages.success(request, f'Instant meeting created ({meeting_id}) and {invited_count} member(s) notified!')
    else:
        messages.success(request, f'Instant meeting created! Joined room: {meeting_id}')

    return redirect('meetings:room', meeting_id=meeting_id)


@login_required
def meeting_create_view(request):
    if not request.user.is_lead_or_above:
        messages.error(request, 'Permission denied. Only teachers, professors, and team leads can schedule meetings.')
        return redirect('meetings:list')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        scheduled_start_raw = request.POST.get('scheduled_start', '').strip()
        scheduled_end_raw = request.POST.get('scheduled_end', '').strip()
        duration_raw = request.POST.get('duration_minutes', '60').strip()
        participant_ids = request.POST.getlist('participants')

        start_dt = parse_datetime(scheduled_start_raw) if scheduled_start_raw else None
        if start_dt and timezone.is_naive(start_dt):
            start_dt = timezone.make_aware(start_dt, timezone.get_current_timezone())

        end_dt = parse_datetime(scheduled_end_raw) if scheduled_end_raw else None
        if end_dt and timezone.is_naive(end_dt):
            end_dt = timezone.make_aware(end_dt, timezone.get_current_timezone())
        if start_dt and not end_dt:
            try:
                dur_mins = max(15, int(duration_raw))
            except (ValueError, TypeError):
                dur_mins = 60
            end_dt = start_dt + timedelta(minutes=dur_mins)

        if title and start_dt:
            meeting_id = f"TW-{secrets.token_hex(3).upper()}"
            meeting = Meeting.objects.create(
                title=title,
                description=description,
                host=request.user,
                scheduled_start=start_dt,
                scheduled_end=end_dt,
                status='scheduled',
                meeting_id=meeting_id,
                meeting_link=f"/meetings/room/{meeting_id}/",
                allow_screen_sharing=True,
                allow_recording=True,
                allow_chat=True,
            )

            # Add host as participant
            MeetingParticipant.objects.get_or_create(meeting=meeting, user=request.user)

            # Add selected participants and notify them
            for uid in participant_ids:
                if str(uid).isdigit():
                    u = User.objects.filter(id=int(uid)).first()
                    if u:
                        MeetingParticipant.objects.get_or_create(meeting=meeting, user=u)
                        if u != request.user:
                            Notification.objects.create(
                                recipient=u,
                                actor=request.user,
                                notification_type='meeting_invite',
                                title='Meeting Scheduled',
                                message=f'{request.user.get_full_name() or request.user.email} scheduled "{meeting.title}" on {timezone.localtime(start_dt).strftime("%d %b %Y, %I:%M %p")}.',
                                url=f'/meetings/room/{meeting_id}/',
                            )

            log_activity(request.user, 'scheduled', 'Meetings', object_type='Meeting', object_id=meeting.id, object_repr=meeting.title, request=request)
            messages.success(request, f'Meeting "{meeting.title}" scheduled successfully!')
            return redirect('meetings:list')
        else:
            messages.error(request, 'Please provide a valid title and date/time for the meeting.')

    return redirect('meetings:list')


@login_required
def update_meeting_settings_view(request):
    """AJAX handler for toggling video meeting settings."""
    if request.method == 'POST':
        setting_name = request.POST.get('setting')
        is_enabled = request.POST.get('value') == 'true'
        return JsonResponse({'status': 'success', 'setting': setting_name, 'enabled': is_enabled})
    return JsonResponse({'status': 'error', 'message': 'Invalid request method.'}, status=400)


@login_required
def meeting_room_view(request, meeting_id):
    meeting = get_object_or_404(Meeting, meeting_id=meeting_id)
    now = timezone.now()
    end_dt = meeting.scheduled_end or (meeting.scheduled_start + timedelta(hours=1))
    is_within_window = (meeting.status == 'ongoing') or (meeting.status == 'scheduled' and meeting.scheduled_start <= now <= end_dt)

    if not request.user.is_lead_or_above:
        if meeting.status in ('completed', 'cancelled') or not is_within_window:
            start_label = timezone.localtime(meeting.scheduled_start).strftime('%d %b %Y, %I:%M %p')
            end_label = timezone.localtime(end_dt).strftime('%I:%M %p')
            messages.error(request, f'You can only join this meeting during its scheduled time ({start_label} - {end_label}).')
            return redirect('meetings:list')

        if meeting.participants.exists() and request.user not in meeting.participants.all() and meeting.host != request.user:
            messages.error(request, 'You are not listed as a participant for this meeting.')
            return redirect('meetings:list')

    mp, _ = MeetingParticipant.objects.get_or_create(meeting=meeting, user=request.user)
    if mp.joined_at is None:
        mp.joined_at = now
        mp.save(update_fields=['joined_at'])
    participants = meeting.meetingparticipant_set.select_related('user').all()

    return render(request, 'meetings/meeting_room.html', {
        'meeting': meeting,
        'participants': participants,
    })


@login_required
def active_meeting_invite_api(request):
    """Returns the latest active instant/ongoing video call inviting the current user."""
    now = timezone.now()
    cutoff = now - timedelta(hours=2)
    dismissed_ids = set(request.session.get('dismissed_meeting_popups', []))

    ongoing_qs = (
        Meeting.objects.filter(
            status='ongoing',
            participants=request.user,
            scheduled_start__gte=cutoff,
        )
        .exclude(host=request.user)
        .select_related('host')
        .order_by('-created_at')
    )

    for m in ongoing_qs:
        if m.meeting_id in dismissed_ids:
            continue
        mp = MeetingParticipant.objects.filter(meeting=m, user=request.user).first()
        if mp and mp.joined_at is not None:
            continue
        return JsonResponse({
            'has_invite': True,
            'meeting_id': m.meeting_id,
            'title': m.title,
            'host_name': m.host.get_full_name() or m.host.email,
            'host_initials': m.host.get_initials(),
            'room_url': f'/meetings/room/{m.meeting_id}/',
        })

    return JsonResponse({'has_invite': False})


@login_required
def dismiss_meeting_invite_api(request, meeting_id):
    if request.method == 'POST':
        dismissed = list(request.session.get('dismissed_meeting_popups', []))
        if meeting_id not in dismissed:
            dismissed.append(meeting_id)
            request.session['dismissed_meeting_popups'] = dismissed[-20:]
        return JsonResponse({'success': True})
    return JsonResponse({'success': False}, status=405)
