import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0005_notificationroute_template"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationdelivery",
            name="provider_state",
            field=models.CharField(
                choices=[
                    ("QUEUED", "Queued"),
                    ("SUBMITTED", "Submitted"),
                    ("ACCEPTED", "Provider accepted"),
                    ("DELIVERED", "Delivered"),
                    ("FAILED", "Failed"),
                    ("UNKNOWN", "Unknown"),
                ],
                default="QUEUED",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="notificationdelivery",
            name="provider_state_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="NotificationProviderReceipt",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "public_id",
                    models.UUIDField(db_index=True, default=uuid.uuid4, editable=False, unique=True),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("receipt_id", models.CharField(max_length=160)),
                ("payload_digest", models.CharField(max_length=64)),
                (
                    "provider_state",
                    models.CharField(
                        choices=[
                            ("QUEUED", "Queued"),
                            ("SUBMITTED", "Submitted"),
                            ("ACCEPTED", "Provider accepted"),
                            ("DELIVERED", "Delivered"),
                            ("FAILED", "Failed"),
                            ("UNKNOWN", "Unknown"),
                        ],
                        max_length=16,
                    ),
                ),
                ("occurred_at", models.DateTimeField()),
                ("received_at", models.DateTimeField()),
                ("applied", models.BooleanField(default=False)),
                ("outcome", models.CharField(max_length=24)),
                (
                    "channel",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="notifications.notificationchannel",
                    ),
                ),
                (
                    "delivery",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="provider_receipts",
                        to="notifications.notificationdelivery",
                    ),
                ),
            ],
            options={"constraints": []},
        ),
        migrations.AddConstraint(
            model_name="notificationproviderreceipt",
            constraint=models.UniqueConstraint(
                fields=("channel", "receipt_id"), name="uq_provider_receipt_channel_id"
            ),
        ),
    ]
