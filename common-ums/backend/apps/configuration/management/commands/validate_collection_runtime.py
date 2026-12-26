from apps.devices.models import Device
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Validate active devices have endpoint and collection configuration."

    def handle(self, *args, **options):
        checked = errors = 0
        for device in Device.objects.filter(is_active=True).prefetch_related("endpoints"):
            checked += 1
            device_errors = []
            if not device.endpoints.filter(is_active=True).exists():
                device_errors.append("no active endpoint")
            if not hasattr(device, "collection_assignment"):
                device_errors.append("no collection assignment")
            if device_errors:
                errors += 1
                self.stderr.write(f"{device.code}: {', '.join(device_errors)}")
        self.stdout.write(f"Devices checked: {checked}; invalid: {errors}")
