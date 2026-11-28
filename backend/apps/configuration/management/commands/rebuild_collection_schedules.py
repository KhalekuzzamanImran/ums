from apps.configuration.services.schedules import CollectionScheduleService
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Rebuild effective collection schedules from active device assignments."

    def handle(self, *args, **options):
        schedules = CollectionScheduleService.rebuild_all()
        self.stdout.write(self.style.SUCCESS(f"Rebuilt {len(schedules)} collection schedules"))
