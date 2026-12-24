import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    """Written by hand: `makemigrations` drops `principal`, and whom each routine runs as with it."""

    dependencies = [
        ("board", "0005_event_change"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RenameField("routine", "principal", "requester"),
        migrations.AlterField(
            "routine",
            "requester",
            models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            "routine", "actor", models.CharField(blank=True, default="", max_length=64)
        ),
    ]
