from django.db import migrations, models
from django.db.models.expressions import RawSQL

TABLES = [
    ("numerictelemetry", "telemetry_numeric"),
    ("statetelemetry", "telemetry_state"),
]


def swap_keys(schema_editor, *, forward):
    if schema_editor.connection.vendor != "postgresql":
        raise RuntimeError("Historical telemetry key migration requires PostgreSQL.")
    quote = schema_editor.quote_name
    expected = ("id",) if forward else ("observed_at", "id")
    replacement = ("observed_at", "id") if forward else ("id",)
    with schema_editor.connection.cursor() as cursor:
        for _, table in TABLES:
            cursor.execute(f"LOCK TABLE {quote(table)} IN ACCESS EXCLUSIVE MODE")
        if not forward:
            cursor.execute(
                "SELECT to_regclass('timescaledb_information.hypertables') IS NOT NULL"
            )
            if cursor.fetchone()[0]:
                cursor.execute(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM timescaledb_information.hypertables
                        WHERE hypertable_schema = current_schema()
                          AND hypertable_name = ANY(%s)
                    )
                    """,
                    [[table for _, table in TABLES]],
                )
                if cursor.fetchone()[0]:
                    raise RuntimeError(
                        "Historical key reversal after hypertable conversion requires a restore."
                    )
        for _, table in TABLES:
            cursor.execute(
                """
                SELECT c.conname, array_agg(a.attname ORDER BY key.ordinality)
                FROM pg_constraint c
                CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY AS key(attnum, ordinality)
                JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = key.attnum
                WHERE c.conrelid = to_regclass(%s) AND c.contype = 'p'
                GROUP BY c.conname
                """,
                [table],
            )
            existing = cursor.fetchone()
            if existing is None or tuple(existing[1]) != expected:
                raise RuntimeError(f"Unexpected primary key on {table}.")
            cursor.execute("SELECT pg_get_serial_sequence(%s, 'id')", [table])
            if cursor.fetchone()[0] is None:
                raise RuntimeError(f"Missing id generator on {table}.")
            columns = ", ".join(quote(column) for column in replacement)
            constraint = quote(existing[0])
            cursor.execute(
                f"ALTER TABLE {quote(table)} DROP CONSTRAINT {constraint}, "
                f"ADD CONSTRAINT {constraint} PRIMARY KEY ({columns})"
            )


def forwards(apps, schema_editor):
    swap_keys(schema_editor, forward=True)


def backwards(apps, schema_editor):
    swap_keys(schema_editor, forward=False)


class Migration(migrations.Migration):
    dependencies = [
        ("telemetry", "0003_latestnumerictelemetry_observed_tenant_id_and_more"),
    ]
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(forwards, backwards)],
            state_operations=[
                operation
                for model, table in TABLES
                for operation in (
                    migrations.AlterField(
                        model_name=model,
                        name="id",
                        field=models.BigIntegerField(
                            editable=False,
                            db_default=RawSQL(
                                f"nextval(pg_get_serial_sequence('{table}', 'id')::regclass)", ()
                            ),
                        ),
                    ),
                    migrations.AddField(
                        model_name=model,
                        name="pk",
                        field=models.CompositePrimaryKey("observed_at", "id", serialize=False),
                    ),
                )
            ],
        )
    ]
