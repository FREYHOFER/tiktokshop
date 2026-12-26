# Hybrid-Betrieb: Automatisierung, Muse, Paul

Grundsatz: Deterministisches macht die Automatisierung (GitHub Actions), Urteile
trifft Muse, Freigaben mit Geld oder Außenwirkung bleiben bei Paul. Ob etwas
funktioniert, zeigt nur ein echter Lauf mit Log, nicht diese Datei.

## Verantwortlichkeiten

| Aufgabe | Automatisierung | Muse | Paul |
| --- | --- | --- | --- |
| Bestandsabgleich | führt aus | prüft Ausreißer | |
| Bestellerkennung und Prüfung | führt aus (Shadow) | bearbeitet Review-Queue | |
| Libri-Bestellung | erst nach Go-live, einzeln benannt | meldet Ausnahmen | gibt Live frei |
| Versand/Tracking | nur eindeutige Zuordnung | klärt Mehrdeutiges | |
| Katalog | erzeugt Kandidaten und Review-Queue | prüft Qualität | entscheidet Grenzfälle |
| Creator, Muster, Nachrichten | | bereitet vor, urteilt | gibt frei |
| Fehleralarme | ein Issue, ohne Kundendaten | liest und triagiert | |

Sample Auto-Approve bleibt **aus**. Musterbestellungen (`is_sample_order`) landen
in der Review-Queue, solange sie nicht ausdrücklich für einen Live-Lauf benannt
werden.

## Datenfluss

```
TikTok (AWAITING_SHIPMENT)
  -> Prüfung: Status, Storno, Paket, Adresse, ISBN, Menge, Preis, Produkt aktiv,
     Libri-Bestand, Dublette, Obergrenzen
  -> unklar? Review-Queue (nichts wird bestellt)
  -> Mein.Libri (Direktversand, Referenz "<TikTok-Order-ID>; tiktokshop")
  -> Lieferschein-PDF: EAN-Menge, Empfänger, PLZ und Datum passen zu genau
     einer Bestellung, die wir selbst übergeben haben
  -> TikTok-Versandbestätigung, danach Status zurücklesen
```

**Dublettenprüfung:** Libris Referenzfilter findet nichts und die
Zeitraum-Vorgaben reichen nur 30 Tage. Deshalb liest die Pipeline alle
Kundenbestellungen des letzten Jahres samt Detailseite. Treffer über die
Order-ID in der Positionsreferenz blockieren, ebenso gleicher Empfänger plus
gleiche ISBN (Handbestellungen). Selbsttest: Die jüngste selbst übergebene
Bestellung muss dort sichtbar sein, sonst ist Live blockiert. Nach einer
Live-Bestellung wird die Referenz zurückgelesen.

Code: `scripts/order_pipeline.py` (Ablauf), `scripts/order_safety.py`
(Schreibschutz), `.github/workflows/tiktok-order-automation.yml`.

## Schreibzugriffe

| Zugriff | idempotent? | Absicherung |
| --- | --- | --- |
| TikTok-Token erneuern | **nein** (TikTok kann den Refresh-Token tauschen) | läuft auch im Shadow, wie beim Bestandsabgleich |
| Mein.Libri Login | ja, aber rate-limitiert | eine Session pro Lauf, höchstens zwei Versuche |
| Libri Warenkorb | **nein** | nur live; Abbruch bei fremdem Warenkorb |
| Libri Bestellabschluss | **nein** | nur live; Vormerkung vorab gespeichert, nie ein zweiter Versuch |
| TikTok Paket als versendet melden | **nein** | nur live; ein POST ohne Retry, danach Rücklesen |
| State-Commit nach `.automation/` | ja | nur Live-Job hat `contents: write` |
| GitHub-Issue (Alarm) | ja (dedupliziert) | genau ein offenes Issue, auch im Shadow |

Im Shadow-Modus weist die Transportschicht jeden Libri-Request außer `GET` (nach
dem Login) und jeden TikTok-Request außer `GET` und der Bestellsuche ab. Der
Shadow-Job hat keine Schreibrechte auf das Repository.

## Modi

- **Shadow** (Standard, auch jeder Zeitplan-Lauf, alle 2 Stunden): liest, prüft,
  schreibt einen Report (Job Summary und Artifact `order-report-shadow-*`).
  **Im Shadow bestellt niemand automatisch.** Offene Bestellungen müssen
  weiterhin von Hand bearbeitet werden; im Report stehen sie als
  "would order at Libri" oder in der Review-Queue.
- **Live**: nur manuell, nur auf `main`, nur **eine** benannte Bestellung je
  Lauf. Nötig sind alle: `mode=live`, `confirm=LIVE`, `order_suffix` (mindestens
  die letzten 6 Ziffern der Order-ID), Repository-Variable
  `ORDER_AUTOMATION_LIVE=true` und kein Kill-Switch.

```bash
gh workflow run tiktok-order-automation.yml -f mode=shadow
gh workflow run tiktok-order-automation.yml -f mode=live -f confirm=LIVE -f order_suffix=123456
```

## Kill-Switch

Repository-Variable **`ORDER_AUTOMATION_KILL_SWITCH`**. Jeder Wert außer leer,
`off`, `false`, `0` oder `no` stoppt Shadow und Live vor jedem Zugriff.

- Setzen: `gh variable set ORDER_AUTOMATION_KILL_SWITCH -R FREYHOFER/tiktokshop --body on`
  oder GitHub -> Settings -> Secrets and variables -> Actions -> Variables.
- Aufheben: `gh variable set ORDER_AUTOMATION_KILL_SWITCH -R FREYHOFER/tiktokshop --body off`
- Er wirkt ab dem nächsten Job. Einen laufenden Job zusätzlich abbrechen:
  `gh run cancel <run-id>`.
- Alles anhalten: `gh workflow disable tiktok-order-automation.yml`.
- Er gilt nur für die Bestellautomation, nicht für Bestand und Katalog.
- Er gilt nur für den Code auf `main`. Alte Branches enthalten noch die frühere,
  ungeschützte Version des Workflows: den Workflow nie auf einem anderen Branch
  als `main` starten.

## Obergrenzen

| Variable | Standard | hartes Maximum |
| --- | ---: | ---: |
| `ORDER_AUTOMATION_MAX_ORDERS` | 3 | 10 |
| `ORDER_AUTOMATION_MAX_VALUE_EUR` | 100 | 500 |

Wird eine Grenze überschritten, wird in diesem Lauf **nichts** bestellt. Außerdem:
höchstens 5 Exemplare je Titel.

## Fehlerverhalten und Ausnahmen

Ein offenes Issue "TikTok order automation needs attention" listet Ursachencode,
maskierte Order-ID und nächsten Schritt. Es ändert sich nur, wenn sich die Lage
ändert. Technische Fehler lassen den Lauf zusätzlich rot werden.

| Code | Was tun |
| --- | --- |
| `previous_submission_unconfirmed` | In Mein.Libri nach der Order-ID suchen. Vorhanden: in `.automation/libri_order_state.json` auf `submitted` setzen (mit `submitted_at`). Sicher nicht vorhanden: Eintrag entfernen. |
| `prepared_earlier_never_confirmed` | Altbestand: Seller Center und Mein.Libri prüfen, ggf. von Hand bestellen. Die Automatisierung bestellt diese nie. |
| `already_in_libri_history` | Nicht bestellen; Versand abwarten. |
| `possible_duplicate_in_libri` | Gleicher Empfänger und Titel liegen schon bei Libri: dort prüfen. |
| `libri_history_check_failed` | Dublettensuche funktioniert nicht; Live ist blockiert. Code anpassen. |
| `tracking_write_unconfirmed` | Im Seller Center nachsehen. Ist das Tracking eingetragen, im State den Status auf `synced` setzen. |
| `delivery_note_overdue` | Libri-Auftrag prüfen (Frist 36 Stunden). |
| `tracking_ready_not_sent` | Shadow hat den Lieferschein zugeordnet: Tracking im Seller Center eintragen oder Live-Lauf für diese Bestellung freigeben. |
| `libri_login_failed` | Login im Browser prüfen (immer `www.mein.libri.de`); nicht wiederholt anstoßen. |
| Adress-, ISBN-, Preis-, Bestands-, Storno-Codes | Bestellung von Hand bearbeiten. |

Retouren: Die Pipeline bearbeitet nur Bestellungen, die noch auf Versand warten,
und blockiert Storno-Anfragen. Retouren und Erstattungen bleiben manuell.

## Go-live-Checkliste

**1. Shadow**

- [ ] Manueller Shadow-Lauf grün, "Writes to TikTok/Libri: none".
- [ ] "Mein.Libri check: ok" (die Dublettenprüfung sieht eine bekannte
      Bestellung).
- [ ] Mehrere Tage Zeitplan-Läufe ohne technische Fehler.
- [ ] Mindestens eine echte offene Bestellung wurde korrekt geplant.

**2. Test mit einer echten Musterbestellung** (Paul löst sie aus)

- [ ] Warenkorb in Mein.Libri ist leer.
- [ ] Shadow-Lauf zeigt die Bestellung; Titel, Menge, Wert stimmen.
- [ ] `gh variable set ORDER_AUTOMATION_LIVE -R FREYHOFER/tiktokshop --body true`
- [ ] Live-Lauf mit `order_suffix` dieser Bestellung.
- [ ] In Mein.Libri genau **eine** Bestellung mit richtiger Adresse und Referenz.
- [ ] Kein Problem `libri_reference_not_readable`.
- [ ] Zweiter identischer Lauf bestellt **nicht** erneut.
- [ ] Nach Versand: Shadow zeigt "would hand tracking to TikTok", dann derselbe
      Live-Lauf; Tracking im Seller Center prüfen.
- [ ] Variable wieder auf `false`.

**3. Scharf schalten** (eigene Entscheidung von Paul)

Zeitplan-Läufe können technisch nicht live bestellen. Automatischer Live-Betrieb
braucht eine bewusste, geprüfte Codeänderung (Live ohne einzeln benannte
Bestellung und im Zeitplan).

## Katalog

- Der Lauf `tiktok-weekly-catalog-rotation.yml` erzeugt Kandidaten. Review-Queue
  sind `review_hold.csv` (mit Gründen, z. B. bekannte Dark Romance),
  `rejects.csv`, `candidate_report.csv` und das Rotationslog im Run-Artifact:
  `gh run download <run-id> -R FREYHOFER/tiktokshop`.
- Titel ohne TikTok-Hersteller-ID werden übersprungen und im Report genannt.
- Muse prüft die Qualität. Keine radikale Rotation: höchstens 3 Titel je Lauf.
- Verkaufssignal sind ausschließlich TikTok-Bestelldaten, keine Kassendaten.
- Das Preset `tiktok-daily` bleibt manuell; nicht ohne Review live schalten.

## Datenschutz

Das Repository ist **öffentlich**, damit auch Logs, Artifacts und
State-Dateien. Deshalb: keine Namen, Adressen, Bestellpakete oder Libri-Seiten in
Logs, Issues, Artifacts oder Commits; Order- und Trackingnummern nur maskiert.
Die State-Dateien enthalten Order-IDs und Trackingnummern. In älteren Commits
von `libri_tracking_sync_state.json` stehen noch Empfängernamen.
