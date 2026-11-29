from apps.notifications.services.delivery import DeliveryProviderUnavailable, DeliveryReceipt
from django.conf import settings
from django.core.mail import EmailMessage, get_connection


class SmtpNotificationProvider:
    supports_idempotency = False

    @staticmethod
    def send(delivery):
        backend = "django.core.mail.backends.smtp.EmailBackend"
        if backend != settings.EMAIL_BACKEND or settings.EMAIL_USE_SSL == settings.EMAIL_USE_TLS:
            raise DeliveryProviderUnavailable("A TLS-enabled SMTP backend is required.")
        reference = f"<{delivery.public_id}@common-ums.invalid>"
        connection = get_connection(backend=backend, timeout=15)
        email = EmailMessage(
            subject=delivery.subject,
            body=delivery.body,
            to=[delivery.recipient],
            headers={"Message-ID": reference},
            connection=connection,
        )
        return DeliveryReceipt(accepted=email.send() == 1, provider_reference=reference)
