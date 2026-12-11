import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db import transaction
from django.http import Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_http_methods

from accounts.views import admin_required
from .forms import PostForm
from .models import Post, Attachment
from .validators import attachment_content_type, validate_attachment

logger = logging.getLogger(__name__)


# ── Public views ──────────────────────────────────────────────

def post_list(request):
    try:
        posts = Post.objects.filter(status='published').select_related('author').with_counts()
    except Exception:
        logger.exception("Error fetching published posts")
        posts = Post.objects.none()
        messages.error(request, "Could not load posts right now. Please try again later.")

    paginator = Paginator(posts, 9)
    page_number = request.GET.get('page', 1)

    try:
        page_obj = paginator.page(page_number)
    except (EmptyPage, PageNotAnInteger):
        page_obj = paginator.page(1)

    return render(request, 'posts/post_list.html', {'page_obj': page_obj})


def post_detail(request, slug):
    post = get_object_or_404(Post, slug=slug)
    is_draft = post.status != Post.STATUS_PUBLISHED
    # Admins may preview drafts; everyone else gets a 404
    if is_draft and not (request.user.is_authenticated and request.user.is_admin_role):
        raise Http404

    # Track reads — skip repeated visits in the same browser session
    session_key = f'read_post_{post.pk}'
    if not is_draft and not request.session.get(session_key):
        post.increment_read_count()
        request.session[session_key] = True

    approved_comments = post.comments.filter(status='approved').select_related('user')

    liked = False
    if request.user.is_authenticated:
        liked = post.likes.filter(user=request.user).exists()

    return render(request, 'posts/post_detail.html', {
        'post': post,
        'comments': approved_comments,
        'liked': liked,
        'is_draft': is_draft,
    })


def about(request):
    return render(request, 'about.html')


# ── Admin dashboard — post management ────────────────────────

@admin_required
def dashboard_post_list(request):
    try:
        posts = Post.objects.select_related('author').with_counts()
    except Exception:
        logger.exception("Error fetching admin post list for user %s", request.user.pk)
        posts = Post.objects.none()
        messages.error(request, "Could not load posts.")

    paginator = Paginator(posts, 20)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    return render(request, 'dashboard/post_list.html', {'page_obj': page_obj})


def _valid_attachments(request, post_form):
    """Check every file before anything is saved; errors go on the post form."""
    files = request.FILES.getlist('attachments')
    for f in files:
        try:
            validate_attachment(f)
        except ValidationError as exc:
            post_form.add_error(None, exc)
    return files


def _save_post(post, files):
    """Post and attachments are saved together or not at all."""
    with transaction.atomic():
        post.save()
        for f in files:
            Attachment.objects.create(
                post=post,
                file=f,
                file_name=f.name[-255:],
                file_type=attachment_content_type(f.name),
            )
    if files:
        logger.info("%d attachment(s) saved for post %s", len(files), post.pk)


def _flash_first_error(request, form):
    first_error = next((err for errors in form.errors.values() for err in errors), None)
    messages.error(request, first_error or "Please fix the errors below.")


@admin_required
def dashboard_post_create(request):
    post_form = PostForm(request.POST or None, request.FILES or None)

    if request.method == 'POST':
        post_form.is_valid()
        files = _valid_attachments(request, post_form)
        if not post_form.errors:
            try:
                post = post_form.save(commit=False)
                post.author = request.user
                _save_post(post, files)
                logger.info("Post created: '%s' (id=%s) by user %s", post.title, post.pk, request.user.pk)
                messages.success(request, f"Post '{post.title}' created successfully.")
                return redirect('dashboard_post_list')
            except Exception:
                logger.exception("Error creating post by admin %s", request.user.pk)
                messages.error(request, "Could not save post. Please try again.")
        else:
            _flash_first_error(request, post_form)

    return render(request, 'dashboard/post_form.html', {
        'post_form': post_form,
        'action': 'Create',
    })


@admin_required
def dashboard_post_edit(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    # A separate copy: form validation writes into its instance
    post_form = PostForm(request.POST or None, request.FILES or None,
                         instance=Post.objects.get(pk=post.pk))

    if request.method == 'POST':
        post_form.is_valid()
        files = _valid_attachments(request, post_form)
        if not post_form.errors:
            try:
                updated = post_form.save(commit=False)
                _save_post(updated, files)
                logger.info("Post updated: '%s' (id=%s) by user %s", updated.title, post.pk, request.user.pk)
                messages.success(request, f"Post '{updated.title}' updated.")
                return redirect('dashboard_post_list')
            except Exception:
                logger.exception("Error updating post %s by admin %s", post_id, request.user.pk)
                messages.error(request, "Could not update post. Please try again.")
        else:
            _flash_first_error(request, post_form)

    return render(request, 'dashboard/post_form.html', {
        'post_form': post_form,
        'post': post,
        'action': 'Edit',
    })


@admin_required
@require_http_methods(["POST"])
def dashboard_post_delete(request, post_id):
    post = get_object_or_404(Post, pk=post_id)
    try:
        title = post.title
        post.delete()
        logger.info("Post deleted: '%s' (id=%s) by user %s", title, post_id, request.user.pk)
        messages.success(request, f"Post '{title}' deleted.")
    except Exception:
        logger.exception("Error deleting post %s by admin %s", post_id, request.user.pk)
        messages.error(request, "Could not delete post.")
    return redirect('dashboard_post_list')


@admin_required
@require_http_methods(["POST"])
def dashboard_attachment_delete(request, attachment_id):
    attachment = get_object_or_404(Attachment, pk=attachment_id)
    post_id = attachment.post_id
    try:
        name = attachment.file_name
        attachment.delete()
        logger.info("Attachment '%s' (id=%s) deleted by user %s", name, attachment_id, request.user.pk)
        messages.success(request, f"Attachment '{name}' removed.")
    except Exception:
        logger.exception("Error deleting attachment %s by admin %s", attachment_id, request.user.pk)
        messages.error(request, "Could not delete attachment.")
    return redirect('dashboard_post_edit', post_id=post_id)