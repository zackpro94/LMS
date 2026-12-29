import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("letters", "0041_due_reminders_weekly_summary"),
    ]

    operations = [
        migrations.AddField(
            model_name="letter",
            name="external_ref",
            field=models.CharField(
                blank=True,
                help_text='Set when another app registered this letter through the API ("<api key id>:<that app\'s letter id>"). Lets a repeated request return the same reference number.',
                max_length=150,
                null=True,
                unique=True,
            ),
        ),
        migrations.CreateModel(
            name="ApiKey",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(help_text="Which app uses this key", max_length=100)),
                ("prefix", models.CharField(editable=False, max_length=16, unique=True)),
                ("key_hash", models.CharField(editable=False, max_length=64, unique=True)),
                ("is_active", models.BooleanField(default=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("last_used_at", models.DateTimeField(blank=True, editable=False, null=True)),
                (
                    "acting_user",
                    models.ForeignKey(
                        help_text='Recorded as "created by" on letters registered with this key',
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="api_keys",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "department",
                    models.ForeignKey(
                        help_text="Letters registered with this key go to this department",
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="api_keys",
                        to="letters.department",
                    ),
                ),
            ],
            options={"ordering": ["name"], "verbose_name": "API key"},
        ),
    ]
