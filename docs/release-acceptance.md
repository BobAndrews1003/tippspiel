# Release-Abnahme für Puntero

Diese Checkliste trennt die reproduzierbare technische Prüfung von der
manuellen Produktabnahme. Beide Teile müssen für denselben Commit
erfolgreich sein, bevor dieser als Release-Kandidat gilt.

## 1. Automatisierte Abnahme

Im Projektverzeichnis ausführen:

```sh
bin/check_acceptance.sh
```

Das Skript verwendet eine neu angelegte temporäre SQLite-Datenbank und
das speicherinterne E-Mail-Backend. Es liest weder die lokale
`db.sqlite3` noch Railway-Daten und versendet keine E-Mails. Nach dem
Lauf wird das temporäre Verzeichnis entfernt.

Geprüft werden in einem zusammenhängenden Szenario:

- Healthcheck und deaktivierte Rechtstext-Seiten;
- Registrierung mit verpflichtender 18+-Bestätigung;
- Erzeugung einer Bestätigungs-E-Mail ohne externen Versand;
- Anmeldung über E-Mail-Adresse und Benutzername;
- Erstellung einer Gruppe und ihrer Eigentümermitgliedschaft;
- Beitritt über einen nicht normalisierten Einladungscode;
- Tippabgabe durch zwei Mitglieder;
- manuelle Ergebniseingabe und anschließende Punkteberechnung;
- Rang, Spieltagssieg, Spieltagstabelle und Gesamttabelle;
- freiwillige Aktivierung der Tipperinnerung.

Für eine leere Deployment-Datenbank wird zusätzlich geprüft:

```sh
python manage.py bootstrap_ligapro
python manage.py bootstrap_ligapro
```

Beide Läufe müssen erfolgreich sein und der Bestand muss danach exakt
312 Spiele enthalten. Der zweite Lauf darf keine weiteren Spiele
anlegen.

Anschließend muss zusätzlich der vollständige Release-Check laufen:

```sh
bin/check_release.sh
```

## 2. Manuelle lokale Produktabnahme

Die manuelle Kontrolle erfolgt mit Testkonten und ohne persönliche
Echtdaten. Der Browser sollte einmal in einer schmalen Mobilansicht und
einmal auf einem Desktop geprüft werden.

### Registrierung und Konto

- [ ] Registrierung ohne 18+-Bestätigung wird verständlich abgewiesen.
- [ ] Registrierung mit Bestätigung erzeugt genau eine E-Mail.
- [ ] Der Bestätigungslink funktioniert nur einmal.
- [ ] Anmeldung funktioniert mit Benutzername und E-Mail-Adresse.
- [ ] Passwort-Reset funktioniert vollständig.
- [ ] Falsche Zugangsdaten verraten nicht, ob eine E-Mail existiert.
- [ ] Tipperinnerungen sind zunächst deaktiviert und frei wählbar.
- [ ] Eine Kontolöschung verlangt Passwort und `ELIMINAR`.

### Gruppen

- [ ] Ein Nutzer kann eine Gruppe erstellen und den Code kopieren.
- [ ] Ein zweiter Nutzer kann über Code oder Einladungslink beitreten.
- [ ] Geschlossene Gruppen weisen neue Mitglieder verständlich ab.
- [ ] Nur der Eigentümer kann Namen, Beitritt und Mitglieder verwalten.
- [ ] Entfernen, Wiedereintritt, Eigentumsübertragung und Löschen sind geprüft.
- [ ] E-Mail-Adressen anderer Mitglieder werden nirgends angezeigt.

### Tipps und Ergebnisse

- [ ] Tipps lassen sich bis zum Anstoß speichern und ändern.
- [ ] Der Gruppeninhaber oder ein aktiver Co-Admin kann auch nach dem
  Anstoß für andere aktive Mitglieder tippen. Bei einem Endergebnis wird
  der nachgetragene Tipp gewertet.
- [ ] Alle Gruppenmitglieder sehen Admin-Einträge unter `Log`. Nachträge
  sind gekennzeichnet. Tippwerte werden mit den übrigen Tipps sichtbar.
- [ ] Ab Anstoß können Teilnehmer ihre eigenen Tipps nicht mehr ändern.
- [ ] Ungültige oder unvollständige Werte werden sicher behandelt.
- [ ] Ein manuell eingetragenes Ergebnis aktualisiert Punkte und Tabellen.
- [ ] Eine Ergebniskorrektur berechnet alle betroffenen Werte neu.
- [ ] Gleiche Punktzahl und gleiche Spieltagssiege ergeben denselben Rang.
- [ ] Spieltagssiege entscheiden die Reihenfolge bei gleicher Punktzahl.
- [ ] Bonuspunkte erscheinen erst zum vorgesehenen Zeitpunkt.
- [ ] `sync_ligapro` ordnet im Prüfmodus alle erwarteten Partien
  eindeutig zu und speichert noch nichts.
- [ ] Eine bestätigte LigaPro-Anstoßzeit ersetzt den lokalen
  Platzhalter; eine fehlende Quellzeit löscht ihn nicht.
- [ ] Ein Live-Zwischenstand zeigt in `En vivo` vorläufige Punkte,
  gleiche Punkte als gleichen Rang und den Hinweis `EN VIVO`.
- [ ] Live-Punkte verändern die gespeicherte Gesamtwertung nicht.
- [ ] Der Status `Played` übernimmt das Endergebnis und aktualisiert
  Punkte, Spieltagstabelle und Gesamtwertung automatisch.
- [ ] Bei deaktiviertem Abgleich funktioniert die manuelle
  Ergebniseingabe weiterhin.

### Darstellung und Betrieb

- [ ] Öffentliche Startseite und Hilfe sind ohne Anmeldung erreichbar.
- [ ] Dashboard, Tippseite und beide Tabellen sind mobil bedienbar.
- [ ] Navigation, Dialoge und Fehlermeldungen sind verständlich.
- [ ] `/health/` antwortet erfolgreich.
- [ ] `python manage.py check_media_storage` ist in der Zielumgebung
  mit Schreiben, Lesen und Löschen erfolgreich.
- [ ] Ein Club-Logo und ein Titelbild bleiben nach Neuladen und erneutem
  Deployment sichtbar; ihre privaten URLs sind zeitlich signiert.
- [ ] Ersetzen und Zurücksetzen entfernen die jeweils alte Bilddatei aus
  dem Objektspeicher.
- [ ] Rechtstext-URLs antworten bei `LEGAL_PAGES_ENABLED=0` mit 404.
- [ ] Bei lokaler Vorschau sind Platzhalter und „No publicar“ sichtbar.
- [ ] Es befinden sich keine Zugangsdaten oder Echtdaten im Git-Diff.

## 3. Ergebnis dokumentieren

Für die Freigabe werden festgehalten:

- Commit-ID:
- Datum und Zeitzone:
- prüfende Person:
- Ergebnis `check_acceptance.sh`:
- Ergebnis `check_release.sh`:
- getesteter Browser und Mobilbreite:
- offene Abweichungen mit Entscheidung:

Ein fehlgeschlagener Pflichtpunkt wird entweder vor dem Release behoben
oder ausdrücklich mit Risiko, Verantwortlichem und Folgetermin
dokumentiert.
## Spieltagspflege und Saisonwechsel

- Unter **Admin → Spiele → Spieltag pflegen** Wettbewerb und Spieltag wählen.
  Anstoßzeiten werden in Ecuador-Zeit eingegeben. Für Pokalspiele vor der
  Tippabgabe die Wertungsgrundlage wählen. Bei einer Wertung inklusive
  Elfmeterschießen zum Spielstand am Ende der Spielzeit die verwandelten
  Elfmeter addieren. Änderungen an Anstoß und Ergebnis stehen im
  Django-Adminverlauf der jeweiligen Partie mit altem und neuem Wert.
- Der private Testlauf kann mit manueller Spieltagspflege durchgeführt
  werden. Der LigaPro-Abgleich bleibt bis zu einem erfolgreichen Test mit
  dem Feed für die richtige Saison deaktiviert.
- In der Gruppenverwaltung führt **Preparar nueva temporada** nach
  Abschluss der Partien zur Auswahl eines neueren, freigegebenen
  Wettbewerbs. Aktive Mitglieder werden übernommen. Unter **Mis grupos**
  bleibt die alte Tabelle im Archiv erreichbar. Die Folgesaison startet
  mit einer eigenen Tabelle und dem Free-Plan.
