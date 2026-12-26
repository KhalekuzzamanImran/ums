from dataclasses import dataclass

from django.conf import settings


class DeliveryProviderError(Exception):
    """A configured provider could not confirm delivery acceptance."""


class RetryableDeliveryError(DeliveryProviderError):
    """An adapter reports a retryable transport failure."""


class DeliveryProviderUnavailable(DeliveryProviderError):
    """No adapter is registered for the selected channel type."""


@dataclass(frozen=True)
class DeliveryReceipt:
    accepted: bool
    provider_reference: str = ""


class NotificationProviderRegistry:
    """Code-owned registry for delivery adapters; tenant config selects a channel."""

    _providers = {}

    @classmethod
    def register(cls, channel_type, provider):
        cls._providers[channel_type] = provider

    @classmethod
    def unregister(cls, channel_type):
        cls._providers.pop(channel_type, None)

    @classmethod
    def supports_retry(cls, channel_type):
        return channel_type == "WEB" or (
            getattr(cls._providers.get(channel_type), "supports_idempotency", False) is True
        )

    @classmethod
    def deliver(cls, delivery):
        channel_type = delivery.channel.channel_type
        if channel_type == "WEB":
            return DeliveryReceipt(accepted=True, provider_reference=str(delivery.public_id))
        provider = cls._providers.get(channel_type)
        if provider is None and channel_type == "EMAIL" and settings.NOTIFICATION_SMTP_ENABLED:
            from apps.notifications.services.smtp import SmtpNotificationProvider

            provider = SmtpNotificationProvider
        if provider is None:
            raise DeliveryProviderUnavailable

        try:
            receipt = provider.send(delivery)
        except (RetryableDeliveryError, DeliveryProviderUnavailable):
            raise
        except Exception:
            raise DeliveryProviderError from None
        if (
            not isinstance(receipt, DeliveryReceipt)
            or receipt.accepted is not True
            or not isinstance(receipt.provider_reference, str)
            or not 1 <= len(receipt.provider_reference) <= 160
            or not receipt.provider_reference.isprintable()
        ):
            raise DeliveryProviderError
        return receipt
