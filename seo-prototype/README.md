# Büchereck: Prototyp für indexierbare Buchseiten

Prototyp. **Nicht veröffentlicht**: kein Deploy, keine Domain- oder DNS-Änderung, kein Workflow.
Hintergrund: `docs/seo-buechereck-plan.md`.

## Erzeugen und testen

Aus dem Repo-Wurzelverzeichnis, Python 3.10+, ohne Zusatzpakete:

```bash
python seo-prototype/generate.py            # schreibt seo-prototype/example-output/
python -m unittest discover -s seo-prototype
```

Optionen: `--input <csv>`, `--config <json>`, `--out <ordner>`. Nach Änderungen an Daten,
Templates oder `config.json` neu erzeugen; ein Test vergleicht den eingecheckten Beispiel-Output.

Zusätzlich: `--report <csv>` (Standard: `<out>.report.csv` neben dem Ausgabeordner, nicht im Git).

## Verhalten bei größeren Katalogen

- URL je Buch: `buecher/<titel-slug>-<isbn>.html`. Die ISBN verhindert Kollisionen. **Eine
  Titelkorrektur ändert die URL**; nach Veröffentlichung braucht das eine Weiterleitung.
- Zeilen ohne gültige ISBN, Titel oder Autor und Zeilen mit verrutschten Spalten werden
  übersprungen und stehen im Report. Unklare Preise (`1.299,00`, `auf Anfrage`, `0`) werden
  nicht angezeigt.
- Doppelte ISBN: eine Seite, die vollständigste Zeile gewinnt (unabhängig von der Reihenfolge).
  Bei widersprüchlichen Preisen wird kein Preis angezeigt.
- Mehrere Autoren mit `;` trennen.
- Übersicht mit 100 Titeln je Seite; ab 50 000 URLs wird `sitemap.xml` zum Sitemap-Index.
- Fehlende Pflichtspalten (`title`, `author`, `ean`, `price`), falsches Encoding oder kein
  einziges gültiges Buch: Abbruch, die vorhandene Ausgabe bleibt unverändert.
- **Nicht abgefangen:** Ein nur teilweise gültiger Export entfernt die Seiten der fehlenden
  Titel. Vor einem automatischen Betrieb braucht es eine Schwelle (z. B. Abbruch bei mehr als
  10 % Schwund).

Getestet mit 500 synthetischen Zeilen (Duplikate, fehlende Preise/ISBN, Umlaute, sehr lange
Titel), nicht mit echten Daten dieser Größe.

## Datenquelle

`inputs/first5_bestseller_manual.csv` (nur lesend): 5 echte Titel, manuell erfasster Stand von
Mai 2026. Übernommen werden Titel, Untertitel, Autor (`Nachname, Vorname` wird gedreht), ISBN
(Prüfziffer wird geprüft), Verlag, Einband, Sprache, Preis und Beschreibung.

Nicht übernommen: Lagerbestand (veraltet), Cover (Nutzungsrecht offen), Autorenbiografie,
interne Notizen. JSON-LD enthält `Offer` nur mit Preis und Währung, ohne Verfügbarkeit.
Die CSV hat keine Währungsspalte; `EUR` steht in `config.json`.

## Entscheidungen für Paul

1. **Repo:** eigenes `buechereck-web` oder weiter hier? Empfehlung: eigenes Repo, weil dieses
   hier die TikTok-/Libri-Automation enthält und Website-Hosting davon getrennt sein sollte.
2. **Domain:** `schnelsener-buechereck.de`, `www.` oder `buechereck.de`, Subdomain oder Pfad.
   Danach `base_url` in `config.json` setzen. **Mit dem Platzhalter `https://example.invalid`
   darf nichts veröffentlicht werden.** HTTPS muss vorher funktionieren (Befund 25.12.2026:
   scheitert auf beiden Domains).
3. **Datenquelle:** Es gibt nur die 5 manuell erfassten Titel (Stand Mai 2026). Für mehr Titel
   ist keine Quelle festgelegt: eigene Auswahlliste (empfohlen, 10–30 Titel) oder ein
   Katalogexport (Nutzungsrecht an Texten klären).
4. **Preis in JSON-LD:** derzeit `Offer` mit Preis und Währung, ohne Verfügbarkeit.
   Empfehlung: Preis und `Offer` vor dem Go-Live weglassen, solange keine aktuelle Preisquelle
   existiert (Buchpreisbindung). Verfügbarkeit nur mit verlässlichem, aktuellem Bestand.

## Was für den Go-Live noch fehlt

- Die vier Entscheidungen oben, Hosting mit HTTPS.
- Die bestehenden Büchereck-Buchseiten senden `noindex,nofollow` (Befund vom 25.12.2026).
  Dieser Prototyp ändert daran nichts; es ist mit dem Anbieter zu klären.
- **Eigene Texte.** Die Beschreibungen stammen aus der Katalogdatei, teils wortgleich
  Verlagstext: doppelter Inhalt, Nutzungsrecht offen.
- Cover mit geklärtem Nutzungsrecht, Alt-Texte, `og:image`.
- Bestellweg: Link zum Shop je Titel (Ziel-URL-Schema ist nicht geprüft).
- Ladenangaben, Impressum, Datenschutz, `BookStore`- und Breadcrumb-Daten.
- 404-Seite und Weiterleitungen für entfernte oder umbenannte Titel; `lastmod` in der Sitemap.
- Nach Veröffentlichung: Search Console, Sitemap einreichen, Rich-Results-Test,
  Links von Website und Google-Unternehmensprofil. Rich Results sind durch `Book` mit
  `Offer` allein nicht zu erwarten.
- `robots.txt` wirkt nur im Wurzelverzeichnis des Hosts; bei Betrieb unter einem Pfad muss
  sie dort angepasst werden.
