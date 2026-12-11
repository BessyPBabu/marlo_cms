"""Account rules shared by the site forms, the API and the models."""
import re
import unicodedata

from django.core.exceptions import ValidationError

# Must start with a letter, 3-30 chars, letters/digits/hyphen/underscore only
USERNAME_RE = re.compile(r'^[a-zA-Z][a-zA-Z0-9_-]{2,29}$')
NAME_PUNCTUATION = {' ', '-', "'", '’'}
MAX_BIO_LENGTH = 1000
MAX_AVATAR_BYTES = 5 * 1024 * 1024


def validate_username(username, exclude_pk=None):
    from .models import CustomUser

    username = (username or '').strip()
    if not username:
        raise ValidationError("Username is required.")
    if not USERNAME_RE.match(username):
        raise ValidationError(
            "Username must start with a letter and be 3–30 characters long. "
            "Only letters, numbers, hyphens (-), and underscores (_) are allowed."
        )
    qs = CustomUser.objects.filter(username__iexact=username)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise ValidationError("That username is already taken.")
    return username


def validate_name(value, field_label):
    """Letters in any alphabet (with their combining marks), spaces, - and '."""
    value = (value or '').strip()
    if len(value) < 2:
        raise ValidationError(f"{field_label} must be at least 2 characters.")
    is_letter = [unicodedata.category(c)[0] == 'L' for c in value]
    allowed = all(
        c in NAME_PUNCTUATION or unicodedata.category(c)[0] in ('L', 'M')
        for c in value
    )
    if not allowed or not any(is_letter):
        raise ValidationError(
            f"{field_label} may only contain letters, spaces, hyphens, and apostrophes."
        )
    return value


def validate_email_address(email, exclude_pk=None):
    from .models import CustomUser

    email = (email or '').strip().lower()
    parts = email.split('@')
    if len(parts) != 2 or '.' not in parts[1]:
        raise ValidationError("Enter a valid email address (e.g. name@example.com).")
    qs = CustomUser.objects.filter(email__iexact=email)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise ValidationError("An account with this email already exists.")
    return email


def validate_avatar(file):
    # Only new uploads: reading the size of a stored file would hit Cloudinary
    if file and not getattr(file, '_committed', False) and file.size > MAX_AVATAR_BYTES:
        raise ValidationError("Profile picture must be 5 MB or smaller.")
