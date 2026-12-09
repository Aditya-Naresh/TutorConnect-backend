from django.db import migrations


def forwards(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    StudentProfile = apps.get_model("accounts", "StudentProfile")
    # The old "NEW" role (Google sign-ups that never picked a role) no longer exists.
    User.objects.filter(role="NEW").update(role="STUDENT")
    for user in User.objects.filter(role="STUDENT"):
        StudentProfile.objects.get_or_create(user=user)
    # Users who could already sign in have a password they chose themselves.
    User.objects.filter(is_active=True).exclude(password__startswith="!").update(is_verified=True)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0006_tuition_centre_roles")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
