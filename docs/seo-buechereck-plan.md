# SEO-Plan Schnelsener Büchereck

Stand: 25.12.2026. Ziel: mehr Kundschaft aus Schnelsen und Umgebung sowie mehr Bestellungen
über den eigenen Online-Shop. TikTok Shop ist ein zusätzlicher Kanal, kein SEO-Werkzeug.

## Befund (am 25.12.2026 abgerufen)

| Fundstelle | Befund | Folge |
| --- | --- | --- |
| `schnelsener-buechereck.de`, `www.`, `buechereck.de` | HTTPS bricht beim TLS-Handshake ab, nur HTTP liefert die Seite | Browser warnen oder zeigen Fehler; größtes Hindernis |
| Startseite | Titel nur „Home“, mit Microsoft Word erzeugt | Weder Name noch Ort im Suchergebnis |
| Öffnungszeiten, Impressum | Meta-Beschreibung leer | Google baut den Ausschnitt selbst |
| `sitemap.xml` | Alte Einträge (2018), alle auf `buechereck.de` statt auf die aufgerufene Domain | Zwei Domains mit gleichem Inhalt, kein Canonical auf der Startseite |
| `robots.txt` (Hauptseite) | fehlt | unkritisch, mit Sitemap-Verweis nachrüsten |
| Öffnungszeiten | Website: „9–18 Uhr“, Sa 9:30–13; Verzeichnisse: Mo–Fr 9–18, Sa 9–13 | widersprüchliche Angaben |
| Impressum | „Buchhanndlung“; USt-IdNr. hat eine Ziffer mehr als das übliche Format DE + 9 | prüfen lassen (rechtlich, nicht nur SEO) |
| Besuchszähler/Analytics | Hinweis auf Google Analytics im Seitentext | Einwilligung/Datenschutz prüfen |
| Shop `schnelsener-buechereck.buchhandlung.de/shop/` | HTTPS ok, Canonical gesetzt, aber reine JavaScript-App, keine Sitemap gefunden; `robots.txt` sperrt `/shop/article/` für allgemeine Crawler (Googlebot hat eine eigene Regelgruppe) | Buchseiten sind kaum eine eigene SEO-Fläche |

Nicht geprüft: Google-Unternehmensprofil, Search Console, Rankings, Besucherzahlen,
Aufbau einzelner Buchseiten im Shop, Verwaltungsoberfläche von Website und Shop.

## Was die Website kann und nicht kann

- **Eigene Seite (Baukasten/Word-HTML):** Titel, Texte, Öffnungszeiten, strukturierte Daten
  und neue Unterseiten sind voraussichtlich änderbar. Ob der Anbieter eigenes `<script>` für
  JSON-LD erlaubt, ist zu testen. HTTPS muss der Hoster aktivieren.
- **Shop (buchhandlung.de):** Titel, Meta-Daten, `robots.txt`, Buchseiten und deren
  strukturierte Daten liegen beim Anbieter. Nicht selbst änderbar, höchstens anfragen.
- **Nicht realistisch:** Mit ISBN- oder Titelsuchen gegen große Händler und Verlage ranken.
  Tausende Seiten mit übernommenen Libri-Klappentexten wären doppelter Inhalt.

## Strategie nach Kanal

1. **Lokale Suche (höchster Nutzen):** „Buchhandlung Schnelsen“, „Buchladen Niendorf/Schnelsen“,
   „Schulbücher bestellen Schnelsen“, „Seekarten Hamburg“, „Landkarten Hamburg“,
   „Antiquariat Schnelsen“. Hebel: Unternehmensprofil, einheitliche Angaben, Bewertungen.
2. **Nische Karten:** Land- und Seekarten, Messtischblätter, Globen. Hier ist die Konkurrenz
   kleiner als bei Büchern. Je Thema eine eigene Seite mit echtem Fachtext.
3. **Buchseiten/ISBN:** nur für 10–30 selbst empfohlene Titel, mit eigener Empfehlung in eigenen
   Worten, ISBN, Cover (Nutzungsrecht beachten) und Link zum Shop.
4. **TikTok Shop:** Reichweite und Verkauf innerhalb von TikTok. Titel mit Buchtitel, Autor und
   ISBN pflegen. Keine Wirkung auf das Google-Ranking einplanen. Videos zeigen den Laden und
   nennen „Schnelsen“.

## Strukturierte Daten

Auf Startseite bzw. Kontaktseite einbauen; Angaben vorher bestätigen (Öffnungszeiten!):

```json
{
  "@context": "https://schema.org",
  "@type": "BookStore",
  "name": "Schnelsener Büchereck",
  "address": {"@type": "PostalAddress", "streetAddress": "Glißmannweg 7",
    "postalCode": "22457", "addressLocality": "Hamburg", "addressCountry": "DE"},
  "telephone": "+49 40 5592531",
  "url": "https://www.schnelsener-buechereck.de/",
  "openingHours": ["Mo-Fr 09:00-18:00", "Sa 09:30-13:00"]
}
```

Danach mit dem Rich-Results-Test von Google prüfen. `url` erst nutzen, wenn HTTPS läuft.
Für eigene Empfehlungsseiten `Book` mit `isbn`, `name`, `author` ergänzen. Keine Bewertungen
oder Preise auszeichnen, die nicht sichtbar auf der Seite stehen.

## Umsetzung nach Priorität

Aufwand = geschätzte Arbeitszeit eines Menschen, ohne Wartezeit auf Anbieter.

| Prio | Schritt | Aufwand | Wer | Fertig, wenn |
| --- | --- | --- | --- | --- |
| P1 | HTTPS beim Hoster aktivieren (Zertifikat für alle drei Namen), HTTP weiterleiten | 0,5–1 h | Paul + Hoster | `https://` lädt ohne Warnung |
| P1 | Google-Unternehmensprofil beanspruchen/prüfen: Kategorie Buchhandlung, Zeiten, Feiertage, Fotos, Website, Shop-Link | 1–2 h | Paul | Profil bestätigt |
| P1 | Öffnungszeiten festlegen und überall gleich eintragen (Website, Profil, Gelbe Seiten, Das Örtliche, Yelp) | 1–2 h | Paul | keine Widersprüche |
| P2 | Titel und Beschreibung je Seite, z. B. „Schnelsener Büchereck – Buchhandlung & Landkarten in Hamburg-Schnelsen“ | 1–2 h | Paul | kein „Home“ mehr |
| P2 | Eine Hauptdomain wählen, zweite per 301 weiterleiten, Sitemap neu, Search Console anmelden | 1–2 h | Paul + Hoster | Sitemap eingelesen |
| P2 | Strukturierte Daten einbauen | 1 h | Paul | Test ohne Fehler |
| P2 | Impressum und Datenschutz prüfen lassen | 1 h | Paul/Beratung | bestätigt |
| P3 | Seite „Land- und Seekarten“ mit eigenem Text und Bestellweg | 3–4 h | Paul | online |
| P3 | Höflich um Bewertungen bitten (Kassenzettel/Aushang mit QR-Code, ohne Belohnung) | 1 h | Laden | Aushang hängt |
| P4 | Empfehlungsseiten, 2 Titel pro Monat | 1 h/Monat | Laden | laufend |
| P4 | Website auf ein mobiltaugliches System umziehen | 1–3 Tage | Paul | nach P1–P3 entscheiden |

## Messen

Vor den Änderungen einmal notieren, dann monatlich (15 Minuten): Anrufe, Routenanfragen und
Website-Klicks aus dem Unternehmensprofil; Klicks und Suchbegriffe aus der Search Console;
Anzahl Bewertungen. Erste belastbare Trends frühestens nach 2–3 Monaten.

## Quellen

- <http://www.schnelsener-buechereck.de/> (inkl. `oeffnungszeiten.html`, `impressum.html`, `sitemap.xml`)
- <https://schnelsener-buechereck.buchhandlung.de/shop/> und `/robots.txt`
- Verzeichniseinträge: [Das Örtliche](https://www.dasoertliche.de/Themen/Schnelsener-B%C3%BCchereck-Hamburg-Schnelsen-Gli%C3%9Fmannweg),
  [Gelbe Seiten](https://www.gelbeseiten.de/gsbiz/64c11704-75a5-412a-b905-6cc86e53c4f3)
