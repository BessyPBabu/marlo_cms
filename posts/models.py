import logging
import uuid
from cloudinary_storage.storage import RawMediaCloudinaryStorage
from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.text import slugify

from .validators import validate_attachment, validate_cover_image

logger = logging.getLogger(__name__)


# Slugs that would collide with a fixed route under /api/posts/
RESERVED_SLUGS = {'create'}


class PostQuerySet(models.QuerySet):
    def with_counts(self):
        """Fetch like and approved-comment counts in the same query."""
        return self.annotate(
            num_likes=models.Count('likes', distinct=True),
            num_comments=models.Count(
                'comments', filter=models.Q(comments__status='approved'), distinct=True,
            ),
        ).order_by('-created_at', '-pk')  # GROUP BY queries ignore Meta.ordering


class Post(models.Model):
    STATUS_DRAFT = 'draft'
    STATUS_PUBLISHED = 'published'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_PUBLISHED, 'Published'),
    ]

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='posts',
    )
    title = models.CharField(max_length=255)
    slug = models.SlugField(max_length=280, unique=True, blank=True)
    content = models.TextField()
    cover_image = models.ImageField(upload_to='posts/covers/', blank=True, null=True,
                                    validators=[validate_cover_image])
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    read_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    published_at = models.DateTimeField(blank=True, null=True)

    objects = PostQuerySet.as_manager()

    class Meta:
        db_table = 'posts'
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def _build_slug(self):
        # URL patterns only accept ASCII, so non-Latin titles fall back to "post"
        base_slug = slugify(self.title)[:260] or 'post'
        slug = base_slug
        counter = 1
        while slug in RESERVED_SLUGS or Post.objects.filter(slug=slug).exclude(pk=self.pk).exists():
            if counter > 500:
                return f"{base_slug}-{uuid.uuid4().hex[:8]}"
            slug = f"{base_slug}-{counter}"
            counter += 1
        return slug

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self._build_slug()

        # One place for every route that can publish: dashboard, API, Django admin
        if self.status == self.STATUS_PUBLISHED and not self.published_at:
            self.published_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'published_at'}

        try:
            super().save(*args, **kwargs)
        except Exception:
            logger.exception("Failed to save post: %s", self.title)
            raise

    def increment_read_count(self):
        try:
            Post.objects.filter(pk=self.pk).update(read_count=models.F('read_count') + 1)
            self.refresh_from_db(fields=['read_count'])
        except Exception:
            logger.exception("Failed to increment read count for post %s", self.pk)

    @property
    def like_count(self):
        annotated = getattr(self, 'num_likes', None)
        return self.likes.count() if annotated is None else annotated

    @property
    def comment_count(self):
        annotated = getattr(self, 'num_comments', None)
        if annotated is not None:
            return annotated
        return self.comments.filter(status='approved').count()

    @property
    def excerpt(self):
        return self.content[:200] + '...' if len(self.content) > 200 else self.content


class Attachment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(upload_to='posts/attachments/', storage=RawMediaCloudinaryStorage(),
                            max_length=255, validators=[validate_attachment])
    file_name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=100, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'attachments'
        ordering = ['-uploaded_at']

    def __str__(self):
        return f"{self.file_name} — {self.post.title}"

    def save(self, *args, **kwargs):
        if not self.file_name and self.file:
            self.file_name = self.file.name[-255:]
        try:
            super().save(*args, **kwargs)
        except Exception:
            logger.exception("Failed to save attachment for post %s", self.post_id)
            raise