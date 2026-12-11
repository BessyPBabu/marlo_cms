import logging
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib import messages, auth
from django.contrib.auth.password_validation import validate_password
from django.core.paginator import Paginator
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.http import require_http_methods

from marlo_cms import ratelimit

from .forms import RegisterForm, ProfileUpdateForm, AdminUserForm
from .models import CustomUser

logger = logging.getLogger(__name__)

MAX_REGISTRATIONS_PER_HOUR = 10
USERS_PER_PAGE = 25


def _first_form_error(form):
    """Pull the first validation error out of a bound form for the flash message."""
    for errors in form.errors.values():
        for err in errors:
            return err
    return "Please fix the errors below."


# ── Public views ──────────────────────────────────────────────

def register_view(request):
    if request.user.is_authenticated:
        return redirect('post_list')

    form = RegisterForm(request.POST or None)

    if request.method == 'POST':
        throttle_key = f'register:{ratelimit.client_ip(request)}'
        if cache.get(throttle_key, 0) >= MAX_REGISTRATIONS_PER_HOUR:
            messages.error(request, "Too many accounts created from your network. Try again later.")
            return render(request, 'accounts/register.html', {'form': form}, status=429)
        if form.is_valid():
            try:
                user = form.save()
                cache.add(throttle_key, 0, 60 * 60)
                cache.incr(throttle_key)
                auth.login(request, user)
                logger.info("New user registered: %s (id=%s)", user.email, user.pk)
                messages.success(request, f"Welcome to MARLO, {user.first_name}! Your account is ready.")
                return redirect('post_list')
            except Exception:
                logger.exception("Unexpected error during registration for %s",
                                 form.cleaned_data.get('email', 'unknown'))
                messages.error(request, "Registration failed due to a server error. Please try again.")
        else:
            messages.error(request, _first_form_error(form))

    return render(request, 'accounts/register.html', {'form': form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect('post_list')

    if request.method == 'POST':
        email    = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')

        if not email or not password:
            messages.error(request, "Both email and password are required.")
            return render(request, 'accounts/login.html')

        try:
            validate_email(email)
        except ValidationError:
            messages.error(request, "Enter a valid email address.")
            return render(request, 'accounts/login.html')

        if ratelimit.is_locked(request, email):
            logger.warning("Locked-out login attempt for email: %s", email)
            messages.error(request, "Too many failed attempts. Try again in 15 minutes.")
            return render(request, 'accounts/login.html', status=429)

        user = auth.authenticate(request, username=email, password=password)

        if user is None:
            logger.warning("Failed login attempt for email: %s", email)
            messages.error(request, "Invalid email or password.")
            return render(request, 'accounts/login.html')

        auth.login(request, user)
        logger.info("User logged in: %s (id=%s)", user.email, user.pk)
        messages.success(request, f"Welcome back, {user.first_name or user.username}!")

        next_url = request.GET.get('next', '/')
        if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
            next_url = '/'
        return redirect(next_url)

    return render(request, 'accounts/login.html')


@login_required
def logout_view(request):
    if request.method == 'POST':
        logger.info("User logged out: %s", request.user.email)
        auth.logout(request)
        messages.info(request, "You have been logged out.")
    return redirect('login')


@login_required
def profile_view(request):
    form = ProfileUpdateForm(
        request.POST or None,
        request.FILES or None,
        instance=request.user,
    )

    if request.method == 'POST':
        if form.is_valid():
            try:
                form.save()
                logger.info("Profile updated for user %s (id=%s)", request.user.email, request.user.pk)
                messages.success(request, "Profile updated successfully.")
                return redirect('profile')
            except Exception:
                logger.exception("Error saving profile for user %s", request.user.pk)
                messages.error(request, "Could not save your profile. Please try again.")
        else:
            messages.error(request, _first_form_error(form))

    return render(request, 'accounts/profile.html', {'form': form})


# ── Admin guard decorator ─────────────────────────────────────

def admin_required(view_func):
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_admin_role:
            logger.warning(
                "Non-admin user %s (id=%s) attempted to access %s",
                request.user.email, request.user.pk, request.path,
            )
            messages.error(request, "Access denied — admin privileges required.")
            return redirect('post_list')
        return view_func(request, *args, **kwargs)
    wrapper.__name__ = view_func.__name__
    return wrapper


# ── Admin dashboard — user management ────────────────────────

@admin_required
def dashboard_home(request):
    from posts.models import Post
    from comments.models import Comment

    try:
        context = {
            'total_users':      CustomUser.objects.count(),
            'total_posts':      Post.objects.count(),
            'published_posts':  Post.objects.filter(status='published').count(),
            'pending_comments': Comment.objects.filter(status='pending').count(),
        }
    except Exception:
        logger.exception("Error loading dashboard stats for user %s", request.user.pk)
        context = {'total_users': 0, 'total_posts': 0, 'published_posts': 0, 'pending_comments': 0}

    return render(request, 'dashboard/index.html', context)


@admin_required
def user_list(request):
    try:
        users = CustomUser.objects.all().order_by('-date_joined', '-pk')
    except Exception:
        logger.exception("Error fetching user list")
        users = CustomUser.objects.none()
        messages.error(request, "Could not load users.")
    page_obj = Paginator(users, USERS_PER_PAGE).get_page(request.GET.get('page', 1))
    return render(request, 'dashboard/user_list.html', {'users': page_obj, 'page_obj': page_obj})


def _password_error(raw_password, user):
    if not raw_password:
        return None
    try:
        validate_password(raw_password, user=user)
    except ValidationError as exc:
        return ' '.join(exc.messages)
    return None


@admin_required
def user_create(request):
    form = AdminUserForm(request.POST or None, acting_user=request.user)
    # We track a separate password error so we can highlight the field in the template
    password_error = None

    if request.method == 'POST':
        # Not stripped: the login form compares the password exactly as typed
        raw_password = request.POST.get('password', '')
        form_ok = form.is_valid()
        password_error = _password_error(raw_password, form.instance)

        if form_ok and not password_error:
            try:
                user = form.save(commit=False)
                if raw_password:
                    user.set_password(raw_password)
                else:
                    user.set_unusable_password()
                user.save()
                logger.info("Admin %s created user: %s (id=%s)", request.user.email, user.email, user.pk)
                messages.success(request, f"User {user.email} created successfully.")
                return redirect('dashboard_user_list')
            except Exception:
                logger.exception("Error creating user by admin %s", request.user.pk)
                messages.error(request, "Could not create user. Please try again.")
        else:
            messages.error(request, password_error or _first_form_error(form))

    return render(request, 'dashboard/user_form.html', {
        'form':           form,
        'action':         'Create',
        'password_error': password_error,
    })


@admin_required
def user_edit(request, user_id):
    user = get_object_or_404(CustomUser, pk=user_id)
    if user.is_superuser and not request.user.is_superuser:
        messages.error(request, "Only a superuser can edit a superuser account.")
        return redirect('dashboard_user_list')

    # A separate copy: form validation writes into its instance
    form = AdminUserForm(request.POST or None, acting_user=request.user,
                         instance=CustomUser.objects.get(pk=user.pk))
    password_error = None

    if request.method == 'POST':
        raw_password = request.POST.get('password', '')
        form_ok = form.is_valid()
        password_error = _password_error(raw_password, form.instance)

        if form_ok and not password_error:
            try:
                updated = form.save(commit=False)
                if raw_password:
                    updated.set_password(raw_password)
                updated.save()
                if raw_password and updated.pk == request.user.pk:
                    auth.update_session_auth_hash(request, updated)
                logger.info("Admin %s updated user: %s (id=%s)", request.user.email, updated.email, user_id)
                messages.success(request, f"User {updated.email} updated.")
                return redirect('dashboard_user_list')
            except Exception:
                logger.exception("Error updating user %s by admin %s", user_id, request.user.pk)
                messages.error(request, "Could not update user. Please try again.")
        else:
            messages.error(request, password_error or _first_form_error(form))

    return render(request, 'dashboard/user_form.html', {
        'form':           form,
        'action':         'Edit',
        'target_user':    user,
        'password_error': password_error,
    })


@admin_required
@require_http_methods(["POST"])
def user_delete(request, user_id):
    user = get_object_or_404(CustomUser, pk=user_id)

    if user == request.user:
        messages.error(request, "You cannot delete your own account.")
        return redirect('dashboard_user_list')

    if user.is_superuser and not request.user.is_superuser:
        messages.error(request, "Only a superuser can delete a superuser account.")
        return redirect('dashboard_user_list')

    try:
        email = user.email
        user.delete()
        logger.info("Admin %s deleted user: %s", request.user.email, email)
        messages.success(request, f"User {email} deleted.")
    except Exception:
        logger.exception("Error deleting user %s by admin %s", user_id, request.user.pk)
        messages.error(request, "Could not delete user.")

    return redirect('dashboard_user_list')