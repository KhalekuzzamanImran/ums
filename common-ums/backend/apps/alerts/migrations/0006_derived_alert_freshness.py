from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0005_trap_clear_oid")]

    operations = [
        migrations.AddField(
            model_name="alertrule",
            name="max_age_seconds",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
    ]
