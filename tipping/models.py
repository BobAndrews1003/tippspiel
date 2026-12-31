from __future__ import annotations

import secrets
import warnings
from datetime import datetime
from pathlib import Path
from uuid import uuid4


from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MaxValueValidator,
    MinValueValidator,
    MinLengthValidator,
    RegexValidator,
)
from django.db import models
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from .scoring_config import (
    MAX_SCORING_POINTS,
    STANDARD_SCORING_VALUES,
)
from .team_names import canonical_team_list, canonical_team_name


# ============================================================
# Zentrale Grenzwerte
# ============================================================

MAX_GOALS = 30
MAX_MATCHDAY = 200

JOIN_CODE_LENGTH = 16

MAX_AVATAR_FILE_SIZE = 3 * 1024 * 1024
MAX_AVATAR_WIDTH = 3000
MAX_AVATAR_HEIGHT = 3000

MAX_GROUP_LOGO_FILE_SIZE = 2 * 1024 * 1024
MAX_GROUP_LOGO_WIDTH = 1600
MAX_GROUP_LOGO_HEIGHT = 1600

MAX_GROUP_HERO_FILE_SIZE = 4 * 1024 * 1024
MAX_GROUP_HERO_WIDTH = 2400
MAX_GROUP_HERO_HEIGHT = 1400

ALLOWED_AVATAR_EXTENSIONS = (
    "jpg",
    "jpeg",
    "png",
    "webp",
)

ALLOWED_AVATAR_FORMATS = {
    "JPEG": {
        ".jpg",
        ".jpeg",
    },
    "PNG": {
        ".png",
    },
    "WEBP": {
        ".webp",
    },
}

ALLOWED_GROUP_LOGO_EXTENSIONS = (
    "jpg",
    "jpeg",
    "png",
    "webp",
)

ALLOWED_GROUP_LOGO_FORMATS = {
    "JPEG",
    "PNG",
    "WEBP",
}


BONUS_TYPE_CHOICES = (
    (
        "herbstmeister",
        "Herbstmeister",
    ),
    (
        "meister",
        "Meister",
    ),
    (
        "trainer_first",
        "Erste Trainerentlassung",
    ),
    (
        "topscorer",
        "Torschützenkönig",
    ),
    (
        "relegation1",
        "Absteiger 1",
    ),
    (
        "relegation2",
        "Absteiger 2",
    ),
)

BONUS_TYPE_VALUES = tuple(
    value
    for value, label in BONUS_TYPE_CHOICES
)


# ============================================================
# Avatar-Validierung
# ============================================================

def avatar_upload_path(
    instance,
    filename: str,
) -> str:
    """
    Nur für die Kompatibilität mit der historischen Migration
    0009_userprofile.py vorhanden.

    Die Anwendung bietet keinen Avatar-Upload mehr an.
    """

    user_id = getattr(
        instance,
        "user_id",
        "unknown",
    )

    return (
        f"avatars/user_{user_id}/{filename}"
    )
    
    # Nicht entfernen:
# Wird von der historischen Migration
# 0010_alter_bonusprediction_tournament_and_more.py importiert.
def validate_avatar_file(value) -> None:
    """
    Nur zur Kompatibilität mit historischen Migrationen.

    Im aktuellen UserProfile-Modell existiert kein Avatarfeld mehr.
    Daher findet über diese Funktion kein Datei-Upload statt.
    """

    return None


# ============================================================
# Gruppenlogo-Validierung
# ============================================================

def group_logo_upload_path(
    instance,
    filename: str,
) -> str:
    """Speichert keine vom Nutzer kontrollierten Dateinamen."""

    suffix = Path(filename).suffix.lower()
    group_id = getattr(
        instance,
        "group_id",
        "unknown",
    )

    return (
        f"group-branding/group_{group_id}/"
        f"logo-{uuid4().hex}{suffix}"
    )


def group_hero_upload_path(
    instance,
    filename: str,
) -> str:
    """Speichert Titelbilder unter einem zufälligen Dateinamen."""

    suffix = Path(filename).suffix.lower()
    group_id = getattr(
        instance,
        "group_id",
        "unknown",
    )

    return (
        f"group-branding/group_{group_id}/"
        f"hero-{uuid4().hex}{suffix}"
    )


def _validate_group_image(
    value,
    *,
    max_file_size: int,
    max_width: int,
    max_height: int,
    image_label: str,
) -> None:
    """Begrenzt Größe, Abmessungen und tatsächliches Bildformat."""

    if value.size > max_file_size:
        raise ValidationError(
            f"{image_label} no puede superar "
            f"{max_file_size // (1024 * 1024)} MB."
        )

    original_position = value.tell()

    try:
        value.seek(0)

        with warnings.catch_warnings():
            warnings.simplefilter(
                "error",
                Image.DecompressionBombWarning,
            )

            with Image.open(value) as image:
                image_format = image.format
                width, height = image.size
                image.verify()
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
    ) as exc:
        raise ValidationError(
            "El archivo no es una imagen válida."
        ) from exc
    finally:
        value.seek(original_position)

    if image_format not in ALLOWED_GROUP_LOGO_FORMATS:
        raise ValidationError(
            "Usa un archivo JPG, PNG o WebP."
        )

    if (
        width > max_width
        or height > max_height
    ):
        raise ValidationError(
            f"{image_label} no puede superar "
            f"{max_width} × {max_height} píxeles."
        )


def validate_group_logo(value) -> None:
    _validate_group_image(
        value,
        max_file_size=MAX_GROUP_LOGO_FILE_SIZE,
        max_width=MAX_GROUP_LOGO_WIDTH,
        max_height=MAX_GROUP_LOGO_HEIGHT,
        image_label="El logotipo",
    )


def validate_group_hero(value) -> None:
    _validate_group_image(
        value,
        max_file_size=MAX_GROUP_HERO_FILE_SIZE,
        max_width=MAX_GROUP_HERO_WIDTH,
        max_height=MAX_GROUP_HERO_HEIGHT,
        image_label="La imagen de portada",
    )

# ============================================================
# Zugangscodes
# ============================================================

def generate_join_code(
    length: int = JOIN_CODE_LENGTH,
) -> str:
    """
    Erzeugt einen kryptografisch zufälligen,
    gut lesbaren Gruppencode.

    0/O und 1/I werden ausgelassen, um
    Verwechslungen zu vermeiden.
    """
    alphabet = (
        "23456789"
        "ABCDEFGHJKLMNPQRSTUVWXYZ"
    )

    return "".join(
        secrets.choice(alphabet)
        for _ in range(length)
    )


# ============================================================
# UserProfile
# ============================================================

class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tip_profile",
    )

    tip_reminders_enabled = models.BooleanField(
        default=False,
        help_text=(
            "Der Nutzer erhält Erinnerungen für "
            "noch nicht getippte Spiele."
        ),
    )


    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def __str__(self) -> str:
        return f"Perfil de {self.user}"


# ============================================================
# Season / Tournament
# ============================================================

class Season(models.Model):
    name = models.CharField(
        max_length=80,
    )

    year = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        unique=True,
    )

    is_open_for_groups = models.BooleanField(
        default=True,
        help_text=(
            "Steuert, ob die Saison bei der Erstellung "
            "einer Gruppe angeboten wird."
        ),
    )

    class Meta:
        ordering = (
            "-year",
            "name",
        )

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.name = self.name.strip()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name

class Tournament(models.Model):
    season = models.ForeignKey(
        Season,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="tournaments",
    )

    name = models.CharField(
        max_length=120,
    )

    code = models.SlugField(
        max_length=50,
        blank=True,
        help_text=(
            "Stabiler interner Schlüssel, z. B. ligapro, "
            "copa-ecuador oder copa-de-la-liga."
        ),
    )

    is_selectable = models.BooleanField(
        default=True,
        help_text=(
            "Noch nicht bestätigte oder abgeschlossene Wettbewerbe "
            "können für neue Gruppen ausgeblendet werden."
        ),
    )

    # Ab diesem Zeitpunkt sind Bonustipps gesperrt.
    season_start = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Ab diesem Zeitpunkt sind "
            "Bonustipps gesperrt."
        ),
    )

    # Offizielle Ergebnisse für die Bonuswertung.
    autumn_champion = models.CharField(
        max_length=120,
        blank=True,
    )

    champion = models.CharField(
        max_length=120,
        blank=True,
    )

    first_coach_sacked = models.CharField(
        max_length=120,
        blank=True,
    )

    top_scorer = models.CharField(
        max_length=120,
        blank=True,
    )

    relegated_teams = models.TextField(
        blank=True,
        help_text=(
            "Kommagetrennte Liste der Absteiger."
        ),
    )

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.name = self.name.strip()
        self.autumn_champion = canonical_team_name(self.autumn_champion)
        self.champion = canonical_team_name(self.champion)
        self.first_coach_sacked = canonical_team_name(self.first_coach_sacked)
        self.top_scorer = canonical_team_name(self.top_scorer)
        self.relegated_teams = canonical_team_list(self.relegated_teams)
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name


# ============================================================
# TournamentStage
# ============================================================

class TournamentStage(models.Model):
    class Code(models.TextChoices):
        REGULAR = "regular", "Fase regular"
        HEXAGONAL_FINAL = (
            "hexagonal_final",
            "Hexagonal final",
        )
        CUADRANGULAR = (
            "cuadrangular",
            "Cuadrangular",
        )
        HEXAGONAL_DESCENT = (
            "hexagonal_descenso",
            "Hexagonal de descenso",
        )

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="stages",
    )

    code = models.CharField(
        max_length=32,
        validators=[
            RegexValidator(
                regex=r"^[a-z0-9_]+$",
                message=(
                    "Der Phasenschlüssel darf nur Kleinbuchstaben, "
                    "Zahlen und Unterstriche enthalten."
                ),
            ),
        ],
    )

    name = models.CharField(
        max_length=80,
    )

    sort_order = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(1),
        ],
    )

    round_count = models.PositiveSmallIntegerField(
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_MATCHDAY),
        ],
    )

    class Meta:
        ordering = (
            "tournament_id",
            "sort_order",
            "id",
        )
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "tournament",
                    "code",
                ),
                name="uniq_tournament_stage_code",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    round_count__gte=1,
                    round_count__lte=MAX_MATCHDAY,
                ),
                name="stage_round_count_1_200",
            ),
        ]

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.name = self.name.strip()
        return super().save(*args, **kwargs)

    @property
    def is_regular(self) -> bool:
        return self.code == self.Code.REGULAR

    def __str__(self) -> str:
        return f"{self.name} · {self.tournament.name}"


# ============================================================
# Group
# ============================================================

class Group(models.Model):
    class Plan(models.TextChoices):
        FREE = "free", "Free"
        PLUS = "plus", "Plus"
        CLUB = "club", "Club"

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="groups",
        help_text=(
            "Primärer Wettbewerb für Bonustipps und die "
            "Rückwärtskompatibilität bestehender Gruppen."
        ),
    )

    tournaments = models.ManyToManyField(
        Tournament,
        through="GroupTournamentSelection",
        related_name="selected_by_groups",
    )

    name = models.CharField(
        max_length=120,
    )

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_groups",
    )

    join_code = models.CharField(
        max_length=24,
        unique=True,
        default=generate_join_code,
        validators=[
            MinLengthValidator(12),
        ],
    )

    join_enabled = models.BooleanField(
        default=True,
        help_text=(
            "Controla si nuevos usuarios pueden "
            "unirse mediante el código de acceso."
        ),
    )

    archived_at = models.DateTimeField(null=True, blank=True)

    previous_season_group = models.OneToOneField(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="next_season_group",
    )

    plan = models.CharField(
        max_length=12,
        choices=Plan.choices,
        default=Plan.FREE,
        db_index=True,
        help_text=(
            "Tarif der Gruppe. Bezahlte Tarife werden vorerst "
            "ausschließlich manuell im Admin vergeben."
        ),
    )

    plan_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Optionales Ablaufdatum. Danach gelten automatisch "
            "wieder die Free-Berechtigungen."
        ),
    )

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.name = self.name.strip()

        self.join_code = (
            self.join_code
            .strip()
            .upper()
        )

        result = super().save(
            *args,
            **kwargs,
        )

        # Direkt über ORM oder Admin angelegte Gruppen erhalten
        # automatisch mindestens ihren primären Wettbewerb. Das hält
        # bestehende Tests, Imports und Verwaltungsabläufe kompatibel.
        if self.tournament_id:
            GroupTournamentSelection.objects.get_or_create(
                group_id=self.pk,
                tournament_id=self.tournament_id,
                defaults={"sort_order": 1},
            )

        return result

    def selected_tournament_ids(self) -> list[int]:
        if not self.pk:
            return (
                [self.tournament_id]
                if self.tournament_id
                else []
            )

        tournament_ids = [
            selection.tournament_id
            for selection in self.tournament_selections.all()
        ]

        if not tournament_ids and self.tournament_id:
            return [self.tournament_id]

        return tournament_ids

    def includes_tournament(self, tournament_id: int) -> bool:
        if self.tournament_id == tournament_id:
            return True

        return bool(
            self.pk
            and self.tournament_selections.filter(
                tournament_id=tournament_id,
            ).exists()
        )

    @property
    def competition_names(self) -> str:
        if not self.pk:
            return self.tournament.name

        names = [
            selection.tournament.name
            for selection in self.tournament_selections.all()
        ]

        return ", ".join(names) if names else self.tournament.name

    def rotate_join_code(
        self,
        *,
        save: bool = True,
    ) -> str:
        """
        Erzeugt einen neuen Zugangscode.

        Alte Einladungslinks beziehungsweise
        alte Codes werden dadurch ungültig.
        """
        self.join_code = generate_join_code()

        if save:
            self.save(
                update_fields=[
                    "join_code",
                ],
            )

        return self.join_code

    @property
    def effective_plan(self) -> str:
        from .group_plans import effective_plan_code

        return effective_plan_code(self)

    @property
    def effective_plan_label(self) -> str:
        from .group_plans import get_group_plan

        return get_group_plan(self).name

    def __str__(self) -> str:
        return (
            f"{self.name} "
            f"({self.competition_names})"
        )


class GroupTournamentSelection(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="tournament_selections",
    )

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.PROTECT,
        related_name="group_selections",
    )

    sort_order = models.PositiveSmallIntegerField(
        default=1,
        validators=[MinValueValidator(1)],
    )

    selected_at = models.DateTimeField(
        auto_now_add=True,
    )

    locked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Nach dem ersten Tipp in diesem Wettbewerb darf die "
            "Auswahl nicht mehr entfernt werden."
        ),
    )

    class Meta:
        ordering = (
            "group_id",
            "sort_order",
            "id",
        )
        constraints = [
            models.UniqueConstraint(
                fields=("group", "tournament"),
                name="uniq_group_tournament_selection",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        if (
            self.group_id
            and self.tournament_id
            and self.group.tournament.season_id
            != self.tournament.season_id
        ):
            raise ValidationError(
                {
                    "tournament": (
                        "Todos los campeonatos del grupo deben "
                        "pertenecer a la misma temporada."
                    )
                }
            )

        if self.pk:
            previous = (
                GroupTournamentSelection.objects
                .filter(pk=self.pk)
                .values("tournament_id", "locked_at")
                .first()
            )

            if (
                previous
                and previous["locked_at"] is not None
                and previous["tournament_id"]
                != self.tournament_id
            ):
                raise ValidationError(
                    {
                        "tournament": (
                            "La competición ya tiene pronósticos "
                            "y no puede sustituirse."
                        )
                    }
                )

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.locked_at is not None:
            raise ValidationError(
                "La competición ya tiene pronósticos y no puede eliminarse."
            )

        return super().delete(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.group.name} · {self.tournament.name}"


# ============================================================
# GroupScoringSettings
# ============================================================

class GroupScoringSettings(models.Model):
    group = models.OneToOneField(
        Group,
        on_delete=models.CASCADE,
        related_name="scoring_settings",
    )

    exact_points = models.PositiveSmallIntegerField(
        default=STANDARD_SCORING_VALUES.exact_points,
        validators=[
            MaxValueValidator(MAX_SCORING_POINTS),
        ],
    )

    goal_difference_points = models.PositiveSmallIntegerField(
        default=(
            STANDARD_SCORING_VALUES.goal_difference_points
        ),
        validators=[
            MaxValueValidator(MAX_SCORING_POINTS),
        ],
    )

    tendency_points = models.PositiveSmallIntegerField(
        default=STANDARD_SCORING_VALUES.tendency_points,
        validators=[
            MaxValueValidator(MAX_SCORING_POINTS),
        ],
    )

    incorrect_points = models.PositiveSmallIntegerField(
        default=STANDARD_SCORING_VALUES.incorrect_points,
        validators=[
            MaxValueValidator(MAX_SCORING_POINTS),
        ],
    )

    locked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Wird beim ersten vollständigen Tipp gesetzt. "
            "Danach darf das Punktesystem nicht mehr geändert werden."
        ),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        exact_points__gte=0,
                        exact_points__lte=MAX_SCORING_POINTS,
                        goal_difference_points__gte=0,
                        goal_difference_points__lte=(
                            MAX_SCORING_POINTS
                        ),
                        tendency_points__gte=0,
                        tendency_points__lte=MAX_SCORING_POINTS,
                        incorrect_points__gte=0,
                        incorrect_points__lte=MAX_SCORING_POINTS,
                    )
                ),
                name="group_scoring_points_0_20",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        exact_points__gte=models.F(
                            "goal_difference_points"
                        ),
                    )
                    & models.Q(
                        goal_difference_points__gte=models.F(
                            "tendency_points"
                        ),
                    )
                    & models.Q(
                        tendency_points__gte=models.F(
                            "incorrect_points"
                        ),
                    )
                ),
                name="group_scoring_points_ordered",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        values = (
            self.exact_points,
            self.goal_difference_points,
            self.tendency_points,
            self.incorrect_points,
        )

        if values != tuple(
            sorted(
                values,
                reverse=True,
            )
        ):
            raise ValidationError(
                {
                    "goal_difference_points": (
                        "Los puntos deben descender desde el "
                        "resultado exacto hasta el pronóstico "
                        "incorrecto."
                    ),
                }
            )

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.clean()

        if self.pk:
            previous = (
                GroupScoringSettings.objects
                .filter(pk=self.pk)
                .values(
                    "exact_points",
                    "goal_difference_points",
                    "tendency_points",
                    "incorrect_points",
                    "locked_at",
                )
                .first()
            )

            if (
                previous is not None
                and previous["locked_at"] is not None
                and any(
                    previous[field_name]
                    != getattr(self, field_name)
                    for field_name in (
                        "exact_points",
                        "goal_difference_points",
                        "tendency_points",
                        "incorrect_points",
                    )
                )
            ):
                raise ValidationError(
                    "El sistema de puntuación ya está bloqueado."
                )

        return super().save(
            *args,
            **kwargs,
        )

    @property
    def is_locked(self) -> bool:
        return self.locked_at is not None

    def __str__(self) -> str:
        return (
            f"{self.group.name}: "
            f"{self.exact_points}/"
            f"{self.goal_difference_points}/"
            f"{self.tendency_points}/"
            f"{self.incorrect_points}"
        )


# ============================================================
# GroupBranding
# ============================================================

class GroupBranding(models.Model):
    DEFAULT_PRIMARY_COLOR = "#438CFF"
    DEFAULT_ACCENT_COLOR = "#7257E8"
    DEFAULT_BACKGROUND_COLOR = "#183153"

    class ThemeMode(models.TextChoices):
        DARK = "dark", "Oscuro"
        LIGHT = "light", "Claro"

    class BrandIntensity(models.TextChoices):
        SUBTLE = "subtle", "Sutil"
        NORMAL = "normal", "Normal"
        STRONG = "strong", "Intensa"

    group = models.OneToOneField(
        Group,
        on_delete=models.CASCADE,
        related_name="branding",
    )

    logo = models.ImageField(
        upload_to=group_logo_upload_path,
        max_length=255,
        blank=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=(
                    ALLOWED_GROUP_LOGO_EXTENSIONS
                ),
            ),
            validate_group_logo,
        ],
    )

    hero_image = models.ImageField(
        upload_to=group_hero_upload_path,
        max_length=255,
        blank=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=(
                    ALLOWED_GROUP_LOGO_EXTENSIONS
                ),
            ),
            validate_group_hero,
        ],
    )

    primary_color = models.CharField(
        max_length=7,
        default=DEFAULT_PRIMARY_COLOR,
        validators=[
            RegexValidator(
                regex=r"^#[0-9A-Fa-f]{6}$",
                message="Introduce un color hexadecimal válido.",
            ),
        ],
    )

    accent_color = models.CharField(
        max_length=7,
        default=DEFAULT_ACCENT_COLOR,
        validators=[
            RegexValidator(
                regex=r"^#[0-9A-Fa-f]{6}$",
                message="Introduce un color hexadecimal válido.",
            ),
        ],
    )

    background_color = models.CharField(
        max_length=7,
        default=DEFAULT_BACKGROUND_COLOR,
        validators=[
            RegexValidator(
                regex=r"^#[0-9A-Fa-f]{6}$",
                message="Introduce un color hexadecimal válido.",
            ),
        ],
    )

    theme_mode = models.CharField(
        max_length=8,
        choices=ThemeMode.choices,
        default=ThemeMode.LIGHT,
    )

    brand_intensity = models.CharField(
        max_length=8,
        choices=BrandIntensity.choices,
        default=BrandIntensity.NORMAL,
    )

    welcome_text = models.CharField(
        max_length=280,
        blank=True,
        help_text=(
            "Kurzer Begrüßungstext auf dem Dashboard."
        ),
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.welcome_text = self.welcome_text.strip()
        self.primary_color = self.primary_color.upper()
        self.accent_color = self.accent_color.upper()
        self.background_color = self.background_color.upper()
        return super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"Imagen de marca de {self.group.name}"


# ============================================================
# Match
# ============================================================

class Match(models.Model):
    class SourceStatus(models.TextChoices):
        UNKNOWN = "unknown", "Unbekannt"
        SCHEDULED = "scheduled", "Programmiert"
        LIVE = "live", "Live"
        FINISHED = "finished", "Beendet"
        POSTPONED = "postponed", "Verschoben"
        CANCELLED = "cancelled", "Abgesagt"

    BLOCKED_TIP_STATUSES = (
        SourceStatus.LIVE,
        SourceStatus.FINISHED,
        SourceStatus.POSTPONED,
        SourceStatus.CANCELLED,
    )

    class ResultBasis(models.TextChoices):
        REGULATION = "regulation", "90 minutos"
        EXTRA_TIME = "extra_time", "Incluye prórroga, sin penales"
        PENALTIES = "penalties", "Incluye prórroga y tanda de penales"

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="matches",
    )

    home_team = models.CharField(
        max_length=80,
    )

    away_team = models.CharField(
        max_length=80,
    )

    kickoff = models.DateTimeField(
        null=True,
        blank=True,
    )

    kickoff_is_provisional = models.BooleanField(
        default=False,
        help_text="Vorläufige Tippfrist. Markierung entfernen, sobald der Anstoß feststeht.",
    )

    # Spieltag beziehungsweise "Fecha" aus der CSV.
    matchday = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    stage = models.ForeignKey(
        TournamentStage,
        on_delete=models.RESTRICT,
        null=True,
        blank=True,
        related_name="matches",
        help_text=(
            "Wettbewerbsphase innerhalb der Saison. "
            "Ohne Auswahl wird das Spiel wie ein reguläres "
            "Saisonspiel behandelt."
        ),
    )

    stage_round = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[
            MinValueValidator(1),
            MaxValueValidator(MAX_MATCHDAY),
        ],
        help_text=(
            "Rundennummer innerhalb der Phase. Die globale "
            "Spieltagsnummer bleibt separat erhalten."
        ),
    )

    home_score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    away_score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    result_basis = models.CharField(
        max_length=12,
        choices=ResultBasis.choices,
        default=ResultBasis.REGULATION,
        help_text="Marcador que se usa para puntuar. Con tanda de penales se suman los lanzamientos convertidos.",
    )

    # Live-Werte bleiben bewusst vom Endergebnis getrennt. Dadurch
    # kann die Spieltagsansicht während einer Partie Punkte anzeigen,
    # ohne die Gesamtwertung vor dem Schlusspfiff zu verändern.
    live_home_score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    live_away_score = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    external_source = models.CharField(
        max_length=32,
        blank=True,
        default="",
    )

    external_id = models.CharField(
        max_length=64,
        blank=True,
        default="",
    )

    source_status = models.CharField(
        max_length=16,
        choices=SourceStatus.choices,
        default=SourceStatus.UNKNOWN,
        db_index=True,
    )

    source_synced_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kickoff_is_provisional=False) | models.Q(kickoff__isnull=False),
                name="match_provisional_has_kickoff",
            ),
            # Spieltag muss entweder leer oder positiv sein.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        matchday__isnull=True,
                    )
                    | models.Q(
                        matchday__gte=1,
                        matchday__lte=MAX_MATCHDAY,
                    )
                ),
                name="match_md_positive_or_null",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        stage_round__isnull=True,
                    )
                    | models.Q(
                        stage_round__gte=1,
                        stage_round__lte=MAX_MATCHDAY,
                    )
                ),
                name="match_stage_round_positive_or_null",
            ),

            # Ergebniswerte dürfen nur zwischen
            # 0 und 30 liegen.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        home_score__isnull=True,
                    )
                    | models.Q(
                        home_score__gte=0,
                        home_score__lte=MAX_GOALS,
                    )
                ),
                name="match_home_score_0_30",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        away_score__isnull=True,
                    )
                    | models.Q(
                        away_score__gte=0,
                        away_score__lte=MAX_GOALS,
                    )
                ),
                name="match_away_score_0_30",
            ),

            # Es darf nicht nur ein Teil des
            # Ergebnisses gespeichert werden.
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(
                            home_score__isnull=True,
                        )
                        & models.Q(
                            away_score__isnull=True,
                        )
                    )
                    |
                    (
                        models.Q(
                            home_score__isnull=False,
                        )
                        & models.Q(
                            away_score__isnull=False,
                        )
                    )
                ),
                name="match_result_both_or_none",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        live_home_score__isnull=True,
                        live_away_score__isnull=True,
                    )
                    | models.Q(
                        live_home_score__isnull=False,
                        live_away_score__isnull=False,
                    )
                ),
                name="match_live_result_both_or_none",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        live_home_score__isnull=True,
                    )
                    | models.Q(
                        live_home_score__gte=0,
                        live_home_score__lte=MAX_GOALS,
                    )
                ),
                name="match_live_home_score_0_30",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        live_away_score__isnull=True,
                    )
                    | models.Q(
                        live_away_score__gte=0,
                        live_away_score__lte=MAX_GOALS,
                    )
                ),
                name="match_live_away_score_0_30",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        external_source="",
                        external_id="",
                    )
                    | (
                        ~models.Q(external_source="")
                        & ~models.Q(external_id="")
                    )
                ),
                name="match_external_reference_complete",
            ),

            models.UniqueConstraint(
                fields=(
                    "external_source",
                    "external_id",
                ),
                condition=(
                    ~models.Q(external_source="")
                    & ~models.Q(external_id="")
                ),
                name="uniq_match_external_reference",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "tournament",
                    "matchday",
                ],
                name="match_tournament_md_idx",
            ),

            models.Index(
                fields=[
                    "tournament",
                    "kickoff",
                ],
                name="match_tournament_ko_idx",
            ),

            models.Index(
                fields=[
                    "tournament",
                    "stage",
                    "stage_round",
                ],
                name="match_tourn_stage_round_idx",
            ),

            models.Index(
                fields=[
                    "external_source",
                    "external_id",
                ],
                name="match_external_ref_idx",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        if self.kickoff_is_provisional and self.kickoff is None:
            raise ValidationError({
                "kickoff": "Für eine vorläufige Tippfrist muss ein Datum mit Uhrzeit eingetragen sein.",
            })

        stage_errors = {}

        if self.stage_id is not None:
            if (
                self.tournament_id is not None
                and self.stage.tournament_id
                != self.tournament_id
            ):
                stage_errors["stage"] = (
                    "Die Phase muss zum selben Turnier "
                    "wie das Spiel gehören."
                )

            if self.stage_round is None:
                stage_errors["stage_round"] = (
                    "Für Spiele mit einer Phase muss eine "
                    "Phasenrunde angegeben werden."
                )

            elif self.stage_round > self.stage.round_count:
                stage_errors["stage_round"] = (
                    "Die Phasenrunde darf die konfigurierte "
                    "Rundenzahl der Phase nicht überschreiten."
                )

        elif self.stage_round is not None:
            stage_errors["stage"] = (
                "Für eine Phasenrunde muss eine Phase "
                "ausgewählt werden."
            )

        if stage_errors:
            raise ValidationError(stage_errors)

        if (
            not self.pk
            or not self.tournament_id
        ):
            return

        previous = (
            Match.objects
            .filter(
                pk=self.pk,
            )
            .values("tournament_id", "result_basis", "home_score", "kickoff", "source_status")
            .first()
        )
        if previous is None:
            return

        if previous["tournament_id"] != self.tournament_id and self.predictions.exists():
            raise ValidationError(
                {
                    "tournament": (
                        "Ein Spiel mit vorhandenen "
                        "Tipps kann nicht in ein anderes "
                        "Turnier verschoben werden."
                    ),
                }
            )

        if previous["result_basis"] != self.result_basis and (
            previous["home_score"] is not None
            or previous["source_status"] in (self.SourceStatus.LIVE, self.SourceStatus.FINISHED)
            or (previous["kickoff"] is not None and previous["kickoff"] <= timezone.now())
            or self.predictions.exists()
        ):
            raise ValidationError({
                "result_basis": "La regla queda fija cuando hay un pronóstico o comienza el partido.",
            })

    def save(
        self,
        *args,
        **kwargs,
    ):
        self.home_team = canonical_team_name(self.home_team.strip())
        self.away_team = canonical_team_name(self.away_team.strip())

        # Erzwingt die Turnierkonsistenz auch bei
        # programmatischen Änderungen außerhalb
        # eines Django-Formulars.
        self.clean()

        return super().save(
            *args,
            **kwargs,
        )

    def __str__(self) -> str:
        return (
            f"{self.home_team} "
            f"vs {self.away_team}"
        )

    @property
    def has_result(self) -> bool:
        return (
            self.home_score is not None
            and self.away_score is not None
        )

    @property
    def has_live_score(self) -> bool:
        return (
            self.live_home_score is not None
            and self.live_away_score is not None
        )

    @property
    def is_live(self) -> bool:
        return (
            self.source_status
            == self.SourceStatus.LIVE
            and self.has_live_score
            and not self.has_result
        )

    @property
    def is_locked(self) -> bool:
        return self.is_locked_at(timezone.now())

    def is_locked_at(self, at: datetime) -> bool:
        return (
            self.source_status in self.BLOCKED_TIP_STATUSES
            or self.predictions_visible_at(at)
            or (self.kickoff_is_provisional and self.kickoff is not None and at >= self.kickoff)
        )

    def predictions_visible_at(self, at: datetime) -> bool:
        if self.has_result:
            return True
        if self.source_status in (self.SourceStatus.POSTPONED, self.SourceStatus.CANCELLED):
            return False
        return (
            self.source_status in (self.SourceStatus.LIVE, self.SourceStatus.FINISHED)
            or (not self.kickoff_is_provisional and self.kickoff is not None and at >= self.kickoff)
        )

    @property
    def show_result_basis(self) -> bool:
        return (
            self.result_basis != self.ResultBasis.REGULATION
            or self.tournament.code in {"copa-ecuador", "copa-de-la-liga"}
        )

    @property
    def result_basis_locked(self) -> bool:
        return bool(self.pk and (
            self.has_result
            or self.source_status in (self.SourceStatus.LIVE, self.SourceStatus.FINISHED)
            or (self.kickoff is not None and self.kickoff <= timezone.now())
            or self.predictions.exists()
        ))


# ============================================================
# GroupMembership
# ============================================================

class ActiveGroupMembershipManager(
    models.Manager
):
    """Standardmäßig sind nur aktuelle Mitgliedschaften sichtbar."""

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(is_active=True)
        )


class GroupMembership(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="group_memberships",
    )

    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="memberships",
    )

    is_creator = models.BooleanField(
        default=False,
    )

    is_co_admin = models.BooleanField(
        default=False,
        help_text=(
            "Darf bei einem wirksamen Plus- oder Club-Plan "
            "die laufende Gruppenverwaltung übernehmen."
        ),
    )

    is_active = models.BooleanField(
        default=True,
    )

    removed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    joined_at = models.DateTimeField(
        auto_now_add=True,
    )

    objects = ActiveGroupMembershipManager()
    all_objects = models.Manager()

    class Meta:
        base_manager_name = "all_objects"
        default_manager_name = "objects"

        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "group",
                ],
                name="unique_user_group_membership",
            ),

            # Höchstens eine Mitgliedschaft darf
            # als Ersteller markiert sein.
            models.UniqueConstraint(
                fields=[
                    "group",
                ],
                condition=models.Q(
                    is_creator=True,
                ),
                name="one_creator_per_group",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(is_creator=False)
                    | models.Q(is_co_admin=False)
                ),
                name="creator_is_not_group_co_admin",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(is_active=True)
                    | models.Q(is_co_admin=False)
                ),
                name="inactive_membership_is_not_co_admin",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "group",
                    "user",
                ],
                name="membership_group_user_idx",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        if (
            self.is_creator
            and self.group_id
            and self.user_id
            and self.group.owner_id
            != self.user_id
        ):
            raise ValidationError(
                {
                    "is_creator": (
                        "Solo el propietario del "
                        "grupo puede estar marcado "
                        "como creador."
                    ),
                }
            )

        if self.is_creator and self.is_co_admin:
            raise ValidationError(
                {
                    "is_co_admin": (
                        "El propietario no necesita el rol de "
                        "coadministrador."
                    ),
                }
            )

        if not self.is_active and self.is_co_admin:
            raise ValidationError(
                {
                    "is_co_admin": (
                        "Una membresía inactiva no puede conservar "
                        "el rol de coadministrador."
                    ),
                }
            )

    def save(
        self,
        *args,
        **kwargs,
    ):
        # Django ruft clean() bei save() normalerweise
        # nicht automatisch auf.
        self.clean()

        return super().save(
            *args,
            **kwargs,
        )

    def __str__(self) -> str:
        return (
            f"{self.user} -> {self.group}"
        )


# ============================================================
# Prediction
# ============================================================

class Prediction(models.Model):
    class ScoreCategory(models.TextChoices):
        EXACT = "exact", "Resultado exacto"
        GOAL_DIFFERENCE = (
            "goal_difference",
            "Diferencia correcta",
        )
        TENDENCY = "tendency", "Tendencia correcta"
        INCORRECT = "incorrect", "Pronóstico incorrecto"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="predictions",
    )

    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="predictions",
    )

    match = models.ForeignKey(
        Match,
        on_delete=models.CASCADE,
        related_name="predictions",
    )

    pred_home = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    pred_away = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
    )

    # null = noch nicht ausgewertet
    # 0–20 = bereits ausgewerteter Tipp
    points = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[
            MaxValueValidator(MAX_SCORING_POINTS),
        ],
        help_text=(
            "Berechnete Punkte für diesen Tipp."
        ),
    )

    score_category = models.CharField(
        max_length=20,
        choices=ScoreCategory.choices,
        null=True,
        blank=True,
        help_text=(
            "Trefferkategorie unabhängig von der konfigurierten Punktzahl."
        ),
    )

    scored_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "group",
                    "match",
                ],
                name="unique_prediction",
            ),

            # Ein Tipp besteht entweder aus zwei Werten
            # oder aus gar keinem Wert.
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(
                            pred_home__isnull=True,
                        )
                        & models.Q(
                            pred_away__isnull=True,
                        )
                    )
                    |
                    (
                        models.Q(
                            pred_home__isnull=False,
                        )
                        & models.Q(
                            pred_away__isnull=False,
                        )
                    )
                ),
                name="prediction_scores_both_or_none",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        pred_home__isnull=True,
                    )
                    | models.Q(
                        pred_home__gte=0,
                        pred_home__lte=MAX_GOALS,
                    )
                ),
                name="prediction_home_0_30",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        pred_away__isnull=True,
                    )
                    | models.Q(
                        pred_away__gte=0,
                        pred_away__lte=MAX_GOALS,
                    )
                ),
                name="prediction_away_0_30",
            ),

            models.CheckConstraint(
                condition=(
                    models.Q(
                        points__isnull=True,
                    )
                    | models.Q(
                        points__gte=0,
                        points__lte=MAX_SCORING_POINTS,
                    )
                ),
                name="prediction_points_0_20",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "group",
                    "match",
                ],
                name="prediction_group_match_idx",
            ),

            models.Index(
                fields=[
                    "group",
                    "user",
                ],
                name="prediction_group_user_idx",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        errors = {}

        # Ein Tipp darf nur ein Spiel aus einem der für die
        # Gruppe ausgewählten Wettbewerbe betreffen.
        if (
            self.group_id
            and self.match_id
            and not self.group.includes_tournament(
                self.match.tournament_id
            )
        ):
            errors["match"] = (
                "El partido no pertenece al "
                "campeonato seleccionado por este grupo."
            )

        # Nur tatsächliche Gruppenmitglieder dürfen
        # Tipps für die Gruppe besitzen.
        if (
            self.user_id
            and self.group_id
            and not GroupMembership.objects.filter(
                user_id=self.user_id,
                group_id=self.group_id,
            ).exists()
        ):
            errors["group"] = (
                "El usuario no pertenece "
                "a este grupo."
            )

        if errors:
            raise ValidationError(errors)

    def save(
        self,
        *args,
        **kwargs,
    ):
        # Erzwingt die gruppenübergreifenden
        # Konsistenzprüfungen auch bei update_or_create().
        self.clean()

        result = super().save(
            *args,
            **kwargs,
        )

        if (
            self.group_id
            and self.match_id
            and self.pred_home is not None
            and self.pred_away is not None
        ):
            GroupTournamentSelection.objects.filter(
                group_id=self.group_id,
                tournament_id=self.match.tournament_id,
                locked_at__isnull=True,
            ).update(
                locked_at=timezone.now(),
            )

        return result

    def __str__(self) -> str:
        return (
            f"{self.user}: {self.match} "
            f"({self.pred_home}:{self.pred_away})"
        )


class DelegatedPredictionChange(models.Model):
    actor = models.ForeignKey(
        GroupMembership,
        on_delete=models.SET_NULL,
        null=True,
        related_name="recorded_prediction_changes",
    )
    participant = models.ForeignKey(
        GroupMembership,
        on_delete=models.CASCADE,
        related_name="delegated_prediction_changes",
    )
    match = models.ForeignKey(
        Match,
        on_delete=models.CASCADE,
        related_name="delegated_prediction_changes",
    )
    previous_home = models.PositiveSmallIntegerField(null=True, blank=True)
    previous_away = models.PositiveSmallIntegerField(null=True, blank=True)
    new_home = models.PositiveSmallIntegerField()
    new_away = models.PositiveSmallIntegerField()
    entered_after_deadline = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at", "-pk")

    @property
    def previous_score(self):
        if self.previous_home is None:
            return "—"
        return f"{self.previous_home}:{self.previous_away}"

    @property
    def new_score(self):
        return f"{self.new_home}:{self.new_away}"


# ============================================================
# BonusPrediction
# ============================================================

class BonusPrediction(models.Model):
    BONUS_TYPES = BONUS_TYPE_CHOICES

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="bonus_predictions",
    )

    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="bonus_predictions",
    )

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="bonus_predictions",
        editable=False,
    )

    bonus_type = models.CharField(
        max_length=50,
        choices=BONUS_TYPE_CHOICES,
    )

    value = models.CharField(
        max_length=120,
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "group",
                    "bonus_type",
                ],
                name=(
                    "unique_bonus_prediction_per_group"
                ),
            ),

            # Verhindert unbekannte Bonusarten auch
            # bei direkter Datenbankmanipulation.
            models.CheckConstraint(
                condition=models.Q(
                    bonus_type__in=BONUS_TYPE_VALUES,
                ),
                name="bonus_type_is_valid",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "group",
                    "tournament",
                    "user",
                ],
                name="bonus_group_tourn_user_idx",
            ),
        ]

    def clean(self) -> None:
        super().clean()

        errors = {}

        if (
            self.group_id
            and self.tournament_id
            and self.group.tournament_id
            != self.tournament_id
        ):
            errors["tournament"] = (
                "El torneo debe coincidir con "
                "el torneo del grupo."
            )

        if (
            self.user_id
            and self.group_id
            and not GroupMembership.objects.filter(
                user_id=self.user_id,
                group_id=self.group_id,
            ).exists()
        ):
            errors["group"] = (
                "El usuario no pertenece "
                "a este grupo."
            )

        if not self.value.strip():
            errors["value"] = (
                "La respuesta no puede estar vacía."
            )

        if errors:
            raise ValidationError(errors)

    def save(
        self,
        *args,
        **kwargs,
    ):
        # Das Turnier wird immer aus der Gruppe
        # übernommen. Dadurch können keine
        # widersprüchlichen Kombinationen entstehen.
        if self.group_id:
            self.tournament_id = (
                self.group.tournament_id
            )

        self.value = canonical_team_name(self.value.strip())

        self.clean()

        return super().save(
            *args,
            **kwargs,
        )

    def __str__(self) -> str:
        return (
            f"{self.user} – "
            f"{self.bonus_type}: "
            f"{self.value}"
        )
        
        
class MatchdayScore(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="matchday_scores",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tip_matchday_scores",
    )

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="matchday_scores",
        help_text=(
            "Wettbewerb, zu dem dieser Spieltag gehört. Null bleibt "
            "nur für historische Kompatibilität zulässig."
        ),
    )

    matchday = models.PositiveSmallIntegerField()

    round_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Erster Anstoß dieses Wettbewerbsspieltags; dient der "
            "chronologischen kombinierten Rangentwicklung."
        ),
    )

    points = models.PositiveIntegerField(
        default=0,
    )

    exact_predictions = models.PositiveIntegerField(
        default=0,
    )

    cumulative_points = models.PositiveIntegerField(
        default=0,
    )

    cumulative_matchday_wins = (
        models.PositiveIntegerField(
            default=0,
        )
    )

    rank = models.PositiveIntegerField(
        null=True,
        blank=True,
    )

    rank_change = models.SmallIntegerField(
        null=True,
        blank=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "group",
                    "user",
                    "tournament",
                    "matchday",
                ],
                condition=models.Q(
                    tournament__isnull=False,
                ),
                name="uniq_group_user_tournament_matchday",
            ),
            models.UniqueConstraint(
                fields=[
                    "group",
                    "user",
                    "matchday",
                ],
                condition=models.Q(
                    tournament__isnull=True,
                ),
                name="uniq_legacy_group_user_matchday",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "group",
                    "tournament",
                    "matchday",
                    "rank",
                ],
                name="score_group_tourn_md_rank_idx",
            ),
            models.Index(
                fields=[
                    "group",
                    "user",
                    "tournament",
                    "matchday",
                ],
                name="score_group_user_tourn_md_idx",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.tournament_id is None and self.group_id:
            self.tournament_id = self.group.tournament_id

        return super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.group_id} · "
            f"{self.user_id} · "
            f"Spieltag {self.matchday}"
        )


class GroupStanding(models.Model):
    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="standings",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tip_group_standings",
    )

    match_points = models.PositiveIntegerField(
        default=0,
    )

    bonus_points = models.PositiveIntegerField(
        default=0,
    )

    total_points = models.PositiveIntegerField(
        default=0,
    )

    exact_predictions = models.PositiveIntegerField(
        default=0,
    )

    matchday_wins = models.PositiveIntegerField(
        default=0,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "group",
                    "user",
                ],
                name="uniq_group_user_standing",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "group",
                    "-total_points",
                    "-matchday_wins",
                    "user",
                ],
                name="standing_group_total_win_idx",
            ),

            models.Index(
                fields=[
                    "group",
                    "-match_points",
                    "-matchday_wins",
                    "user",
                ],
                name="standing_group_match_win_idx",
            ),
        ]

    def __str__(self):
        return (
            f"{self.group_id} · "
            f"{self.user_id} · "
            f"{self.total_points} Punkte"
        )


class TipReminderDelivery(models.Model):
    """
    Reserviert und protokolliert Tipperinnerungen pro Nutzer, Gruppe und Spiel.
    """

    class Status(models.TextChoices):
        RESERVED = "reserved", "Versand unbestätigt"
        SENT = "sent", "Versendet"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tip_reminder_deliveries",
    )

    group = models.ForeignKey(
        Group,
        on_delete=models.CASCADE,
        related_name="tip_reminder_deliveries",
    )

    match = models.ForeignKey(
        Match,
        on_delete=models.CASCADE,
        related_name="tip_reminder_deliveries",
    )

    sent_at = models.DateTimeField(
        auto_now_add=True,
    )

    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.SENT,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=[
                    "user",
                    "group",
                    "match",
                ],
                name="uniq_tip_reminder_delivery",
            ),
        ]

        indexes = [
            models.Index(
                fields=[
                    "match",
                    "sent_at",
                ],
                name="reminder_match_sent_idx",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"{self.user_id} · "
            f"{self.group_id} · "
            f"{self.match_id}"
        )


class AccountRetentionNotice(models.Model):
    """
    Versandstatus der Warnungen vor einer Kontolöschung.

    Pro Konto wird nur der aktuelle Inaktivitätszyklus gehalten.
    Ein erfolgreicher Login entfernt diesen Datensatz wieder.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="account_retention_notice",
    )

    inactivity_since = models.DateTimeField()

    first_warning_claimed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    first_warning_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    final_warning_claimed_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    final_warning_sent_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        final_warning_sent_at__isnull=True,
                    )
                    |
                    models.Q(
                        first_warning_sent_at__isnull=False,
                    )
                ),
                name="retention_final_requires_first",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"Kontowarnung für User {self.user_id} "
            f"seit {self.inactivity_since}"
        )

class StandingRebuildJob(models.Model):
    """
    Dauerhafter Auftrag zur Neuberechnung der vorberechneten
    Ranglistendaten eines Turniers.

    Mehrere noch nicht gestartete Aufträge desselben Turniers
    können zusammengeführt werden.
    """

    class Status(models.TextChoices):
        PENDING = (
            "pending",
            "Ausstehend",
        )
        RUNNING = (
            "running",
            "Wird verarbeitet",
        )
        COMPLETED = (
            "completed",
            "Abgeschlossen",
        )
        FAILED = (
            "failed",
            "Fehlgeschlagen",
        )

    tournament = models.ForeignKey(
        Tournament,
        on_delete=models.CASCADE,
        related_name="standing_rebuild_jobs",
    )

    # Spieltage, deren MatchdayScore neu aufgebaut werden muss.
    affected_matchdays = models.JSONField(
        default=list,
    )

    # Noch vorhandene Spiele, deren Prediction.points vor dem
    # Tabellen-Rebuild neu berechnet werden müssen.
    match_ids = models.JSONField(
        default=list,
    )

    # Leere Liste bedeutet: alle Gruppen des Turniers.
    # Andernfalls werden nur die angegebenen Gruppen
    # aktualisiert.
    group_ids = models.JSONField(
        default=list,
    )

    rebuild_bonus = models.BooleanField(
        default=False,
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )

    attempts = models.PositiveIntegerField(
        default=0,
    )

    processed_groups = models.PositiveIntegerField(
        default=0,
    )

    last_error = models.TextField(
        blank=True,
        default="",
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
    )

    updated_at = models.DateTimeField(
        auto_now=True,
    )

    started_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    finished_at = models.DateTimeField(
        null=True,
        blank=True,
    )

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "status",
                    "created_at",
                ],
                name="job_status_created_idx",
            ),
            models.Index(
                fields=[
                    "tournament",
                    "status",
                ],
                name="job_tournament_status_idx",
            ),
        ]

        ordering = [
            "created_at",
            "id",
        ]

    def __str__(self):
        return (
            f"Job {self.id} · "
            f"Turnier {self.tournament_id} · "
            f"{self.status}"
        )
