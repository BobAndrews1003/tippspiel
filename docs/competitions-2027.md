# Wettbewerbe der Saison 2027

Puntero kann pro Tippgruppe mehrere offizielle Wettbewerbe derselben
Saison kombinieren. Die Gesamtwertung addiert die Punkte aus allen von
der Gruppe ausgewählten Wettbewerben. Spieltage mit derselben Nummer
bleiben technisch getrennt.

## Einrichtung im Admin

Die drei leeren Wettbewerbe können zunächst verborgen angelegt werden:

```bash
python manage.py bootstrap_2027_competitions
```

Für einen lokalen Test können sie sofort freigeschaltet werden:

```bash
python manage.py bootstrap_2027_competitions --open-for-groups
```

Alternativ erfolgt die Einrichtung vollständig im Admin:

1. Unter **Saisons** `Temporada 2027` mit dem Jahr `2027` anlegen.
2. Unter **Turniere** die gewünschten Wettbewerbe anlegen:

   - `LigaPro 2027`, Code `ligapro`
   - `Copa Ecuador 2027`, Code `copa-ecuador`
   - `Copa de la Liga 2027`, Code `copa-de-la-liga`

3. Alle drei Turniere der Saison `Temporada 2027` zuordnen.
4. `Auswählbar` erst aktivieren, wenn der Wettbewerb für neue Gruppen
   angeboten werden soll. So kann insbesondere die Copa de la Liga bis
   zur endgültigen Bestätigung verborgen bleiben.
5. Phasen und Rundenzahlen je Wettbewerb im Turnier-Admin konfigurieren.
6. Spiele wie bisher importieren; jedes Spiel gehört weiterhin genau
   einem Turnier.

## LigaPro-Spielplan importieren

`ligapro_2027.csv` enthält die 240 Paarungen der regulären Saison sowie
die veröffentlichten Anstoßzeiten der ersten Fecha in der Zeitzone von
Ecuador. Die Starttage der veröffentlichten Rundenfenster stehen in
`ligapro_2027_matchdays.csv`. Partien ohne bestätigte Uhrzeit sind bis
00:00 Uhr Ecuador-Zeit am ersten Tag des Rundenfensters tippbar. In der
App wird das als „Cierre provisional“ ausgewiesen. Fremde Tipps werden
mit dem bestätigten Anstoß oder dem gemeldeten Spielbeginn sichtbar.

```bash
python manage.py migrate
python manage.py import_ligapro_2027
python manage.py import_ligapro_2027 --apply
```

Der erste Importaufruf prüft die Datei und zeigt die geplanten Änderungen.
Der zweite speichert sie in einer Transaktion. Bestehende Tipps und
bestätigte Anstoßzeiten bleiben erhalten. Der Worker übernimmt im
Terminmodus neue bestätigte Uhrzeiten aus dem LigaPro-Feed. Der Import
identifiziert den Wettbewerb über das Jahr `2027` und den Code `ligapro`.

Quellen: [veröffentlichte Paarungen](https://www.primicias.ec/deportes/ligapro/ligapro-hizo-fixture-primera-fase-temporada-calendario-fecha-horario-139994/),
[Vergleichskalender](https://elcrackdeportes.com/2026/12/ligapro-difunde-calendario-2027-ecuador-barcelona-ldu-idv/),
[Anstoßzeiten der ersten Fecha](https://www.teleamazonas.com/deportes/futbol/ligapro/fechas-horario-fecha-1-ligapro-2027-136604/).

## Verhalten für Gruppen

- Bei der Gruppenerstellung können ein oder mehrere Turniere derselben
  Saison ausgewählt werden.
- LigaPro wird, sofern ausgewählt, als primärer Wettbewerb verwendet.
- Bonustipps beziehen sich vorerst ausschließlich auf den primären
  Wettbewerb.
- Nach dem ersten vollständigen Tipp wird die Auswahl des betreffenden
  Wettbewerbs gesperrt.
- Das Dashboard zeigt Termine, Tippfortschritt und die Gesamtwertung über
  alle ausgewählten Wettbewerbe.
- `Pronosticar` öffnet den Spieltag mit dem frühesten noch tippbaren
  Anstoß. Über die Pfeile lassen sich auch die Spieltage der anderen
  gewählten Wettbewerbe öffnen.
- In `En vivo` und den Spieltagsspalten bleibt die gezielte Auswahl eines
  Wettbewerbs möglich. Gesamtrang und Spieltagssiege sind kombiniert.

## Bestehende Daten

Die Migration `0029_multi_tournament_groups` ordnet jede vorhandene
Gruppe automatisch ihrem bisherigen Turnier zu. Vorhandene Tipps,
Ergebnisse und Ranglisten bleiben erhalten. Bestehende
`MatchdayScore`-Zeilen erhalten den bisherigen Wettbewerb der Gruppe.
