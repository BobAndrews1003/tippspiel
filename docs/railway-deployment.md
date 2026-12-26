# Puntero erstmals auf Railway bereitstellen

Diese Anleitung richtet eine neue, zunächst private Testumgebung ein.
Die lokale SQLite-Datenbank, lokale Bilder und die lokale `.env` werden
nicht hochgeladen. Railway erhält eine leere PostgreSQL-Datenbank; das
Schema und der reguläre Spielplan der LigaPro 2027 werden beim ersten Web-Deployment
automatisch aufgebaut.

## 1. Voraussetzungen prüfen

Die Railway-Infrastruktur liegt in `.railway/railway.ts`. Dafür werden
Railway CLI 5.42.1 oder neuer und Node.js 22 oder neuer benötigt. Auf
einem Apple-Silicon-Mac wird Node 22 für das aktuelle Terminal so
bereitgestellt:

```sh
brew install node@22
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
railway upgrade
railway --version
node --version
npm --prefix .railway ci
npm --prefix .railway run check
```

Die CLI muss mindestens `5.42.1`, Node mindestens `v22` ausgeben. Die
Django-Anwendung selbst wird weiterhin ausschließlich als Python-Projekt
gebaut; die Node-Abhängigkeiten liegen deshalb isoliert unter `.railway/`.

## 2. Railway anmelden und Projekt erstellen

```sh
cd /Users/pascaldierkes/tippspiel
railway login
railway init
```

Als Projektname wird `Puntero` verwendet. Danach öffnet `railway open`
das verbundene Projekt im Browser. Falls Railway beim Verbinden der
GitHub-Quelle danach fragt, erhält die Railway GitHub App Zugriff auf
`BobAndrews1003/tippspiel`.

Prüfe mit `railway status`, dass das neue Projekt verbunden ist. Der
Infrastrukturplan dieser Anleitung ist für eine leere Umgebung ausgelegt.

## 3. Shared Variables vorbereiten

Im Railway-Dashboard für die Umgebung `production` folgende Shared
Variables anlegen:

| Variable | Wert vor dem ersten Apply |
| --- | --- |
| `SECRET_KEY` | mindestens 50 zufällige Zeichen |
| `ALLOWED_HOSTS` | `.railway.internal,.up.railway.app,healthcheck.railway.app` |
| `CSRF_TRUSTED_ORIGINS` | `https://placeholder.invalid` |
| `PUBLIC_BASE_URL` | `https://placeholder.invalid` |
| `RESEND_API_KEY` | Resend-API-Key mit Sendeberechtigung; Versand läuft über HTTPS |
| `DEFAULT_FROM_EMAIL` | zunächst `Puntero <onboarding@resend.dev>` |

Der Secret Key wird lokal erzeugt und ausschließlich in Railway
eingetragen:

```sh
python -c 'import secrets; print(secrets.token_urlsafe(64))'
```

Die drei Domainwerte sind nur Bootstrap-Werte. Zu diesem Zeitpunkt gibt
es noch keine öffentliche Adresse und damit auch keinen öffentlichen
Nutzerverkehr.

## 4. Infrastrukturplan prüfen

```sh
railway config plan
```

Der Plan darf ausschließlich folgende neuen Ressourcen enthalten:

- `web`,
- `standing-worker`,
- `Postgres`,
- `Redis`,
- `puntero-media`.

Web, Worker, PostgreSQL und Redis laufen gemeinsam in US West
(`us-west2`). Der Medien-Bucket liegt in US East (`iad`). Der
Bucket-Standort kann nach seiner Erstellung nicht geändert werden.
Zeigt der Plan Löschungen oder andere unerwartete Änderungen, wird er
nicht angewendet.

## 5. Ressourcen anlegen

```sh
railway config apply
```

Der Apply erstellt die fünf Ressourcen, verbindet Web und Worker mit
`BobAndrews1003/tippspiel` auf dem Branch
`release/readiness-audit` und setzt alle nicht geheimen Variablen sowie
PostgreSQL-, Redis- und Bucket-Referenzen.

Der Webservice führt vor jedem Deployment nacheinander aus:

```sh
python manage.py check --deploy --fail-level ERROR
python manage.py migrate --noinput
python manage.py import_ligapro_2027 --apply
```

Der Worker führt keine Migration parallel aus. Er wartet, bis das
Datenbankschema des Webservice aktuell ist.

## 6. Öffentliche Testadresse erzeugen

Im Railway-Dashboard `web` öffnen und unter `Settings` → `Networking`
`Generate Domain` auswählen. Die Adresse sieht beispielsweise so aus:

```text
puntero-production.up.railway.app
```

Danach die drei Shared Variables exakt ersetzen:

```env
ALLOWED_HOSTS=puntero-production.up.railway.app,healthcheck.railway.app
CSRF_TRUSTED_ORIGINS=https://puntero-production.up.railway.app
PUBLIC_BASE_URL=https://puntero-production.up.railway.app
```

`ALLOWED_HOSTS` enthält kein Schema; die anderen beiden Werte enthalten
`https://`. Anschließend Web und Worker neu deployen. Nur `web` erhält
eine öffentliche Domain.

## 7. Erstes Deployment kontrollieren

Die Web-Logs müssen in dieser Reihenfolge einen erfolgreichen
Produktionscheck, Migrationen, den Import der 240 regulären Partien für 2027,
`collectstatic`, Gunicorn und einen erfolgreichen `/health/`-Check zeigen.
Die Worker-Logs müssen anschließend ein aktuelles Schema und den gestarteten
Standing-Worker melden.

## 8. Administratorkonto erstellen

Den exakten SSH-Befehl kann man im Dashboard über das Kontextmenü von
`web` kopieren. Alternativ nach Auswahl des Service:

```sh
railway service web
railway ssh
python manage.py createsuperuser
exit
```

Der Adminbereich liegt danach unter `/admin/` der Railway-Domain.

## 9. Speicher und Datenbestand prüfen

In einer SSH-Sitzung des Webservice:

```sh
python manage.py check_media_storage
python manage.py import_ligapro_2027
```

Der Speichertest muss Schreiben, Lesen und Löschen bestätigen.
Der Spielplan-Prüfmodus muss 240 Partien und beim unveränderten CSV
`Neu: 0` melden. In der Spielansicht haben die acht Partien der ersten
Fecha eine Uhrzeit. Spätere Anstöße werden nach Bestätigung ergänzt.
Der automatische LigaPro-Abgleich bleibt bis zur Prüfung einer Quelle
für die Saison 2027 ausgeschaltet.

## 10. Manueller Smoke-Test

Prüfe E-Mail-Versand und Login. Öffne zum Test im Admin zuerst
`Temporada 2027` für neue Gruppen und aktiviere anschließend unter
Turniere `Auswählbar` für `LigaPro 2027`. Der Import legt beide Einträge
bei der ersten Bereitstellung verborgen an und erhält spätere Admin-Freigaben.
Prüfe Registrierung, E-Mail-Bestätigung, Passwort-Reset, Gruppenerstellung,
Beitritt, Tippabgabe und Tabellen. Wenn Club-Funktionen aktiv sind, prüfe
auch einen Club-Bild-Upload.
Nach einem erneuten Web-Deployment müssen das hochgeladene Bild und alle
Daten erhalten bleiben.

`TIP_REMINDERS_ENABLED`, `LIGAPRO_SYNC_ENABLED`, Rechtstext-Seiten,
Gruppenpläne und Aufbewahrungsmails bleiben bis zu ihren jeweiligen
Einzeltests deaktiviert. Mit `onboarding@resend.dev` sendet Resend nur
eingeschränkt; vor der Einladung externer Testpersonen wird eine eigene
Absenderdomain verifiziert.

## 11. Spätere Infrastrukturänderungen

Jede Änderung an `.railway/railway.ts` wird zuerst geprüft:

```sh
npm --prefix .railway run check
railway config plan
railway config apply
```

Infrastructure as Code verwaltet die gesamte Umgebung. Das Entfernen
einer Ressource aus der Datei kann daher eine Löschung planen. Ein Apply
wird niemals ohne vollständige Kontrolle des Plans bestätigt.
