import logging

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.validators import MaxLengthValidator
from django.db import models

from .validators import MAX_BIO_LENGTH, validate_avatar

logger = logging.getLogger(__name__)


class CustomUserManager(UserManager):
    def get_by_natural_key(self, email):
        """Emails are case-insensitive at login."""
        try:
            return self.get(email__iexact=email)
        except self.model.MultipleObjectsReturned:  # legacy case-duplicates
            return self.get(email=email)


class CustomUser(AbstractUser):
    # ROLE_GUEST = 'guest'
    ROLE_USER = 'user'
    ROLE_ADMIN = 'admin'

    ROLE_CHOICES = [
        # (ROLE_GUEST, 'Guest'),
        (ROLE_USER, 'User'),
        (ROLE_ADMIN, 'Admin'),
    ]

    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=ROLE_CHOICES, default=ROLE_USER)
    bio = models.TextField(blank=True, validators=[MaxLengthValidator(MAX_BIO_LENGTH)])
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True,
                               validators=[validate_avatar])

    objects = CustomUserManager()

    # Use email as the login identifier
    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    class Meta:
        db_table = 'users'
        ordering = ['-date_joined']

    def __str__(self):
        return self.email

    @classmethod
    def from_db(cls, db, field_names, values):
        instance = super().from_db(db, field_names, values)
        instance._remember_admin_state()
        return instance

    def _remember_admin_state(self):
        # __dict__ so that deferred fields are not fetched
        self._saved_is_staff = self.__dict__.get('is_staff')
        self._saved_role = self.__dict__.get('role')

    @property
    def is_admin_role(self):
        return self.role == self.ROLE_ADMIN or self.is_staff

    def _sync_admin_flags(self):
        """Keep `role` and `is_staff` equal: whichever one changed wins."""
        saved_staff = getattr(self, '_saved_is_staff', None)
        saved_role = getattr(self, '_saved_role', None)
        if self.is_superuser:
            admin = True
        elif saved_staff is not None and self.is_staff != saved_staff:
            admin = self.is_staff
        elif saved_role is not None and self.role != saved_role:
            admin = self.role == self.ROLE_ADMIN
        else:
            admin = self.is_admin_role
        self.is_staff = admin
        self.role = self.ROLE_ADMIN if admin else self.ROLE_USER

    def save(self, *args, **kwargs):
        update_fields = kwargs.get('update_fields')
        if update_fields is None or {'is_staff', 'role', 'is_superuser'} & set(update_fields):
            self._sync_admin_flags()
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'is_staff', 'role'}
        if self.email:
            if self._state.adding or update_fields is None or 'email' in update_fields:
                self.email = self._normalised_email()
        try:
            super().save(*args, **kwargs)
        except Exception:
            logger.exception("Failed to save user %s", self.email)
            raise
        self._remember_admin_state()

    def _normalised_email(self):
        email = self.email.strip().lower()
        # Never turn a legacy case-duplicate into a unique-constraint error
        if email != self.email and CustomUser.objects.filter(email=email).exclude(pk=self.pk).exists():
            return self.email
        return email
