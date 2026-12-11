from django.conf import settings
from django.db.models.signals import post_delete
from django.dispatch import receiver

from marlo_cms.files import delete_file_on_commit

from .models import Attachment, Post


@receiver(post_delete, sender=Attachment)
def remove_attachment_file(sender, instance, **kwargs):
    delete_file_on_commit(instance.file)


@receiver(post_delete, sender=Post)
def remove_cover_image(sender, instance, **kwargs):
    delete_file_on_commit(instance.cover_image)


@receiver(post_delete, sender=settings.AUTH_USER_MODEL)
def remove_avatar(sender, instance, **kwargs):
    delete_file_on_commit(instance.avatar)
