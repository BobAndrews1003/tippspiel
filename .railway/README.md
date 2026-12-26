# Railway-Infrastruktur

Punteros Railway-Projekt wird mit
[`railway.ts`](railway.ts) beschrieben. Die Datei legt Webservice,
Standing-Worker, PostgreSQL und Redis in US West sowie den privaten
Medien-Bucket in US East an. Sie enthält keine Secret-Werte.

## Lokale Vorbereitung

```sh
brew install node@22
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
railway upgrade
npm --prefix .railway ci
railway login
```

Railway CLI 5.42.1 oder neuer und Node.js 22 oder neuer werden nur für die
Infrastrukturverwaltung benötigt. Die Django-Anwendung bleibt ein reines
Python-Deployment.

## Neues Projekt anlegen

```sh
railway init
railway config plan
railway config apply
```

`plan` ist nur lesend. Vor `apply` muss der Plan genau die Ressourcen
`web`, `standing-worker`, `Postgres`, `Redis` und `puntero-media`
enthalten. Unerwartete Löschungen dürfen nicht bestätigt werden.

Die Anwendung referenziert folgende Shared Variables. Ihre Werte werden
im Railway-Dashboard angelegt und niemals in diese Datei geschrieben:

- `SECRET_KEY`
- `ALLOWED_HOSTS`
- `CSRF_TRUSTED_ORIGINS`
- `PUBLIC_BASE_URL`
- `RESEND_API_KEY`
- `DEFAULT_FROM_EMAIL`

Die drei Domain-Werte können erst nach `Generate Domain` für den
Webservice endgültig gesetzt werden. Bis dahin werden die in der
Deployment-Anleitung dokumentierten Bootstrap-Werte verwendet.

## Änderungen prüfen und anwenden

```sh
npm --prefix .railway run check
railway config plan
railway config apply
```

Ein Apply verwaltet die gesamte in `railway.ts` beschriebene Umgebung.
Das Weglassen einer bisher verwalteten Ressource kann deshalb deren
Löschung planen. Jeder Plan wird vor dem Apply vollständig geprüft.

Der GitHub-Branch ist für den privaten Test zunächst fest auf
`release/readiness-audit` gesetzt. Nach dem geprüften Merge wird er in
`railway.ts` bewusst auf `main` geändert.
