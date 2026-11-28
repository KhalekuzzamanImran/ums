from dataclasses import dataclass


class DeliveryProviderError(Exception):
    """A configured provider could not confirm delivery acceptance."""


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
    def deliver(cls, delivery):
        channel_type = delivery.channel.channel_type
        provider = cls._providers.get(channel_type)
        if provider is None:
            raise DeliveryProviderUnavailable

        try:
            receipt = provider.send(delivery)
        except Exception:
            raise DeliveryProviderError from None
        if not isinstance(receipt, DeliveryReceipt) or not receipt.accepted:
            raise DeliveryProviderError
        return receipt
