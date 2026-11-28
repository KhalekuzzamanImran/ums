from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from apps.notifications.services.delivery import (
    DeliveryProviderError,
    DeliveryProviderUnavailable,
    DeliveryReceipt,
    NotificationProviderRegistry,
)
from apps.notifications.tasks import dispatch_pending
from django.test import SimpleTestCase


class NotificationProviderRegistryTests(SimpleTestCase):
    def setUp(self):
        NotificationProviderRegistry._providers.clear()

    def tearDown(self):
        NotificationProviderRegistry._providers.clear()

    def test_unconfigured_provider_is_unavailable(self):
        delivery = SimpleNamespace(channel=SimpleNamespace(channel_type="EMAIL"))

        with self.assertRaises(DeliveryProviderUnavailable):
            NotificationProviderRegistry.deliver(delivery)

    def test_provider_must_confirm_acceptance(self):
        provider = MagicMock()
        provider.send.return_value = DeliveryReceipt(accepted=False)
        NotificationProviderRegistry.register("EMAIL", provider)
        delivery = SimpleNamespace(channel=SimpleNamespace(channel_type="EMAIL"))

        with self.assertRaises(DeliveryProviderError):
            NotificationProviderRegistry.deliver(delivery)

    def test_provider_receipt_confirms_acceptance(self):
        receipt = DeliveryReceipt(accepted=True, provider_reference="msg-123")
        provider = MagicMock()
        provider.send.return_value = receipt
        NotificationProviderRegistry.register("EMAIL", provider)
        delivery = SimpleNamespace(channel=SimpleNamespace(channel_type="EMAIL"))

        self.assertEqual(NotificationProviderRegistry.deliver(delivery), receipt)

    def test_dispatch_marks_unconfirmed_delivery_failed(self):
        delivery = SimpleNamespace(
            pk=1,
            status="PENDING",
            attempt_count=0,
            last_error="",
            sent_at=None,
            channel=SimpleNamespace(channel_type="EMAIL"),
            save=MagicMock(),
        )
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        queryset.order_by.return_value = [delivery]

        with (
            patch(
                "apps.notifications.tasks.NotificationDelivery.objects.filter",
                return_value=queryset,
            ),
            patch(
                "apps.notifications.tasks.NotificationProviderRegistry.deliver",
                side_effect=DeliveryProviderUnavailable,
            ),
        ):
            result = dispatch_pending()

        self.assertEqual(result, 0)
        self.assertEqual(delivery.status, "FAILED")
        self.assertIsNone(delivery.sent_at)
        self.assertEqual(delivery.last_error, "DELIVERY_PROVIDER_UNAVAILABLE_OR_UNCONFIRMED")

    def test_dispatch_skips_delivery_claimed_by_another_worker(self):
        delivery = SimpleNamespace(
            pk=1,
            status="PENDING",
            attempt_count=0,
            sent_at=None,
            channel=SimpleNamespace(channel_type="EMAIL"),
            save=MagicMock(),
        )
        queryset = MagicMock()
        queryset.select_related.return_value = queryset
        queryset.order_by.return_value = [delivery]
        queryset.update.return_value = 0

        with (
            patch(
                "apps.notifications.tasks.NotificationDelivery.objects.filter",
                return_value=queryset,
            ),
            patch("apps.notifications.tasks.NotificationProviderRegistry.deliver") as deliver,
        ):
            result = dispatch_pending()

        self.assertEqual(result, 0)
        deliver.assert_not_called()
        delivery.save.assert_not_called()
