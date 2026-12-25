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

## Datenquelle

`inputs/first5_bestseller_manual.csv` (nur lesend): 5 echte Titel, manuell erfasster Stand von
Mai 2026. Übernommen werden Titel, Untertitel, Autor (`Nachname, Vorname` wird gedreht), ISBN
(Prüfziffer wird geprüft), Verlag, Einband, Sprache, Preis und Beschreibung.

Nicht übernommen: Lagerbestand (veraltet), Cover (Nutzungsrecht offen), Autorenbiografie,
interne Notizen. JSON-LD enthält `Offer` nur mit Preis und Währung, ohne Verfügbarkeit.
Die CSV hat keine Währungsspalte; `EUR` steht in `config.json`.

## Paul entscheidet

1. Eigenes Repo `buechereck-web` oder weiter hier?
2. Domain (`schnelsener-buechereck.de`, `www.` oder `buechereck.de`) bzw. Subdomain oder Pfad;
   danach `base_url` in `config.json` setzen (jetzt Platzhalter `https://example.invalid`).
3. Hosting mit HTTPS (laut Befund vom 25.12.2026 scheitert HTTPS derzeit auf beiden Domains).
4. Welche 10–30 Titel: empfohlen sind selbst ausgewählte Bücher mit eigener Empfehlung,
   nicht der ganze Katalog.
5. Preise auf der Seite zeigen? Sie müssen aktuell sein (Buchpreisbindung).

## Was für echtes SEO noch fehlt

- **Eigene Texte.** Die Beschreibungen stammen aus der Katalogdatei, teils wortgleich
  Verlagstext. Das ist doppelter Inhalt und das Nutzungsrecht ist zu klären.
- Cover mit geklärtem Nutzungsrecht, Alt-Texte, Open-Graph-Bild.
- Bestellweg: Link zum Shop je Titel (Ziel-URL-Schema ist nicht geprüft).
- Ladenangaben, Impressum, Datenschutz, `BookStore`-Daten; erst nach bestätigten Angaben.
- Aktuelle Preisquelle; ein Prozess, der vergriffene Titel entfernt.
- Nach Veröffentlichung: Search Console, Sitemap einreichen, Rich-Results-Test,
  Links von Website und Google-Unternehmensprofil.
- `robots.txt` wirkt nur im Wurzelverzeichnis des Hosts; bei Betrieb unter einem Pfad muss
  sie dort angepasst werden.
