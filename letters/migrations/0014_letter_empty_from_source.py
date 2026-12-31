from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("letters", "0013_syncstate")]
    operations = [
        migrations.AlterField(
            model_name="letter", name="detail_status",
            field=models.CharField(
                choices=[("pending", "pending"), ("skipped", "skipped"), ("done", "done"),
                         ("failed", "failed"), ("empty_from_source", "empty_from_source")],
                db_index=True, default="pending", max_length=20)),
        migrations.AlterField(
            model_name="letter", name="download_status",
            field=models.CharField(
                choices=[("pending", "pending"), ("skipped", "skipped"),
                         ("downloaded", "downloaded"), ("failed", "failed")],
                db_index=True, default="pending", max_length=20)),
        migrations.AlterField(
            model_name="letter", name="parse_status",
            field=models.CharField(
                choices=[("pending", "pending"), ("skipped", "skipped"), ("done", "done"),
                         ("failed", "failed"), ("empty_from_source", "empty_from_source")],
                db_index=True, default="pending", max_length=20)),
    ]
