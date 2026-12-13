from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from apps.notifications.services.delivery import (
    DeliveryProviderError,
    DeliveryProviderUnavailable,
    DeliveryReceipt,
    NotificationProviderRegistry,
)
from apps.notifications.tasks import dispatch_pending
from django.test import SimpleTestCase, override_settings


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

    @override_settings(NOTIFICATION_DELIVERY_ENABLED=True)
    def test_dispatch_skips_delivery_claimed_by_another_worker(self):
        queryset = MagicMock()
        queryset.order_by.return_value.values_list.return_value = [(1, 7)]

        with (
            patch("apps.notifications.tasks.recover_expired_deliveries"),
            patch("apps.notifications.tasks.Tenant.objects.in_bulk", return_value={7: object()}),
            patch("apps.notifications.tasks.platform_operation_allowed", return_value=True),
            patch(
                "apps.notifications.tasks.NotificationDelivery.objects.filter",
                return_value=queryset,
            ),
            patch("apps.notifications.tasks.claim_delivery", return_value=None) as claim,
            patch("apps.notifications.tasks.attempt_delivery") as deliver,
        ):
            self.assertEqual(dispatch_pending(), 0)
        claim.assert_called_once()
        deliver.assert_not_called()

    @override_settings(
        NOTIFICATION_SMTP_ENABLED=True,
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
    )
    def test_smtp_receipt_uses_stable_reference_and_tls_backend(self):
        from uuid import uuid4

        delivery = SimpleNamespace(
            public_id=uuid4(),
            recipient="fixture@example.test",
            subject="Alert",
            body="Fixture",
            channel=SimpleNamespace(channel_type="EMAIL"),
        )
        with (
            patch("apps.notifications.services.smtp.get_connection") as connection,
            patch("apps.notifications.services.smtp.EmailMessage") as message,
        ):
            message.return_value.send.return_value = 1
            receipt = NotificationProviderRegistry.deliver(delivery)
        assert receipt.accepted
        assert str(delivery.public_id) in receipt.provider_reference
        assert message.call_args.kwargs["to"] == [delivery.recipient]
        assert connection.call_args.kwargs["timeout"] == 15
        assert not NotificationProviderRegistry.supports_retry("EMAIL")
