from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("letters", "0012_letter_download_parse_state"),
    ]

    operations = [
        migrations.CreateModel(
            name="SyncState",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("gap_pending", models.BooleanField(default=False)),
                ("resume_page", models.PositiveIntegerField(default=1)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
    ]
