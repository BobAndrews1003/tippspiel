import re
import unicodedata

from django.db import migrations


OLD_NAMES = {
    "universidad catolica",
    "universidad catolica del ecuador",
    "cd universidad catolica",
    "cd universidad catolica del ecuador",
}
NEW_NAME = "Universidad Catolica"


def rename_team(value):
    ascii_value = "".join(
        character
        for character in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(character)
    )
    name_key = re.sub(r"[^a-z0-9]+", " ", ascii_value.casefold()).strip()
    return NEW_NAME if name_key in OLD_NAMES else value


def rename_club(apps, schema_editor):
    database = schema_editor.connection.alias
    match_model = apps.get_model("tipping", "Match")
    bonus_model = apps.get_model("tipping", "BonusPrediction")
    tournament_model = apps.get_model("tipping", "Tournament")

    for model, field in (
        (match_model, "home_team"),
        (match_model, "away_team"),
        (bonus_model, "value"),
        (tournament_model, "autumn_champion"),
        (tournament_model, "champion"),
        (tournament_model, "first_coach_sacked"),
        (tournament_model, "top_scorer"),
    ):
        rows = model.objects.using(database)
        values = rows.order_by().values_list(field, flat=True).distinct()
        old_values = [value for value in values if rename_team(value) != value]
        if old_values:
            rows.filter(**{f"{field}__in": old_values}).update(**{field: NEW_NAME})

    tournaments = tournament_model.objects.using(database)
    for tournament_id, value in tournaments.exclude(relegated_teams="").values_list("pk", "relegated_teams"):
        teams = [team.strip() for team in value.split(",")]
        renamed = [rename_team(team) for team in teams]
        if renamed != teams:
            tournaments.filter(pk=tournament_id).update(relegated_teams=", ".join(renamed))


class Migration(migrations.Migration):
    dependencies = [
        ("tipping", "0034_mark_late_delegated_predictions"),
    ]

    operations = [
        migrations.RunPython(rename_club, migrations.RunPython.noop),
    ]
