from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from datetime import timedelta, date
import io
from PIL import Image
from apps.users.models import User, Role
from apps.tasks.models import Task
from apps.meetings.models import Meeting, MeetingParticipant
from apps.messaging.models import Conversation, ConversationMember, MessageAttachment
from apps.notifications.models import Notification
from apps.projects.models import Project
from apps.files.models import ProjectFile
from apps.departments.models import Department
from apps.overtime.models import OvertimeRequest
from apps.calendar_app.models import CalendarEvent
import json


class AccountAuthFlowTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.role_emp, _ = Role.objects.get_or_create(name='Employee')

    def test_login_page_shows_login_and_signup_options(self):
        response = self.client.get(reverse('accounts:login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Welcome Back')
        self.assertContains(response, reverse('accounts:signup'))
        self.assertContains(response, 'Sign Up')

    def test_existing_user_can_login_case_insensitively(self):
        User.objects.create_user(
            email='existing.user@taskwave.io',
            password='ExistingPassword123!',
            first_name='Existing',
            last_name='User',
            role=self.role_emp,
            account_status='active',
        )
        response = self.client.post(
            reverse('accounts:login'),
            data={'email': 'Existing.User@TaskWave.io', 'password': 'ExistingPassword123!'},
        )
        self.assertRedirects(response, reverse('core:dashboard'))

    def test_signup_page_renders_role_and_qualification_fields(self):
        response = self.client.get(reverse('accounts:signup'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Create Account')
        self.assertContains(response, reverse('accounts:login'))
        self.assertContains(response, 'Student')
        self.assertContains(response, 'Teacher')
        self.assertContains(response, 'Professor')
        self.assertContains(response, 'Qualification')

    def test_signup_creates_user_logs_in_and_redirects_to_home(self):
        payload = {
            'first_name': 'Aisha',
            'last_name': 'Verma',
            'email': 'aisha.verma@university.edu',
            'designation': 'professor',
            'qualification': 'doctorate',
            'specialization': 'Artificial Intelligence',
            'institution': 'National Institute of Technology',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        }
        response = self.client.post(reverse('accounts:signup'), data=payload)
        self.assertRedirects(response, reverse('core:dashboard'))

        user = User.objects.get(email='aisha.verma@university.edu')
        self.assertEqual(user.designation, 'professor')
        self.assertEqual(user.qualification, 'doctorate')
        self.assertEqual(user.specialization, 'Artificial Intelligence')
        self.assertEqual(user.institution, 'National Institute of Technology')
        self.assertEqual(user.account_status, 'active')
        self.assertTrue(user.is_active)
        self.assertEqual(user.role.name, 'Team Lead')
        self.assertTrue(user.is_lead_or_above)

        home_resp = self.client.get(reverse('core:dashboard'))
        self.assertEqual(home_resp.status_code, 200)
        self.assertContains(home_resp, 'Welcome back, Aisha!')

    def test_signup_rejects_duplicate_email(self):
        User.objects.create_user(
            email='existing@taskwave.io',
            password='ExistingPassword123!',
            first_name='Existing',
            last_name='User',
            account_status='active',
        )
        payload = {
            'first_name': 'New',
            'last_name': 'User',
            'email': 'existing@taskwave.io',
            'designation': 'student',
            'qualification': 'bachelors',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        }
        response = self.client.post(reverse('accounts:signup'), data=payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'already registered')

    def test_signup_rejects_mismatched_passwords(self):
        payload = {
            'first_name': 'Rohan',
            'last_name': 'Das',
            'email': 'rohan@college.edu',
            'designation': 'student',
            'qualification': 'bachelors',
            'password': 'StrongPassword123!',
            'confirm_password': 'DifferentPassword123!',
        }
        response = self.client.post(reverse('accounts:signup'), data=payload)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Passwords do not match.')
        self.assertFalse(User.objects.filter(email='rohan@college.edu').exists())


class TaskWaveRoleAndModuleTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.role_emp, _ = Role.objects.get_or_create(name='Employee')
        self.role_lead, _ = Role.objects.get_or_create(name='Team Lead')

        self.teacher = User.objects.create_user(
            email='prof.mehta@uni.edu',
            password='Password123!',
            first_name='Mehta',
            last_name='Sir',
            designation='professor',
            qualification='doctorate',
            specialization='CS',
            institution='Tech University',
            role=self.role_lead,
            account_status='active',
        )
        self.student = User.objects.create_user(
            email='student.ria@uni.edu',
            password='Password123!',
            first_name='Ria',
            last_name='Sen',
            designation='student',
            qualification='bachelors',
            specialization='CS',
            institution='Tech University',
            role=self.role_emp,
            account_status='active',
        )

    def test_files_page_and_poppins_font(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('files:list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Poppins')
        self.assertContains(resp, 'File Management')

    def test_profile_page_and_completion_to_100(self):
        self.client.force_login(self.student)
        resp = self.client.get(reverse('users:profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Ria Sen')
        self.assertContains(resp, 'Profile Completion')

        # Upload minimal valid PNG + fill remaining fields to reach 100%
        img_io = io.BytesIO()
        Image.new('RGB', (10, 10), color='orange').save(img_io, format='PNG')
        img_io.seek(0)
        avatar = SimpleUploadedFile('avatar.png', img_io.read(), content_type='image/png')

        post_resp = self.client.post(reverse('users:profile'), data={
            'first_name': 'TamperedName',
            'phone': '+91 9876543210',
            'date_of_birth': '2003-05-10',
            'designation': 'professor',
            'qualification': 'doctorate',
            'specialization': 'Hack',
            'institution': 'Fake University',
            'address': '12 Campus Road',
            'skills': 'Python, SQL',
            'bio': 'Undergraduate CS student.',
            'profile_picture': avatar,
        })
        self.assertRedirects(post_resp, reverse('users:profile'))
        self.student.refresh_from_db()
        # Locked registration fields must not be editable from profile
        self.assertEqual(self.student.first_name, 'Ria')
        self.assertEqual(self.student.designation, 'student')
        self.assertEqual(self.student.institution, 'Tech University')
        self.assertFalse(self.student.is_lead_or_above)

        after_resp = self.client.get(reverse('users:profile'))
        self.assertEqual(after_resp.status_code, 200)
        self.assertContains(after_resp, '100% Complete')
        self.assertContains(after_resp, 'Locked')

    def test_teacher_signup_and_task_assignment_vs_student_restriction(self):
        # Teacher signup grants Team Lead / is_lead_or_above
        signup_resp = self.client.post(reverse('accounts:signup'), data={
            'first_name': 'Ananya',
            'last_name': 'Roy',
            'email': 'ananya.roy@school.edu',
            'designation': 'teacher',
            'qualification': 'masters',
            'specialization': 'Physics',
            'institution': 'City High',
            'password': 'StrongPassword123!',
            'confirm_password': 'StrongPassword123!',
        })
        self.assertRedirects(signup_resp, reverse('core:dashboard'))
        new_teacher = User.objects.get(email='ananya.roy@school.edu')
        self.assertTrue(new_teacher.is_lead_or_above)

        # Teacher can create and assign a task to student
        create_resp = self.client.post(reverse('tasks:task_create'), data={
            'title': 'Lab Assignment 1',
            'description': 'Complete wave optics exercises.',
            'status': 'assigned',
            'priority': 'high',
            'visibility': 'project_members',
            'assignees': [self.student.id],
        })
        task = Task.objects.get(title='Lab Assignment 1')
        self.assertRedirects(create_resp, reverse('tasks:task_detail', args=[task.id]))
        self.assertIn(self.student, task.assignees.all())

        # Unassigned task should not be accessible to student
        other_task = Task.objects.create(title='Faculty Only Task', created_by=self.teacher, status='assigned')
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse('tasks:task_create')).status_code, 302)
        self.assertEqual(self.client.get(reverse('tasks:task_detail', args=[other_task.id])).status_code, 302)
        self.assertEqual(self.client.get(reverse('tasks:task_detail', args=[task.id])).status_code, 200)

    def test_meetings_messaging_notifications_privileges_and_time_window(self):
        # Teacher can schedule a future meeting (not yet open for student)
        self.client.force_login(self.teacher)
        future_start = (timezone.now() + timedelta(hours=3)).strftime('%Y-%m-%dT%H:%M')
        self.client.post(reverse('meetings:create'), data={
            'title': 'Future Class Sync',
            'scheduled_start': future_start,
            'duration_minutes': '60',
            'participants': [self.student.id],
        })
        future_meeting = Meeting.objects.get(title='Future Class Sync')

        # Active ongoing meeting
        live_meeting = Meeting.objects.create(
            title='Live Lab Session',
            host=self.teacher,
            scheduled_start=timezone.now() - timedelta(minutes=10),
            scheduled_end=timezone.now() + timedelta(minutes=50),
            status='ongoing',
            meeting_id='TW-LIVE01',
        )
        MeetingParticipant.objects.create(meeting=live_meeting, user=self.student)

        # Teacher can send notification & create conversation/message
        notif_resp = self.client.post(reverse('notifications:send'), data={
            'recipient_scope': 'selected',
            'recipients': [self.student.id],
            'notification_type': 'system',
            'title': 'Exam Notice',
            'message': 'Submit labs by Friday.',
        })
        self.assertRedirects(notif_resp, reverse('notifications:list'))
        self.assertTrue(Notification.objects.filter(recipient=self.student, title='Exam Notice').exists())

        convo_resp = self.client.post(reverse('messaging:create_conversation'), data={
            'type': 'group',
            'name': 'CS101 Group',
            'members': [self.student.id],
        })
        convo = Conversation.objects.get(name='CS101 Group')
        self.assertEqual(convo_resp.status_code, 302)
        send_msg_resp = self.client.post(reverse('messaging:send_message', args=[convo.id]), data={'content': 'Hello class!'})
        self.assertEqual(send_msg_resp.status_code, 200)

        # Student checks:
        self.client.force_login(self.student)
        # 1) Meetings page loads and contains camera permission prompt
        meetings_resp = self.client.get(reverse('meetings:list'))
        self.assertEqual(meetings_resp.status_code, 200)
        self.assertContains(meetings_resp, 'getUserMedia')
        # 2) Student cannot create or start meetings
        self.assertEqual(self.client.get(reverse('meetings:instant')).status_code, 302)
        self.assertFalse(Meeting.objects.filter(host=self.student).exists())
        # 3) Student cannot join future meeting outside time window, CAN join live meeting
        self.assertEqual(self.client.get(reverse('meetings:room', args=[future_meeting.meeting_id])).status_code, 302)
        self.assertEqual(self.client.get(reverse('meetings:room', args=[live_meeting.meeting_id])).status_code, 200)
        # 4) Student CAN reply and upload files/PPTs in conversations they belong to, but still cannot broadcast notifications
        inbox_resp = self.client.get(reverse('messaging:inbox'))
        self.assertEqual(inbox_resp.status_code, 200)
        self.assertContains(inbox_resp, 'id="chatMessageForm"')
        ppt_file = SimpleUploadedFile('project_slides.pptx', b'PK\x03\x04dummy-pptx-bytes', content_type='application/vnd.openxmlformats-officedocument.presentationml.presentation')
        student_reply_resp = self.client.post(
            reverse('messaging:send_message', args=[convo.id]),
            data={'content': 'Here is my presentation PPT', 'attachment': ppt_file},
        )
        self.assertEqual(student_reply_resp.status_code, 200)
        reply_json = student_reply_resp.json()
        self.assertTrue(reply_json.get('success'))
        self.assertIsNotNone(reply_json.get('attachment'))
        self.assertEqual(reply_json['attachment']['type'], 'pptx')
        self.assertTrue(MessageAttachment.objects.filter(original_filename='project_slides.pptx', file_type='pptx').exists())
        self.client.post(reverse('notifications:send'), data={
            'recipient_scope': 'all_members',
            'title': 'Blocked',
            'message': 'Should fail',
        })
        self.assertFalse(Notification.objects.filter(title='Blocked').exists())

    def test_wrong_credentials_and_signup_get_logs_out_session(self):
        # Wrong credentials should render inline error on login page (200), not an error page
        bad_resp = self.client.post(reverse('accounts:login'), data={
            'email': self.student.email,
            'password': 'CompletelyWrongPassword!',
        })
        self.assertEqual(bad_resp.status_code, 200)
        self.assertContains(bad_resp, 'Wrong credentials')

        # Clicking top Sign Up while authenticated must clear stale session and render signup page
        self.client.force_login(self.student)
        signup_get = self.client.get(reverse('accounts:signup'))
        self.assertEqual(signup_get.status_code, 200)
        self.assertContains(signup_get, 'Create Account')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_student_overtime_hidden_and_blocked(self):
        self.client.force_login(self.student)
        dash = self.client.get(reverse('core:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertNotContains(dash, reverse('overtime:list'))
        self.assertEqual(self.client.get(reverse('overtime:list')).status_code, 302)
        self.assertEqual(self.client.get(reverse('overtime:request')).status_code, 302)

        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(reverse('overtime:list')).status_code, 200)

    def test_members_visibility_by_role_college_and_admin_crud(self):
        role_admin, _ = Role.objects.get_or_create(name='Administrator')
        admin_user = User.objects.create_user(
            email='sysadmin@taskwave.io',
            password='Password123!',
            first_name='Sys',
            last_name='Admin',
            role=role_admin,
            designation='admin',
            institution='Central HQ',
            account_status='active',
            is_staff=True,
            is_superuser=True,
        )
        other_college_student = User.objects.create_user(
            email='other.student@othercollege.edu',
            password='Password123!',
            first_name='Kiran',
            last_name='Patel',
            role=self.role_emp,
            designation='student',
            institution='Other College',
            account_status='active',
        )

        # Student sees students of own college only (not professor or other college)
        self.client.force_login(self.student)
        s_resp = self.client.get(reverse('users:member_list'))
        self.assertEqual(s_resp.status_code, 200)
        self.assertContains(s_resp, 'Ria Sen')
        self.assertNotContains(s_resp, 'Mehta Sir')
        self.assertNotContains(s_resp, 'Kiran Patel')
        self.assertNotContains(s_resp, 'Add Member')

        # Professor sees Tech University members only, not Other College
        self.client.force_login(self.teacher)
        t_resp = self.client.get(reverse('users:member_list'))
        self.assertEqual(t_resp.status_code, 200)
        self.assertContains(t_resp, 'Mehta Sir')
        self.assertContains(t_resp, 'Ria Sen')
        self.assertNotContains(t_resp, 'Kiran Patel')

        # Admin sees everyone and can create & delete users
        self.client.force_login(admin_user)
        a_resp = self.client.get(reverse('users:member_list'))
        self.assertContains(a_resp, 'Kiran Patel')
        self.assertContains(a_resp, 'Add Member')

        create_user_resp = self.client.post(reverse('users:member_create'), data={
            'first_name': 'Temp',
            'last_name': 'Learner',
            'email': 'temp.learner@othercollege.edu',
            'designation': 'student',
            'qualification': 'bachelors',
            'institution': 'Other College',
            'role': self.role_emp.id,
            'account_status': 'active',
            'initial_password': 'TempPassword123!',
        })
        self.assertRedirects(create_user_resp, reverse('users:member_list'))
        temp_user = User.objects.get(email='temp.learner@othercollege.edu')

        del_resp = self.client.post(reverse('users:member_delete', args=[temp_user.id]))
        self.assertRedirects(del_resp, reverse('users:member_list'))
        self.assertFalse(User.objects.filter(id=temp_user.id).exists())

    def test_project_group_student_file_submit_and_teacher_review(self):
        dept, _ = Department.objects.get_or_create(name='Engineering')
        self.client.force_login(self.teacher)
        create_proj_resp = self.client.post(reverse('projects:project_create'), data={
            'name': 'AI Capstone Project',
            'description': 'Build an ML classifier.',
            'department': dept.id,
            'priority': 'high',
            'status': 'active',
            'visibility': 'project_members',
            'start_date': date.today().strftime('%Y-%m-%d'),
            'end_date': (date.today() + timedelta(days=30)).strftime('%Y-%m-%d'),
            'members': [self.student.id],
            'create_project_group': '1',
            'group_name': 'AI Capstone Group',
            'initial_group_message': 'Please upload your trained model report.',
        })
        proj = Project.objects.get(name='AI Capstone Project')
        self.assertRedirects(create_proj_resp, reverse('projects:project_detail', args=[proj.id]))
        group = Conversation.objects.get(project=proj, conversation_type='group')
        self.assertEqual(group.name, 'AI Capstone Group')
        self.assertIn(self.student, group.members.all())

        # Student uploads completed deliverable for review from Files section
        self.client.force_login(self.student)
        submission = SimpleUploadedFile('final_report.pdf', b'%PDF-1.4 sample', content_type='application/pdf')
        upload_resp = self.client.post(reverse('files:upload'), data={
            'file': submission,
            'project': proj.id,
            'submit_for_review': '1',
            'assigned_reviewer': self.teacher.id,
        })
        self.assertRedirects(upload_resp, reverse('files:list'))
        uploaded_file = ProjectFile.objects.get(name='final_report.pdf', project=proj)
        self.assertEqual(uploaded_file.submission_status, 'submitted_for_review')
        self.assertEqual(uploaded_file.assigned_reviewer, self.teacher)
        self.assertTrue(Notification.objects.filter(recipient=self.teacher, actor=self.student).exists())

        # Teacher reviews student file
        self.client.force_login(self.teacher)
        review_resp = self.client.post(reverse('files:review', args=[uploaded_file.id]), data={
            'decision': 'approved',
            'review_notes': 'Excellent work on the evaluation metrics!',
        })
        self.assertRedirects(review_resp, reverse('files:list'))
        uploaded_file.refresh_from_db()
        self.assertEqual(uploaded_file.submission_status, 'approved')
        self.assertEqual(uploaded_file.reviewed_by, self.teacher)
        self.assertEqual(uploaded_file.review_notes, 'Excellent work on the evaluation metrics!')
        self.assertTrue(Notification.objects.filter(recipient=self.student, title='File Review: Approved').exists())

    def test_analytics_zero_when_no_tasks(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('analytics:dashboard'))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['total_tasks'], 0)
        self.assertEqual(resp.context['completed_tasks'], 0)
        self.assertEqual(resp.context['pending_tasks'], 0)
        self.assertEqual(resp.context['completion_rate'], 0)
        self.assertEqual(json.loads(resp.context['assigned_series_json']), [0, 0, 0, 0, 0, 0, 0])
        self.assertEqual(json.loads(resp.context['completed_series_json']), [0, 0, 0, 0, 0, 0, 0])
        self.assertEqual(json.loads(resp.context['prod_series_json']), [0, 0, 0, 0, 0, 0, 0])

    def test_dark_theme_sidebar_badges_and_professor_profile(self):
        # 0 unread notifications/messages -> sidebar must NOT show default 3 or 5 badges
        self.client.force_login(self.teacher)
        prof_self = self.client.get(reverse('users:profile'))
        self.assertEqual(prof_self.status_code, 200)
        self.assertContains(prof_self, 'taskwave_light_theme.css')
        self.assertNotContains(prof_self, '<span class="sidebar-badge-red">3</span>', html=True)
        self.assertNotContains(prof_self, '<span class="sidebar-badge-red">5</span>', html=True)

        # Clicking professor's member detail profile works cleanly
        prof_detail = self.client.get(reverse('users:member_detail', args=[self.teacher.id]))
        self.assertEqual(prof_detail.status_code, 200)
        self.assertContains(prof_detail, 'Mehta Sir')

        # Notification count badge appears ONLY when unread notifications exist
        Notification.objects.create(
            recipient=self.teacher,
            title='Ping',
            message='Real notification',
            is_read=False,
        )
        after_notif = self.client.get(reverse('users:profile'))
        self.assertContains(after_notif, '<span class="sidebar-badge-red">1</span>', html=True)

    def test_overtime_renders_dates_safely_and_faculty_only(self):
        dept, _ = Department.objects.get_or_create(name='Engineering')
        OvertimeRequest.objects.create(
            employee=self.teacher,
            department=dept,
            start_date=date.today(),
            end_date=date.today(),
            requested_hours=2.0,
            status='pending',
            description='Lab evaluation session',
        )
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse('overtime:list'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Lab evaluation session')

        # Non-faculty admin should NOT see or access faculty-only Overtime page
        role_admin, _ = Role.objects.get_or_create(name='Administrator')
        admin_only = User.objects.create_user(
            email='admin.no.faculty@taskwave.io',
            password='Password123!',
            first_name='Admin',
            last_name='Only',
            role=role_admin,
            designation='admin',
            is_staff=True,
            is_superuser=True,
            account_status='active',
        )
        self.client.force_login(admin_only)
        adm_dash = self.client.get(reverse('core:dashboard'))
        self.assertNotContains(adm_dash, reverse('overtime:list'))
        self.assertEqual(self.client.get(reverse('overtime:list')).status_code, 302)

    def test_auth_info_pages_and_indian_colleges_dropdown(self):
        for route in ('accounts:features', 'accounts:about', 'accounts:contact'):
            resp = self.client.get(reverse(route))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'TaskWave Workspace Ecosystem')

        contact_post = self.client.post(reverse('accounts:contact'), data={
            'name': 'Dr. Sharma',
            'email': 'sharma@college.edu',
            'message': 'Interested in onboarding our CS department.',
        })
        self.assertRedirects(contact_post, reverse('accounts:contact'))

        signup_page = self.client.get(reverse('accounts:signup'))
        self.assertEqual(signup_page.status_code, 200)
        self.assertContains(signup_page, 'college_select_dropdown')
        self.assertContains(signup_page, 'course_select_dropdown')
        self.assertContains(signup_page, 'Mechanical Engineering (ME)')
        self.assertContains(signup_page, 'MBA (Master of Business Administration)')
        self.assertContains(signup_page, 'Psychology')
        self.assertContains(signup_page, 'IIT Bombay - Indian Institute of Technology Bombay')
        self.assertContains(signup_page, 'NIT Jamshedpur - National Institute of Technology Jamshedpur')

    def test_homepage_anonymous_vs_authenticated_and_gsap_girl_scene(self):
        # Anonymous homepage shows Sign In / Sign Up at top + GSAP school girl study scene
        home_anon = self.client.get(reverse('core:home'))
        self.assertEqual(home_anon.status_code, 200)
        self.assertContains(home_anon, 'TASKWAVE')
        self.assertContains(home_anon, reverse('accounts:login'))
        self.assertContains(home_anon, reverse('accounts:signup'))
        self.assertContains(home_anon, 'gsap.min.js')
        self.assertContains(home_anon, 'id="schoolGirl"')
        self.assertContains(home_anon, 'Explore Every Module Inside TaskWave')

        # Dashboard links sidebar TASKWAVE logo back to homepage
        self.client.force_login(self.student)
        dash_resp = self.client.get(reverse('core:dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, f'href="{reverse("core:home")}"')

        # Authenticated homepage hides Sign In / Sign Up and offers Profile & Log Out
        home_auth = self.client.get(reverse('core:home'))
        self.assertEqual(home_auth.status_code, 200)
        self.assertNotContains(home_auth, 'Sign Up</a>')
        self.assertContains(home_auth, reverse('accounts:logout'))
        self.assertContains(home_auth, reverse('users:profile'))
        self.assertContains(home_auth, reverse('core:dashboard'))

    def test_calendar_no_demo_events_and_syncs_created_task_and_pages_ok(self):
        self.client.force_login(self.teacher)
        # Calendar initially has 0 demo events
        self.assertEqual(CalendarEvent.objects.count(), 0)
        cal_json_before = self.client.get(reverse('calendar_app:events_json')).json()
        self.assertEqual(cal_json_before['events'], [])

        # Creating a task with due_date automatically adds a task_deadline event to Calendar
        due_str = (date.today() + timedelta(days=5)).strftime('%Y-%m-%d')
        self.client.post(reverse('tasks:task_create'), data={
            'title': 'Physics Practical Submission',
            'description': 'Submit lab report.',
            'status': 'assigned',
            'priority': 'high',
            'visibility': 'project_members',
            'due_date': due_str,
            'assignees': [self.student.id],
        })
        self.assertEqual(CalendarEvent.objects.filter(event_type='task_deadline').count(), 1)
        cal_json_after = self.client.get(reverse('calendar_app:events_json')).json()
        self.assertEqual(len(cal_json_after['events']), 1)
        self.assertIn('Physics Practical Submission', cal_json_after['events'][0]['title'])

        # All major module pages render cleanly (HTTP 200)
        for url in ('/projects/', '/tasks/', '/kanban/', '/calendar/', '/members/', '/departments/', '/meetings/', '/notifications/', '/reports/', '/files/', '/analytics/', '/overtime/'):
            self.assertEqual(self.client.get(url).status_code, 200, f'Failed on {url}')

    def test_task_detail_dynamic_notification_timelog_and_progress(self):
        # Create a real task assigned to self.student
        self.client.force_login(self.teacher)
        create_resp = self.client.post(reverse('tasks:task_create'), data={
            'title': 'Compiler Design Lab 4',
            'description': 'Implement recursive descent parser for arithmetic expressions.',
            'status': 'assigned',
            'priority': 'high',
            'visibility': 'project_members',
            'estimated_hours': '4.0',
            'assignees': [self.student.id],
        })
        task = Task.objects.get(title='Compiler Design Lab 4')
        self.assertRedirects(create_resp, reverse('tasks:task_detail', args=[task.pk]))

        # Assigned member must receive a task_assigned notification
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.student,
                notification_type='task_assigned',
                related_object_id=task.pk,
            ).exists()
        )

        # Task detail must display real description and NO mock strings
        detail_resp = self.client.get(reverse('tasks:task_detail', args=[task.pk]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'Implement recursive descent parser for arithmetic expressions.')
        self.assertNotContains(detail_resp, 'api_structure.docx')
        self.assertNotContains(detail_resp, 'Aman Sharma')
        self.assertNotContains(detail_resp, '6.5 / 8 hrs')

        # Log hours and add subtask on task
        self.client.post(reverse('tasks:log_hours', args=[task.pk]), data={'hours': '2.5', 'note': 'Wrote lexer'})
        task.refresh_from_db()
        self.assertEqual(float(task.actual_hours), 2.5)

        # Teacher marks task finished (100%)
        self.client.post(reverse('tasks:update_progress', args=[task.pk]), data={'action': 'mark_finished'})
        task.refresh_from_db()
        self.assertEqual(task.status, 'completed')
        self.assertEqual(task.progress, 100)

    def test_messaging_add_members_and_interactive_controls(self):
        extra_student = User.objects.create_user(
            email='extra.student@college.edu',
            password='Password123!',
            first_name='Kabir',
            last_name='Nair',
            role=self.role_emp,
            designation='student',
            institution='Tech University',
            account_status='active',
        )
        self.client.force_login(self.teacher)
        convo = Conversation.objects.create(name='Capstone Mentoring', conversation_type='group', created_by=self.teacher)
        ConversationMember.objects.create(conversation=convo, user=self.teacher, is_admin=True)
        ConversationMember.objects.create(conversation=convo, user=self.student)

        inbox_resp = self.client.get(f"{reverse('messaging:inbox')}?c={convo.id}")
        self.assertEqual(inbox_resp.status_code, 200)
        self.assertContains(inbox_resp, 'id="addMemberModal"')
        self.assertContains(inbox_resp, 'id="btnSearchMessages"')

        add_resp = self.client.post(
            reverse('messaging:add_members', args=[convo.id]),
            data={'members': [extra_student.id]},
        )
        self.assertEqual(add_resp.status_code, 302)
        self.assertIn(extra_student, convo.members.all())
        self.assertTrue(
            Notification.objects.filter(recipient=extra_student, notification_type='member_joined').exists()
        )

    def test_reports_assigned_members_only_and_generate_report_gated_on_finished_task(self):
        unassigned_user = User.objects.create_user(
            email='unassigned@college.edu',
            password='Password123!',
            first_name='Idle',
            last_name='Observer',
            role=self.role_emp,
            designation='student',
            institution='Tech University',
            account_status='active',
        )
        task = Task.objects.create(
            title='Network Socket Project',
            created_by=self.teacher,
            status='in_progress',
            progress=40,
        )
        task.assignees.add(self.student)

        self.client.force_login(self.teacher)

        # Before teacher marks any task finished (completed + 100%), Generate Report is locked & CSV export blocked
        rep_locked = self.client.get(reverse('reports:overview'))
        self.assertEqual(rep_locked.status_code, 200)
        self.assertContains(rep_locked, 'generateReportLockedBadge')
        self.assertNotContains(rep_locked, 'id="generateReportDropdown"')
        self.assertContains(rep_locked, 'Ria Sen')
        self.assertContains(rep_locked, '40%')
        self.assertNotContains(rep_locked, 'Idle Observer')

        blocked_csv = self.client.get(reverse('reports:export_tasks'))
        self.assertRedirects(blocked_csv, reverse('reports:overview'))

        # Teacher updates task progress to Finish (100%)
        self.client.post(reverse('tasks:update_progress', args=[task.pk]), data={'action': 'mark_finished'})
        task.refresh_from_db()
        self.assertEqual(task.status, 'completed')
        self.assertEqual(task.progress, 100)

        # Generate Report unlocks and CSV export works with only assigned members
        rep_unlocked = self.client.get(reverse('reports:overview'))
        self.assertEqual(rep_unlocked.status_code, 200)
        self.assertContains(rep_unlocked, 'id="generateReportDropdown"')
        self.assertContains(rep_unlocked, '100%')

        csv_resp = self.client.get(reverse('reports:export_members'))
        self.assertEqual(csv_resp.status_code, 200)
        csv_body = csv_resp.content.decode('utf-8')
        self.assertIn('Ria Sen', csv_body)
        self.assertNotIn('Idle Observer', csv_body)

    def test_instant_meeting_member_selection_and_student_popup(self):
        uninvited_student = User.objects.create_user(
            email='uninvited.student@college.edu',
            password='Password123!',
            first_name='Neha',
            last_name='Gupta',
            role=self.role_emp,
            designation='student',
            institution='Tech University',
            account_status='active',
        )
        self.client.force_login(self.teacher)
        meetings_page = self.client.get(reverse('meetings:list'))
        self.assertEqual(meetings_page.status_code, 200)
        self.assertContains(meetings_page, 'id="scheduleMeetingModal"')
        self.assertContains(meetings_page, 'id="instantMeetingModal"')
        self.assertContains(meetings_page, 'name="participants"')
        self.assertContains(meetings_page, 'Ria Sen')

        # Teacher starts an instant meeting inviting self.student
        instant_resp = self.client.post(
            reverse('meetings:instant'),
            data={
                'title': 'Instant Algorithm Viva',
                'participants': [self.student.id],
            },
        )
        meeting = Meeting.objects.get(title='Instant Algorithm Viva')
        self.assertEqual(meeting.status, 'ongoing')
        self.assertRedirects(instant_resp, reverse('meetings:room', args=[meeting.meeting_id]))
        self.assertIn(self.student, meeting.participants.all())
        self.assertNotIn(uninvited_student, meeting.participants.all())
        self.assertTrue(
            Notification.objects.filter(
                recipient=self.student,
                notification_type='meeting_invite',
                related_object_id=meeting.id,
            ).exists()
        )

        # Uninvited student sees no popup invite
        self.client.force_login(uninvited_student)
        no_invite = self.client.get(reverse('meetings:active_invite')).json()
        self.assertFalse(no_invite['has_invite'])

        # Invited student gets the incoming call popup container and active invite JSON on any page
        self.client.force_login(self.student)
        dash = self.client.get(reverse('core:dashboard'))
        self.assertContains(dash, 'id="incomingMeetingCallPopup"')

        invite = self.client.get(reverse('meetings:active_invite')).json()
        self.assertTrue(invite['has_invite'])
        self.assertEqual(invite['meeting_id'], meeting.meeting_id)
        self.assertEqual(invite['title'], 'Instant Algorithm Viva')
        self.assertEqual(invite['room_url'], f'/meetings/room/{meeting.meeting_id}/')

        # Dismissing stops popup from reappearing; joining marks joined_at
        dismiss = self.client.post(reverse('meetings:dismiss_invite', args=[meeting.meeting_id]))
        self.assertEqual(dismiss.status_code, 200)
        after_dismiss = self.client.get(reverse('meetings:active_invite')).json()
        self.assertFalse(after_dismiss['has_invite'])

    def test_core_dashboard_files_and_users_fixes(self):
        # Home contact POST must succeed without NameError
        home_post = self.client.post(reverse('core:home'), data={
            'name': 'Ria Sen',
            'email': 'ria@college.edu',
            'message': 'Need help with lab submission.',
        })
        self.assertRedirects(home_post, reverse('core:home'))

        # Teacher dashboard sees tasks created by teacher and real chart without fake static arrays
        proj = Project.objects.create(name='AI Capstone', created_by=self.teacher, status='active')
        proj.members.add(self.student)
        task = Task.objects.create(title='Dataset Cleanup', project=proj, created_by=self.teacher, status='in_progress', progress=50)
        task.assignees.add(self.student)

        self.client.force_login(self.teacher)
        dash = self.client.get(reverse('core:dashboard'))
        self.assertEqual(dash.status_code, 200)
        self.assertContains(dash, 'Ria Sen')
        self.assertNotContains(dash, 'workloadDataByPeriod')
        self.assertContains(dash, '?status=in_progress')

        # Members page emits valid JSON for projects/tasks drawer data
        members_resp = self.client.get(reverse('users:member_list'))
        self.assertEqual(members_resp.status_code, 200)
        self.assertNotContains(members_resp, "data-projects='[{'")

        # Student cannot restore another user's deleted file
        teacher_file = ProjectFile.objects.create(
            name='Syllabus.pdf',
            original_filename='Syllabus.pdf',
            file=SimpleUploadedFile('Syllabus.pdf', b'%PDF-1.4', content_type='application/pdf'),
            file_type='PDF',
            file_size=8,
            project=proj,
            uploaded_by=self.teacher,
            is_deleted=True,
        )
        self.client.force_login(self.student)
        self.client.get(reverse('files:restore', args=[teacher_file.id]))
        teacher_file.refresh_from_db()
        self.assertTrue(teacher_file.is_deleted)

    def test_display_role_ai_expander_project_toggle_and_teacher_polls(self):
        from apps.messaging.models import Conversation, ConversationMember
        from apps.notifications.models import Notification
        from apps.departments.models import Department

        # 1. display_role must show Student / Teacher instead of Employee
        self.assertEqual(self.student.display_role, 'Student')
        self.assertEqual(self.teacher.display_role, 'Professor')

        convo = Conversation.objects.create(name='Class Decisions', conversation_type='group', created_by=self.teacher)
        ConversationMember.objects.create(conversation=convo, user=self.teacher, is_admin=True)
        ConversationMember.objects.create(conversation=convo, user=self.student, is_admin=False)

        self.client.force_login(self.teacher)
        inbox = self.client.get(reverse('messaging:inbox') + f'?c={convo.id}')
        self.assertEqual(inbox.status_code, 200)
        self.assertNotContains(inbox, '>Employee<')

        # 2. Teacher poll creation and student voting
        poll_resp = self.client.post(
            reverse('messaging:create_poll', args=[convo.id]),
            data=json.dumps({'question': 'Preferred project demo day?', 'options': ['Friday', 'Monday']}),
            content_type='application/json',
        )
        self.assertEqual(poll_resp.status_code, 200)
        poll_payload = poll_resp.json()
        self.assertTrue(poll_payload['success'])
        poll_id = poll_payload['poll']['id']
        opt_id = poll_payload['poll']['options'][0]['id']

        self.client.force_login(self.student)
        vote_resp = self.client.post(
            reverse('messaging:vote_poll', args=[poll_id]),
            data=json.dumps({'option_id': opt_id}),
            content_type='application/json',
        )
        self.assertEqual(vote_resp.status_code, 200)
        self.assertEqual(vote_resp.json()['poll']['total_votes'], 1)

        # 3. AI description expander + Create Project from Create Task page
        self.client.force_login(self.teacher)
        ai_resp = self.client.post(
            reverse('api_ai_expand_description'),
            data=json.dumps({'title': 'ML Attendance App', 'keywords': 'api database dashboard', 'mode': 'project'}),
            content_type='application/json',
        )
        self.assertEqual(ai_resp.status_code, 200)
        ai_data = ai_resp.json()
        self.assertIn('Key Deliverables', ai_data['expanded_description'])
        self.assertTrue(len(ai_data['overall_summary']) > 10)

        dept = Department.objects.first() or Department.objects.create(name='Computer Science')
        proj_post = self.client.post(reverse('tasks:task_create'), data={
            'create_mode': 'project',
            'title': 'ML Attendance System',
            'description': ai_data['expanded_description'],
            'ai_summary': ai_data['overall_summary'],
            'department': dept.id,
            'priority': 'high',
            'project_status': 'active',
            'project_category': 'web_application',
            'visibility': 'project_members',
            'assignees': [self.student.id],
            'create_project_group': 'on',
        })
        self.assertEqual(proj_post.status_code, 302)
        created_proj = Project.objects.filter(name='ML Attendance System').first()
        self.assertIsNotNone(created_proj)
        self.assertIn('Overall Summary', created_proj.description)
        self.assertTrue(Notification.objects.filter(recipient=self.student, title__icontains='ML Attendance System').exists())

    def test_otp_forgot_password_admin_updates_and_remove_institution(self):
        from apps.users.models import PasswordReset
        from apps.notifications.models import Notification

        # 1. Signup skips strict email format validation
        signup_resp = self.client.post(reverse('accounts:signup'), data={
            'first_name': 'Kiran',
            'last_name': 'Rao',
            'email': 'kiran_campus_id',
            'designation': 'student',
            'qualification': 'bachelors',
            'institution': 'IIT Madras',
            'password': 'Password@123',
            'confirm_password': 'Password@123',
        })
        self.assertEqual(signup_resp.status_code, 302)
        kiran = User.objects.filter(email='kiran_campus_id').first()
        self.assertIsNotNone(kiran)
        self.client.logout()

        # 2. Forgot password checks valid registered email, sends 6-digit OTP, verifies & resets
        bad_fp = self.client.post(reverse('accounts:forgot_password'), data={'email': 'not-an-email'})
        self.assertEqual(bad_fp.status_code, 200)
        self.assertContains(bad_fp, 'valid email address')

        unknown_fp = self.client.post(reverse('accounts:forgot_password'), data={'email': 'nobody@example.com'})
        self.assertEqual(unknown_fp.status_code, 200)
        self.assertContains(unknown_fp, 'No active account')

        good_fp = self.client.post(reverse('accounts:forgot_password'), data={'email': self.student.email})
        self.assertRedirects(good_fp, reverse('accounts:reset_link_sent'))
        otp_record = PasswordReset.objects.filter(user=self.student, is_used=False).order_by('-created_at').first()
        self.assertIsNotNone(otp_record)
        self.assertEqual(len(otp_record.token), 6)

        otp_verify = self.client.post(reverse('accounts:reset_link_sent'), data={'action': 'verify', 'otp': otp_record.token})
        self.assertRedirects(otp_verify, reverse('accounts:reset_password_confirm', args=[otp_record.token]))

        pwd_reset = self.client.post(reverse('accounts:reset_password_confirm', args=[otp_record.token]), data={
            'new_password': 'NewStrongPassword@99',
            'confirm_password': 'NewStrongPassword@99',
        })
        self.assertRedirects(pwd_reset, reverse('accounts:reset_successful'))
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password('NewStrongPassword@99'))

        # 3. Admin live dashboard & notifications on task completion + task_detail light theme
        from apps.users.models import Role
        admin_role, _ = Role.objects.get_or_create(name='Administrator')
        admin_user = User.objects.create_superuser(
            email='sysadmin@taskwave.io',
            password='AdminPassword123!',
            first_name='Sys',
            last_name='Admin',
            role=admin_role,
        )
        task = Task.objects.create(title='Light Theme Task', created_by=self.teacher, status='assigned', progress=0)
        task.assignees.add(self.student)
        self.client.force_login(self.teacher)
        td_resp = self.client.get(reverse('tasks:task_detail', args=[task.pk]))
        self.assertEqual(td_resp.status_code, 200)
        self.assertContains(td_resp, '#0d9488')
        self.assertNotContains(td_resp, 'rgba(11, 21, 41, 0.9)')

        self.client.post(reverse('tasks:update_progress', args=[task.pk]), data={'action': 'mark_finished'})
        self.assertTrue(Notification.objects.filter(recipient=admin_user, title__icontains='Tasks:').exists())

        self.client.force_login(admin_user)
        admin_dash = self.client.get(reverse('core:admin_dashboard'))
        self.assertEqual(admin_dash.status_code, 200)
        self.assertContains(admin_dash, 'Light Theme Task')
        self.assertNotContains(admin_dash, 'Rahul Kumar')

        # 4. Admin can remove member from institution
        rem_resp = self.client.post(reverse('users:remove_institution', args=[kiran.id]))
        self.assertRedirects(rem_resp, reverse('users:member_list'))
        kiran.refresh_from_db()
        self.assertEqual(kiran.institution, '')
        self.assertFalse(kiran.is_active)
        self.assertEqual(kiran.account_status, 'suspended')
