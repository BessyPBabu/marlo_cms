import logging

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import CustomUser
from .validators import validate_email_address, validate_name, validate_username

logger = logging.getLogger(__name__)


class UserPublicSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'avatar')


def _optional_name(value, label):
    value = (value or '').strip()
    return validate_name(value, label) if value else value


class UserDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'email', 'first_name', 'last_name',
                  'role', 'bio', 'avatar', 'date_joined', 'is_active')
        read_only_fields = ('id', 'date_joined')

    def _unchanged(self, field, value):
        return self.instance is not None and getattr(self.instance, field) == value

    def validate_username(self, value):
        if self._unchanged('username', value):
            return value
        return validate_username(value, exclude_pk=getattr(self.instance, 'pk', None))

    def validate_email(self, value):
        if self._unchanged('email', value):
            return value
        return validate_email_address(value, exclude_pk=getattr(self.instance, 'pk', None))

    def validate_first_name(self, value):
        return value if self._unchanged('first_name', value) else _optional_name(value, 'First name')

    def validate_last_name(self, value):
        return value if self._unchanged('last_name', value) else _optional_name(value, 'Last name')


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    password2 = serializers.CharField(write_only=True, trim_whitespace=False)
    first_name = serializers.CharField(max_length=50)
    last_name = serializers.CharField(max_length=50)

    class Meta:
        model = CustomUser
        fields = ('username', 'email', 'first_name', 'last_name', 'password', 'password2')

    def validate_username(self, value):
        return validate_username(value)

    def validate_email(self, value):
        return validate_email_address(value)

    def validate_first_name(self, value):
        return validate_name(value, 'First name')

    def validate_last_name(self, value):
        return validate_name(value, 'Last name')

    def validate(self, attrs):
        if attrs['password'] != attrs['password2']:
            raise serializers.ValidationError({'password': 'Passwords do not match.'})
        candidate = CustomUser(**{k: v for k, v in attrs.items() if not k.startswith('password')})
        try:
            validate_password(attrs['password'], user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': exc.messages})
        return attrs

    def create(self, validated_data):
        validated_data.pop('password2')
        try:
            user = CustomUser.objects.create_user(**validated_data)
            logger.info("New user via API: %s", user.email)
            return user
        except Exception:
            logger.exception("API user creation failed")
            raise
