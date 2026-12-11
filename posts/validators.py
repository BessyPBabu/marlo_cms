"""Post and attachment rules shared by the dashboard, the API and Django admin."""
import os

from django.core.exceptions import ValidationError
from django.utils.deconstruct import deconstructible

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_COVER_BYTES = 10 * 1024 * 1024

_ZIP = (b'PK\x03\x04', b'PK\x05\x06')

# extension -> (content type we store, accepted file signatures)
ATTACHMENT_TYPES = {
    '.jpg':  ('image/jpeg', (b'\xff\xd8\xff',)),
    '.jpeg': ('image/jpeg', (b'\xff\xd8\xff',)),
    '.png':  ('image/png', (b'\x89PNG\r\n\x1a\n',)),
    '.gif':  ('image/gif', (b'GIF87a', b'GIF89a')),
    '.webp': ('image/webp', (b'RIFF',)),
    '.pdf':  ('application/pdf', (b'%PDF-',)),
    '.doc':  ('application/msword', (b'\xd0\xcf\x11\xe0',)),
    '.docx': ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', _ZIP),
    '.zip':  ('application/zip', _ZIP),
    '.txt':  ('text/plain', None),
}


def validate_title(title):
    title = (title or '').strip()
    if not title:
        raise ValidationError("Title is required.")
    if len(title) < 5:
        raise ValidationError("Title is too short — please use at least 5 characters.")
    if len(title) > 255:
        raise ValidationError("Title is too long — maximum 255 characters allowed.")
    if not any(c.isalnum() for c in title):
        raise ValidationError(
            "Title must contain at least one letter or number — "
            "it cannot be made up of only symbols (e.g. ___, ---, !!!)."
        )
    return title


def validate_content(content):
    content = (content or '').strip()
    if not content:
        raise ValidationError("Content is required.")
    if len(content) < 10:
        raise ValidationError("Content is too short — please write at least 10 characters.")
    return content


def attachment_content_type(name):
    """Content type from the extension; the browser-supplied one is not trusted."""
    return ATTACHMENT_TYPES[os.path.splitext(name)[1].lower()][0]


@deconstructible
class AttachmentValidator:
    def __call__(self, file):
        # Only new uploads: reading a stored file would download it from Cloudinary
        if not file or getattr(file, '_committed', False):
            return
        name = os.path.basename(file.name)
        extension = os.path.splitext(name)[1].lower()
        if extension not in ATTACHMENT_TYPES:
            raise ValidationError(
                f"'{name}': file type is not allowed. "
                "Accepted types: images, PDF, Word documents, ZIP archives, plain text."
            )
        if file.size > MAX_ATTACHMENT_BYTES:
            raise ValidationError(f"'{name}' is too large. Maximum allowed size is 20 MB.")

        position = file.tell()
        file.seek(0)
        head = file.read(4096)
        file.seek(position)

        signatures = ATTACHMENT_TYPES[extension][1]
        if signatures is None:
            matches = b'\x00' not in head
        else:
            matches = head.startswith(signatures)
        if extension == '.webp':
            matches = matches and head[8:12] == b'WEBP'
        if not matches:
            raise ValidationError(f"'{name}': the contents do not match the {extension} extension.")

    def __eq__(self, other):
        return isinstance(other, AttachmentValidator)


validate_attachment = AttachmentValidator()


def validate_cover_image(file):
    if file and not getattr(file, '_committed', False) and file.size > MAX_COVER_BYTES:
        raise ValidationError("Cover image must be 10 MB or smaller.")
