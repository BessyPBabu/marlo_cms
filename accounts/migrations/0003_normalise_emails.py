from django.db import migrations


def normalise_emails(apps, schema_editor):
    User = apps.get_model('accounts', 'CustomUser')
    for user in User.objects.all().iterator():
        lowered = user.email.strip().lower()
        if lowered == user.email:
            continue
        if User.objects.filter(email=lowered).exclude(pk=user.pk).exists():
            print(f'\n  ! user id={user.pk}: another account has the same email in a '
                  'different case; left unchanged, resolve manually')
            continue
        User.objects.filter(pk=user.pk).update(email=lowered)


def report_mismatched_admins(apps, schema_editor):
    """Lists accounts whose role and staff flag disagree. Changes no access."""
    User = apps.get_model('accounts', 'CustomUser')
    for user in User.objects.filter(role='admin', is_staff=False):
        print(f'\n  ! review user id={user.pk}: role is "admin" but not staff. It becomes '
              'staff the next time it is saved; set the role to "user" to revoke access.')


class Migration(migrations.Migration):

    dependencies = [('accounts', '0002_alter_customuser_role')]

    operations = [
        migrations.RunPython(normalise_emails, migrations.RunPython.noop),
        migrations.RunPython(report_mismatched_admins, migrations.RunPython.noop),
    ]
