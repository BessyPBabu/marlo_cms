import logging

from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import CustomUser
from .validators import validate_email_address, validate_name, validate_username

logger = logging.getLogger(__name__)


def _optional_name(value, label):
    value = (value or '').strip()
    return validate_name(value, label) if value else value


# ── Public registration form ──────────────────────────────────

class RegisterForm(UserCreationForm):
    email      = forms.EmailField(required=True)
    first_name = forms.CharField(max_length=50, required=True)
    last_name  = forms.CharField(max_length=50, required=True)

    class Meta:
        model  = CustomUser
        fields = ('username', 'email', 'first_name', 'last_name', 'password1', 'password2')

    def clean_username(self):
        return validate_username(self.cleaned_data.get('username', ''))

    def clean_email(self):
        return validate_email_address(self.cleaned_data.get('email', ''))

    def clean_first_name(self):
        return validate_name(self.cleaned_data.get('first_name', ''), 'First name')

    def clean_last_name(self):
        return validate_name(self.cleaned_data.get('last_name', ''), 'Last name')


# ── Profile update form ───────────────────────────────────────

class ProfileUpdateForm(forms.ModelForm):
    class Meta:
        model  = CustomUser
        fields = ('username', 'first_name', 'last_name', 'bio', 'avatar')
        widgets = {'bio': forms.Textarea(attrs={'rows': 4})}

    def clean_username(self):
        pk = self.instance.pk if self.instance else None
        return validate_username(self.cleaned_data.get('username', ''), exclude_pk=pk)

    def clean_first_name(self):
        return _optional_name(self.cleaned_data.get('first_name'), 'First name')

    def clean_last_name(self):
        return _optional_name(self.cleaned_data.get('last_name'), 'Last name')


# ── Admin user management form ────────────────────────────────

class AdminUserForm(forms.ModelForm):
    """
    Used in the dashboard to create and edit users.
    Applies the exact same username / name / email rules as RegisterForm
    so admins cannot bypass validation by using the dashboard.
    """

    class Meta:
        model  = CustomUser
        fields = ('username', 'email', 'first_name', 'last_name', 'role', 'is_staff', 'is_active')

    def __init__(self, *args, acting_user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.acting_user = acting_user

    # ── Field-level validators ─────────────────────────────────

    def clean_username(self):
        pk = self.instance.pk if self.instance else None
        return validate_username(self.cleaned_data.get('username', ''), exclude_pk=pk)

    def clean_email(self):
        pk = self.instance.pk if self.instance else None
        return validate_email_address(self.cleaned_data.get('email', ''), exclude_pk=pk)

    # First/last name is optional for admin-created accounts
    def clean_first_name(self):
        return _optional_name(self.cleaned_data.get('first_name'), 'First name')

    def clean_last_name(self):
        return _optional_name(self.cleaned_data.get('last_name'), 'Last name')

    # ── Cross-field validation ─────────────────────────────────

    def clean(self):
        cleaned = super().clean()
        is_staff = bool(cleaned.get('is_staff'))
        role = cleaned.get('role')

        # `role` and `is_staff` mean the same thing: follow whichever was edited
        if self.instance.pk:
            if 'is_staff' in self.changed_data:
                admin = is_staff
            elif 'role' in self.changed_data:
                admin = role == CustomUser.ROLE_ADMIN
            else:
                admin = is_staff or role == CustomUser.ROLE_ADMIN
        else:
            admin = is_staff or role == CustomUser.ROLE_ADMIN
        cleaned['is_staff'] = admin
        cleaned['role'] = CustomUser.ROLE_ADMIN if admin else CustomUser.ROLE_USER

        if self.acting_user and self.instance.pk == self.acting_user.pk:
            if not admin or not cleaned.get('is_active'):
                raise forms.ValidationError(
                    "You cannot deactivate your own account or remove your own admin access."
                )
        return cleaned
