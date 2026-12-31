import re
import unicodedata


UNIVERSIDAD_CATOLICA = "Universidad Catolica"

UNIVERSIDAD_CATOLICA_ALIASES = {
    "universidad catolica",
    "universidad catolica del ecuador",
    "cd universidad catolica",
    "cd universidad catolica del ecuador",
}


def team_name_key(value: str) -> str:
    ascii_value = "".join(
        character
        for character in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(character)
    )
    return re.sub(r"[^a-z0-9]+", " ", ascii_value.casefold()).strip()


def canonical_team_name(value: str) -> str:
    if team_name_key(value) in UNIVERSIDAD_CATOLICA_ALIASES:
        return UNIVERSIDAD_CATOLICA
    return value


def canonical_team_list(value: str) -> str:
    teams = [team.strip() for team in value.split(",")]
    renamed = [canonical_team_name(team) for team in teams]
    return ", ".join(renamed) if renamed != teams else value
