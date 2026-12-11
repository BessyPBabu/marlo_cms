"""Regression tests for the security, validation and bug fixes."""
from html.parser import HTMLParser
from unittest import mock

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CustomUser
from comments.models import Comment
from posts.models import Attachment, Post

from .test_utils import TEST_STORAGES

PASSWORD = 'Zq9!long-pass'
PDF = b'%PDF-1.4 test'
DOCX_TYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


def user(name, **extra):
    return CustomUser.objects.create_user(
        username=name, email=f'{name}@example.com', password=PASSWORD, **extra)


def upload(name, content=PDF, content_type='application/pdf'):
    return SimpleUploadedFile(name, content, content_type)


@override_settings(STORAGES=TEST_STORAGES)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        # The attachment field holds its own Cloudinary storage instance
        from django.core.files.storage import InMemoryStorage
        patcher = mock.patch.object(
            Attachment._meta.get_field('file'), 'storage', InMemoryStorage(base_url='/files/'))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.admin = user('boss', is_staff=True)
        self.client.force_login(self.admin)

    def make_post(self, **extra):
        data = {'author': self.admin, 'title': 'Hello world', 'content': 'c' * 20,
                'status': 'published'}
        data.update(extra)
        return Post.objects.create(**data)

    def form_data(self, **extra):
        data = {'title': 'Post with files', 'content': 'c' * 20, 'status': 'published'}
        data.update(extra)
        return data


class AttachmentTests(Base):
    def test_docx_upload_fits_the_content_type_column(self):
        self.client.post(reverse('dashboard_post_create'), self.form_data(
            attachments=upload('a.docx', b'PK\x03\x04data', DOCX_TYPE)))
        attachment = Attachment.objects.get()
        self.assertEqual(attachment.file_type, DOCX_TYPE)
        attachment.full_clean(exclude=['file'])  # enforces max_length, unlike SQLite

    def test_disallowed_or_disguised_files_save_nothing(self):
        for bad in (upload('x.html', b'<script></script>', 'text/html'),
                    upload('x.pdf', b'<html>not a pdf</html>')):
            response = self.client.post(
                reverse('dashboard_post_create'), self.form_data(attachments=bad))
            self.assertEqual(response.status_code, 200)
        self.assertFalse(Post.objects.exists())

    def test_failed_attachment_rolls_back_the_post(self):
        with mock.patch.object(Attachment.objects, 'create', side_effect=RuntimeError):
            self.client.post(reverse('dashboard_post_create'),
                             self.form_data(attachments=upload('a.pdf')))
        self.assertFalse(Post.objects.exists())

    def test_api_upload_validates_type(self):
        post = self.make_post()
        api = APIClient()
        api.force_authenticate(self.admin)
        url = f'/api/posts/{post.pk}/attachments/'
        self.assertEqual(api.post(url, {'file': upload('x.exe')}).status_code, 400)
        self.assertEqual(api.post(url, {'file': upload('ok.pdf')}).status_code, 201)

    def test_deleting_a_post_removes_its_files(self):
        post = self.make_post()
        attachment = Attachment.objects.create(post=post, file=upload('a.pdf'), file_name='a.pdf')
        storage, name = attachment.file.storage, attachment.file.name
        with self.captureOnCommitCallbacks(execute=True):
            post.delete()
        self.assertFalse(storage.exists(name))

    def test_edit_page_has_no_nested_forms(self):
        post = self.make_post()
        for name in ('a.pdf', 'b.pdf'):
            Attachment.objects.create(post=post, file=upload(name), file_name=name)

        class Forms(HTMLParser):
            depth = 0
            nested = False
            update_button_inside = False
            current = None

            def handle_starttag(self, tag, attrs):
                attrs = dict(attrs)
                if tag == 'form':
                    self.nested |= self.depth > 0
                    self.depth += 1
                    self.current = attrs.get('id')
                if tag == 'button' and 'btn-primary' in attrs.get('class', ''):
                    self.update_button_inside = self.current == 'post-form' and self.depth == 1

            def handle_endtag(self, tag):
                if tag == 'form':
                    self.depth -= 1

        parser = Forms()
        parser.feed(self.client.get(
            reverse('dashboard_post_edit', args=[post.pk])).content.decode())
        self.assertFalse(parser.nested)
        self.assertTrue(parser.update_button_inside)


class PostBehaviourTests(Base):
    def test_publish_date_is_shown(self):
        post = self.make_post()
        expected = post.published_at.strftime('%B %d, %Y')
        self.assertContains(self.client.get(reverse('post_detail', args=[post.slug])), expected)
        self.assertContains(self.client.get(reverse('post_list')),
                            post.published_at.strftime('%b %d, %Y'))

    def test_admin_previews_draft_without_counting_a_read(self):
        draft = self.make_post(status='draft')
        url = reverse('post_detail', args=[draft.slug])
        self.assertContains(self.client.get(url), 'Draft preview')
        self.assertEqual(Post.objects.get(pk=draft.pk).read_count, 0)
        self.assertEqual(Client().get(url).status_code, 404)

    def test_api_applies_rules_returns_slug_and_sets_published_at(self):
        api = APIClient()
        api.force_authenticate(self.admin)
        bad = api.post('/api/posts/create/', {'title': '___', 'content': 'x'}, format='json')
        self.assertEqual(bad.status_code, 400)
        made = api.post('/api/posts/create/', self.form_data(status='draft'), format='json')
        slug = made.json()['slug']
        api.patch(f'/api/posts/{slug}/update/', {'status': 'published'}, format='json')
        self.assertIsNotNone(Post.objects.get(slug=slug).published_at)

    def test_non_latin_title_and_reserved_slug(self):
        self.assertEqual(self.make_post(title='नमस्ते दुनिया').slug, 'post')
        self.assertNotEqual(self.make_post(title='Create').slug, 'create')

    def test_list_counts_are_correct_and_cost_no_extra_queries(self):
        for number in range(3):
            post = self.make_post(title=f'Counted post {number}')
            post.likes.create(user=self.admin)
            Comment.objects.create(post=post, user=self.admin, body='ok', status='approved')
            Comment.objects.create(post=post, user=self.admin, body='no', status='pending')
        posts = list(Post.objects.with_counts())
        with self.assertNumQueries(0):
            self.assertEqual([(p.like_count, p.comment_count) for p in posts], [(1, 1)] * 3)


class AdminRightsTests(Base):
    def edit(self, target, **extra):
        data = {'username': target.username, 'email': target.email,
                'role': target.role, 'is_active': 'on'}
        data.update(extra)
        return self.client.post(reverse('dashboard_user_edit', args=[target.pk]), data)

    def test_unchecking_staff_removes_admin_access(self):
        other = user('other', is_staff=True)
        self.edit(other, role='admin')  # box unchecked, dropdown left alone
        other.refresh_from_db()
        self.assertFalse(other.is_admin_role)
        self.assertEqual(other.role, 'user')

    def test_changing_role_to_user_removes_staff(self):
        other = user('other', is_staff=True)
        self.edit(other, role='user', is_staff='on')
        other.refresh_from_db()
        self.assertFalse(other.is_staff)

    def test_admin_cannot_demote_self(self):
        self.edit(self.admin, role='user')
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_staff)

    def test_staff_cannot_touch_superuser(self):
        root = user('root', is_staff=True, is_superuser=True)
        self.edit(root, email='taken@example.com', is_staff='on')
        self.client.post(reverse('dashboard_user_delete', args=[root.pk]))
        api = APIClient()
        api.force_authenticate(self.admin)
        url = f'/api/auth/users/{root.pk}/'
        self.assertEqual(api.patch(url, {'is_active': False}, format='json').status_code, 403)
        self.assertEqual(api.delete(url).status_code, 403)
        root.refresh_from_db()
        self.assertEqual((root.email, root.is_active), ('root@example.com', True))

    def test_weak_password_rejected_and_password_can_be_reset(self):
        self.client.post(reverse('dashboard_user_create'), {
            'username': 'weak', 'email': 'weak@example.com', 'role': 'user',
            'password': '12345678'})
        self.assertFalse(CustomUser.objects.filter(username='weak').exists())
        other = user('other')
        self.edit(other, password='Brand-new-pass-77')
        other.refresh_from_db()
        self.assertTrue(other.check_password('Brand-new-pass-77'))

    def test_user_list_is_paginated(self):
        for number in range(30):
            user(f'member{number}')
        response = self.client.get(reverse('dashboard_user_list'))
        self.assertEqual(len(response.context['users']), 25)


class RegistrationAndLoginTests(Base):
    def register(self, **extra):
        data = {'username': 'newperson', 'email': 'new@example.com', 'first_name': 'New',
                'last_name': 'Person', 'password': PASSWORD, 'password2': PASSWORD}
        data.update(extra)
        return APIClient().post('/api/auth/register/', data, format='json')

    def test_api_registration_follows_site_rules(self):
        for bad in ({'username': 'a.b@+'}, {'username': 'BOSS'}, {'last_name': ''},
                    {'first_name': '<img src=x>'}):
            cache.clear()
            self.assertEqual(self.register(**bad).status_code, 400, bad)
        self.assertEqual(self.register(first_name='José').status_code, 201)

    def test_mixed_case_email_can_log_in(self):
        person = user('casey')
        CustomUser.objects.filter(pk=person.pk).update(email='Casey@Example.com')
        response = Client().post(
            reverse('login'), {'email': 'Casey@Example.com', 'password': PASSWORD})
        self.assertEqual(response.status_code, 302)

    def test_repeated_failures_lock_site_and_token_endpoint(self):
        client = Client()
        for _ in range(5):
            client.post(reverse('login'), {'email': 'boss@example.com', 'password': 'bad'})
        response = client.post(
            reverse('login'), {'email': 'boss@example.com', 'password': PASSWORD})
        self.assertEqual(response.status_code, 429)
        token = APIClient().post(
            '/api/auth/token/', {'email': 'boss@example.com', 'password': PASSWORD},
            format='json')
        self.assertEqual(token.status_code, 401)

    def test_api_registration_is_throttled(self):
        codes = [self.register(username='x').status_code for _ in range(11)]
        self.assertEqual(codes[-1], 429)

    def test_rotated_refresh_token_cannot_be_reused(self):
        api = APIClient()
        refresh = api.post('/api/auth/token/',
                           {'email': 'boss@example.com', 'password': PASSWORD},
                           format='json').json()['refresh']
        body = {'refresh': refresh}
        self.assertEqual(api.post('/api/auth/token/refresh/', body, format='json').status_code, 200)
        self.assertEqual(api.post('/api/auth/token/refresh/', body, format='json').status_code, 401)


class FrontendSecurityTests(Base):
    def test_pages_embed_no_jwt_and_ajax_works_with_csrf(self):
        post = self.make_post()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.admin)
        page = client.get(reverse('post_detail', args=[post.slug]))
        self.assertNotContains(page, 'jwtToken')
        token = client.cookies['csrftoken'].value
        liked = client.post(f'/api/interactions/like/{post.slug}/', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(liked.status_code, 200)

    def test_comment_moderation_ignores_external_next(self):
        comment = Comment.objects.create(post=self.make_post(), user=self.admin, body='hi')
        url = reverse('dashboard_comment_moderate', args=[comment.pk])
        for bad in ('https://evil.example/', '//evil.example/', 'zzz'):
            response = self.client.post(url, {'action': 'approve', 'next': bad})
            self.assertEqual(response['Location'], reverse('dashboard_comment_list'))
        keep = reverse('dashboard_comment_list') + '?status=all'
        self.assertEqual(
            self.client.post(url, {'action': 'block', 'next': keep})['Location'], keep)

    @override_settings(DEBUG=True)
    def test_debug_media_route_cannot_read_project_files(self):
        from django.conf import settings
        self.assertEqual(str(settings.MEDIA_ROOT), str(settings.BASE_DIR / 'media'))

    def test_comment_api_is_capped(self):
        post = self.make_post()
        Comment.objects.bulk_create(
            Comment(post=post, user=self.admin, body='ok', status='approved')
            for _ in range(101))
        response = Client().get(f'/api/comments/post/{post.slug}/')
        self.assertEqual((len(response.json()), response['X-Total-Count']), (100, '101'))
