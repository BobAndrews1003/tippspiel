from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tipping", "0029_multi_tournament_groups")]

    operations = [
        migrations.AlterField(
            model_name="match",
            name="kickoff",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
