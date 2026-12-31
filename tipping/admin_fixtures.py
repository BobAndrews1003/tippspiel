from datetime import timezone as datetime_timezone

from django import forms
from django.core import signing
from django.core.exceptions import ValidationError
from django.forms import BaseModelFormSet
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import MAX_GOALS, MAX_MATCHDAY, Match, Tournament


FIXTURE_VERSION_FIELDS = (
    "kickoff", "kickoff_is_provisional", "source_status", "result_basis", "home_score", "away_score",
)


class FixtureRoundForm(forms.Form):
    tournament = forms.ModelChoiceField(
        queryset=Tournament.objects.select_related("season").order_by("-season__year", "name"),
        label="Wettbewerb",
    )
    matchday = forms.IntegerField(min_value=1, max_value=MAX_MATCHDAY, label="Spieltag")


class FixtureUpdateForm(forms.ModelForm):
    version = forms.CharField(widget=forms.HiddenInput)
    kickoff = forms.DateTimeField(
        required=False,
        label="Anstoß",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    home_score = forms.IntegerField(min_value=0, max_value=MAX_GOALS, required=False, label="Heim")
    away_score = forms.IntegerField(min_value=0, max_value=MAX_GOALS, required=False, label="Gast")

    class Meta:
        model = Match
        fields = FIXTURE_VERSION_FIELDS
        labels = {"source_status": "Spielstatus", "result_basis": "Wertung"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        match = self.instance
        self.snapshot = {
            "id": match.pk,
            "kickoff": match.kickoff.astimezone(datetime_timezone.utc).isoformat() if match.kickoff else None,
            "kickoff_is_provisional": match.kickoff_is_provisional,
            "source_status": match.source_status,
            "result_basis": match.result_basis,
            "home_score": match.home_score,
            "away_score": match.away_score,
            "result_basis_locked": match.result_basis_locked,
        }
        if self.instance.pk:
            self.initial["version"] = signing.dumps(self.snapshot, salt="tipping.fixture-admin")
        if self.snapshot["result_basis_locked"]:
            self.fields["result_basis"].disabled = True

    def clean_version(self):
        try:
            version = signing.loads(self.cleaned_data["version"], salt="tipping.fixture-admin")
        except signing.BadSignature:
            version = None
        if version != self.snapshot:
            raise ValidationError("Diese Partie wurde inzwischen geändert. Bitte den Spieltag neu laden.")
        return self.cleaned_data["version"]

    def clean_kickoff(self):
        kickoff = self.cleaned_data["kickoff"]
        original = self.instance.kickoff
        if original and kickoff == original.replace(second=0, microsecond=0):
            return original
        return kickoff

    def clean(self):
        data = super().clean()
        home, away = data.get("home_score"), data.get("away_score")
        status = data.get("source_status")
        if (home is None) != (away is None):
            raise forms.ValidationError("Bitte beide Tore eintragen oder beide Felder leeren.")
        if home is not None and status in (Match.SourceStatus.CANCELLED, Match.SourceStatus.POSTPONED):
            raise forms.ValidationError("Abgesagte oder verschobene Partien dürfen kein Endergebnis haben.")
        if status == Match.SourceStatus.FINISHED and home is None:
            raise forms.ValidationError("Für beendete Partien ist ein Endergebnis erforderlich.")
        changed_score = (home, away) != (self.instance.home_score, self.instance.away_score)
        if home is not None and changed_score:
            kickoff = data.get("kickoff")
            if kickoff is None or kickoff > timezone.now():
                raise forms.ValidationError("Ein Endergebnis erfordert einen bereits begonnenen, terminierten Anstoß.")
        if home is not None:
            data["source_status"] = Match.SourceStatus.FINISHED
        return data

    def has_changed(self):
        return any(field != "version" for field in self.changed_data)


class FixtureUpdateFormSet(BaseModelFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return
        ids = [form.instance.pk for form in self.forms]
        if len(ids) != len(set(ids)) or set(ids) != {match.pk for match in self.get_queryset()}:
            raise forms.ValidationError("Der Spieltag hat sich geändert. Bitte neu laden.")


def fixture_changes(before, after):
    changes = []
    old_kickoff = parse_datetime(before["kickoff"]) if before["kickoff"] else None
    if old_kickoff != after.kickoff:
        old = timezone.localtime(old_kickoff).strftime("%d.%m.%Y %H:%M") if old_kickoff else "–"
        new = timezone.localtime(after.kickoff).strftime("%d.%m.%Y %H:%M") if after.kickoff else "–"
        changes.append(f"Anstoß: {old} → {new}")
    old_score = before["home_score"], before["away_score"]
    new_score = after.home_score, after.away_score
    if old_score != new_score:
        old = f"{old_score[0]}:{old_score[1]}" if old_score[0] is not None else "–"
        new = f"{new_score[0]}:{new_score[1]}" if new_score[0] is not None else "–"
        changes.append(f"Ergebnis: {old} → {new}")
    if before["kickoff_is_provisional"] != after.kickoff_is_provisional:
        changes.append("Tippfrist vorläufig" if after.kickoff_is_provisional else "Anstoß bestätigt")
    if before["source_status"] != after.source_status:
        changes.append(f"Status: {Match.SourceStatus(before['source_status']).label} → {after.get_source_status_display()}")
    if before["result_basis"] != after.result_basis:
        changes.append(f"Wertung: {Match.ResultBasis(before['result_basis']).label} → {after.get_result_basis_display()}")
    return changes
