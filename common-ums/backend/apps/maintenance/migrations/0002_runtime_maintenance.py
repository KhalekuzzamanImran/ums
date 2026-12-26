import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("maintenance", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="maintenanceplan", name="ck_maintenance_interval"
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="trigger_type",
            field=models.CharField(
                choices=[("TIME", "Time"), ("RUNTIME", "Runtime")],
                default="TIME",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="maintenanceplan",
            name="interval_days",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_role",
            field=models.CharField(blank=True, max_length=64),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_threshold",
            field=models.DecimalField(blank=True, decimal_places=6, max_digits=20, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_max_age_seconds",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_max_gap_seconds",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_modulus",
            field=models.DecimalField(blank=True, decimal_places=8, max_digits=24, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_wrap_band",
            field=models.DecimalField(blank=True, decimal_places=8, max_digits=24, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_baseline_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_baseline_value",
            field=models.DecimalField(blank=True, decimal_places=12, max_digits=30, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_accumulated",
            field=models.DecimalField(decimal_places=6, default=0, max_digits=20),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="runtime_last_observed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="maintenanceplan",
            name="evaluation_actor",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="runtime_maintenance_plans",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddConstraint(
            model_name="maintenanceplan",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(trigger_type="TIME", interval_days__range=(1, 365))
                    | models.Q(trigger_type="RUNTIME", interval_days__isnull=True)
                ),
                name="ck_maintenance_interval",
            ),
        ),
    ]
