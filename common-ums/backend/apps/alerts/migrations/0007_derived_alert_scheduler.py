import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("alerts", "0006_derived_alert_freshness"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="alertrule",
            name="evaluation_actor",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="derived_alert_rules",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="alertrule",
            name="evaluation_interval_seconds",
            field=models.PositiveSmallIntegerField(default=30),
        ),
        migrations.AddField(
            model_name="alertrule",
            name="next_evaluation_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
    ]
