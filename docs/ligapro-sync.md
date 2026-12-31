# Automatischer LigaPro-Spielplan und Live-Scoring

Puntero kann Anstoßzeiten, Live-Zwischenstände und Endergebnisse aus
der öffentlichen Spielplanquelle auf der offiziellen LigaPro-Domain
übernehmen. Die Integration ist standardmäßig ausgeschaltet und wird
erst nach einem erfolgreichen Prüfmodus aktiviert.

## Datenquelle und Freigabe

Verwendet wird derzeit:

```text
https://ligapro.ec/informacion/fixtures/dataPartidos.php
```

Die Quelle liefert stabile Spiel-IDs, Status, Datum, Uhrzeit,
Mannschaften und Spielstände. Sie ist öffentlich erreichbar, aber
nicht als vertraglich garantierte API mit SLA oder ausdrücklich
erteilter Weiterverwendungslizenz dokumentiert. Für den privaten
Testlauf ist sie technisch geeignet. Vor einem öffentlichen oder
kommerziellen Betrieb sollte die dauerhafte Nutzung schriftlich mit
LigaPro geklärt werden.

Der Adapter ist deshalb von der Anwendung getrennt, standardmäßig
deaktiviert und kann später ohne Änderung an Punkteberechnung oder
Tabellen durch einen freigegebenen Datenanbieter ersetzt werden.

## Was die Synchronisation verändert

- Die stabile LigaPro-ID wird einmalig mit der lokalen Partie
  verknüpft.
- Eine vorhandene konkrete Anstoßzeit ersetzt die lokale Zeit.
- Fehlt in der Quelle noch eine Uhrzeit, bleibt der vorhandene lokale
  Platzhalter unverändert.
- Bei `Playing` werden nur separate Live-Spielstände gespeichert.
- Bei `Played` werden die Live-Werte gelöscht und das Endergebnis in
  die bestehenden Ergebnisfelder übernommen.
- Ein bereits bestätigtes Endergebnis wird nicht gelöscht, wenn die
  Quelle vorübergehend wieder einen älteren Status meldet.
- Unbekannte Mannschaften, doppelte IDs, unvollständige Ergebnisse,
  mehrdeutige Zuordnungen und unerwartete Datenmengen stoppen den
  betreffenden Abgleich, statt eine unsichere Zuordnung zu erzwingen.

Live-Werte verändern die dauerhaft gespeicherte Gesamtwertung nicht.
In `En vivo` werden während eines Spiels vorläufige Punkte und
Ränge berechnet. Erst ein Endergebnis löst die vorhandene automatische
Punkte- und Tabellenberechnung aus.

## Einmalige lokale Einrichtung

Zuerst die Migration anwenden:

```sh
python manage.py migrate
```

In einer leeren Datenbank wird danach der versionierte Ausgangsspielplan
reproduzierbar importiert:

```sh
python manage.py bootstrap_ligapro
```

Der Befehl importiert 240 reguläre Partien und 72 Partien der drei
Finalphasen. Bei erneutem Aufruf validiert er den vorhandenen Bestand,
ohne Spiele doppelt anzulegen. Ein teilweise befüllter oder
widersprüchlicher Bestand wird nicht automatisch verändert.

Danach immer zuerst den Prüfmodus ausführen:

```sh
python manage.py sync_ligapro
```

Der Befehl lädt und validiert die Quelle, ordnet alle Partien zu und
zeigt die geplanten Änderungen an. Er speichert ohne `--apply` nichts.
Nur wenn keine Partie unter `Nicht zugeordnet`, `Mehrdeutig` oder
`Konflikte` erscheint, werden die Daten übernommen:

```sh
python manage.py sync_ligapro --apply
```

Im Adminbereich sind Quellstatus, Live-Spielstand, Endergebnis,
externe ID und Zeitpunkt des letzten Abgleichs bei jeder Partie
sichtbar. Endergebnisse können bei einem Ausfall der Quelle weiterhin
manuell korrigiert werden.

## Automatischer Betrieb

Auf Railway startet der `standing-worker` standardmäßig mit Terminabgleich
für `LigaPro 2027`. Explizit gesetzte Umgebungsvariablen haben Vorrang. Er prüft standardmäßig alle
sechs Stunden. Sobald der LigaPro-Feed 2027 liefert, übernimmt der Worker
eindeutig zugeordnete bestätigte Uhrzeiten geplanter Partien und ersetzt
die vorläufige Tippfrist. Meldet die Quelle noch keine Uhrzeit, bleibt
die vorläufige Frist in Kraft. Eine abweichende Saison oder eine
uneindeutige Zuordnung verhindert die Übernahme.

```text
LIGAPRO_SYNC_TOURNAMENT=LigaPro 2027
LIGAPRO_SCHEDULE_SYNC_ENABLED=1
LIGAPRO_SYNC_ENABLED=0
```

Mit `LIGAPRO_SYNC_ENABLED=1` übernimmt derselbe Worker zusätzlich
Spielstatus, Zwischenstände und Endergebnisse. Vor dem Einschalten
den Feed im Prüfmodus kontrollieren. Rund um Spiele läuft der vollständige
Abgleich standardmäßig alle 120 Sekunden, sonst spätestens alle sechs
Stunden.

| Variable | Standard | Bedeutung |
| --- | ---: | --- |
| `LIGAPRO_SCHEDULE_SYNC_ENABLED` | `0` lokal, `1` im Railway-Worker | Bestätigte Anstoßzeiten regelmäßig übernehmen |
| `LIGAPRO_SYNC_ENABLED` | `0` | Termin-, Status- und Ergebnisabgleich aktivieren |
| `LIGAPRO_SYNC_URL` | offizielle Quelle | Datenquelle |
| `LIGAPRO_SYNC_TOURNAMENT` | `LigaPro Ecuador` | lokaler Turniername |
| `LIGAPRO_SYNC_TIMEOUT_SECONDS` | `15` | HTTP-Zeitlimit |
| `LIGAPRO_SYNC_MIN_FIXTURES` | `200` | minimale plausible Spielanzahl |
| `LIGAPRO_SYNC_MAX_FIXTURES` | `500` | maximale plausible Spielanzahl |
| `LIGAPRO_SYNC_LIVE_SECONDS` | `120` | Intervall rund um laufende Spiele |
| `LIGAPRO_SYNC_IDLE_SECONDS` | `21600` | maximales Leerlaufintervall |
| `LIGAPRO_SYNC_WINDOW_BEFORE_MINUTES` | `30` | Beginn des Live-Intervalls vor Anstoß |
| `LIGAPRO_SYNC_WINDOW_AFTER_MINUTES` | `300` | Ende des Live-Intervalls nach Anstoß |

Auf der Seite `En vivo` wird bei laufenden Spielen einmal pro
Minute neu geladen. Der Worker ist weiterhin nur einmal zu starten,
damit Abgleich, Tipperinnerungen und Standing-Jobs nicht mehrfach
parallel ausgeführt werden.

## Saisonstart 2027 und Pokalquellen

Der [LigaPro-Datenfeed](https://ligapro.ec/informacion/fixtures/dataPartidos.php)
lieferte beim Prüfabruf am 30. Dezember 2026 ausschließlich Partien der
Saison 2026. Vor dem ersten Anstoß am 29. Januar 2027 die Saison und
die Partien der ersten Runde im Prüfmodus kontrollieren. Der Lauf
speichert keine Änderungen. [Anstoßzeiten der ersten Runde](https://www.teleamazonas.com/deportes/futbol/ligapro/fechas-horario-fecha-1-ligapro-2027-136604/)

```sh
LIGAPRO_SYNC_TOURNAMENT="LigaPro 2027" python manage.py sync_ligapro --kickoffs-only
```

Beim Eröffnungsspiel Deportivo Cuenca gegen Barcelona SC erst den
Zwischenstand und nach Abpfiff das Endergebnis abgleichen. Danach
in einer Testumgebung die Live-Punkte und die Gesamtwertung prüfen.

- **Copa Ecuador.** Die FEF ist die Referenz für Termine und offizielle
  Ergebnisse. API-Football listet den Wettbewerb. Vor einer Anbindung
  die Saisonabdeckung, insbesondere Spiele der Vorrunde, prüfen.
  Sofascore eignet sich zum manuellen Vergleich.
  [FEF-Terminierung](https://www.fef.ec/copa-ecuador-banco-pichincha-la-fiesta-del-futbol-ecuatoriano-llega-a-los-octavos-de-final/),
  [API-Football-Abdeckung](https://www.api-football.com/coverage/),
  [Sofascore](https://www.sofascore.com/football/tournament/ecuador/copa-ecuador/13684)
- **Copa de la Liga.** Der Wettbewerb ist nach dem 15. LigaPro-Spieltag
  geplant. Spielplan und Resultate zuerst bei LigaPro prüfen. Ein eigener
  Feed ist bisher unbestätigt. Bei Veröffentlichung auf eindeutige
  Spiel- und Wettbewerbskennungen achten.
  [LigaPro-App](https://apps.apple.com/ec/app/ligapro-liga-pro-ecuador/id6838389197),
  [Ankündigung des Formats](https://www.primicias.ec/deportes/ligapro/copa-liga-torneo-cuatro-titulos-ecuador-136776/)

Bei beiden Pokalen hängt die automatische Auswertung davon ab, dass die
Quelle die für Puntero hinterlegte Ergebnisbasis korrekt liefert.

## Betriebskontrolle und Rückfallweg

Nach Aktivierung werden mindestens folgende Punkte beobachtet:

- Worker-Log meldet keine wiederkehrenden Synchronisationsfehler;
- alle lokalen Partien besitzen eine eindeutige externe ID;
- Anstoßzeiten werden mit der LigaPro-Seite stichprobenartig verglichen;
- während eines Testspiels erscheint `EN VIVO` in `En vivo`;
- der Live-Zwischenstand verändert nicht die Gesamtwertung;
- nach `Played` werden Endpunkte und Tabellen automatisch aktualisiert.

Zum Pausieren des gesamten Abgleichs im Worker `LIGAPRO_SYNC_ENABLED=0`
und `LIGAPRO_SCHEDULE_SYNC_ENABLED=0` setzen. Die Tippabgabe und die manuelle Ergebniseingabe funktionieren
weiter. Vor einem größeren Datenimport wird ein Datenbank-Backup
erstellt; falsche Endergebnisse werden erst nach Ursachenprüfung im
Adminbereich korrigiert.
