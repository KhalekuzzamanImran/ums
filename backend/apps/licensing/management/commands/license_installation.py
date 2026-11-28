from apps.licensing.models import Installation
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Initialize or print the stable installation identifier for vendor enrollment."

    def handle(self, *args, **options):
        installation, _ = Installation.objects.get_or_create(singleton=1)
        self.stdout.write(str(installation.public_id))
