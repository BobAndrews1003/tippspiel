from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tipping", "0035_rename_universidad_catolica"),
    ]

    operations = [
        migrations.AddField(
            model_name="match",
            name="kickoff_is_provisional",
            field=models.BooleanField(
                default=False,
                help_text="Vorläufige Tippfrist. Markierung entfernen, sobald der Anstoß feststeht.",
            ),
        ),
        migrations.AddConstraint(
            model_name="match",
            constraint=models.CheckConstraint(
                condition=models.Q(kickoff_is_provisional=False) | models.Q(kickoff__isnull=False),
                name="match_provisional_has_kickoff",
            ),
        ),
    ]
