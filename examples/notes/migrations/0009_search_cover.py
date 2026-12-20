from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("example_notes", "0008_search_fragments")]

    operations = [
        migrations.AddIndex(
            model_name="note",
            index=models.Index(
                name="notes_live_search_cover",
                fields=["organization", "created_at"],
                include=["sysid", "code", "title", "visibility", "owner", "owning_group"],
                condition=models.Q(deleted_at__isnull=True),
            ),
        ),
    ]
