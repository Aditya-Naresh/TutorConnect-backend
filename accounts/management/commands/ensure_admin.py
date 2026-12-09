import os

from django.core.management.base import BaseCommand

from accounts.models import User


class Command(BaseCommand):
    help = "Create the first admin from DJANGO_SUPERUSER_* variables if it does not exist yet."

    def handle(self, *args, **options):
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "").strip().lower()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
        if not email or not password:
            self.stdout.write("ensure_admin: DJANGO_SUPERUSER_EMAIL/PASSWORD not set, skipping.")
            return
        if User.objects.filter(email__iexact=email).exists():
            self.stdout.write("ensure_admin: account already exists, leaving it unchanged.")
            return
        User.objects.create_superuser(
            email=email,
            first_name=os.environ.get("DJANGO_SUPERUSER_FIRST_NAME") or "Admin",
            last_name=os.environ.get("DJANGO_SUPERUSER_LAST_NAME", ""),
            password=password,
        )
        self.stdout.write("ensure_admin: admin account created.")
