# TikTok-Katalog-Overhaul – Plan (23.12.2026)

## Befund Ist-Zustand
- Rotation läuft wöchentlich (Mo 04:30), Workflow cappt replace_count hart auf 3, Preflight bricht bei >3 Creates ab. Collect: 100 Kandidaten, 20/Quelle, nur 5 Novitäten-Labels. Fetch 100, Pipeline-Limit 30, nur "green" ins Workbook.
- BookTok-Quellen existieren im Code (Priorität 1–4: BOOKT/BOOKN/BOOKY/BOOKE), werden vom Workflow aber nicht genutzt. Bestseller ebenfalls nicht.
- Retire-Kriterium bisher nur: ACTIVATE + TikTok-Menge != 0 + Libri-Bestand <= 0. Keine Verkaufsdaten, kein Alter, kein TikTok-Fit. "Nie verkauft / veraltet / passt nicht" ist damit nicht abbildbar.
- Pipeline blockt BookTok-Kern als "review": dark romance, spice/spicy, erotik (nur green wird hochgeladen). Run #40: green=3, review=3, reject=93 von 99.
- Pre-Release unmöglich: Bestand 0 = reject_out_of_stock, Erscheinungsdatum wird geparst, aber nie genutzt.

## Neue Kriterien (dieser PR, nur Skripte)
1. collect_libri_candidates.py --preset tiktok-daily: BookTok zuerst, dann Belletristik/Krimi/SciFi-Fantasy/Kinder-Jugend Novitäten + Bestseller (Priorität <= 24).
2. tiktok_libri_pipeline.py: TikTok-Fit-Score (Romance/Dark Romance/New Adult/Romantasy/YA/Thriller/BookTok-Quelle), Sortierung green + Score + Rang. Dark Romance/Spice nicht mehr Review-Blocker (18+ bleibt Review).
3. Pre-Release: --prerelease-days 45 (Default). Bestand 0 + Erscheinen in <=45 Tagen = green, Menge 0, Beschreibung "Erscheint am … Vorbestellung, Versand ab Erscheinungstag".
4. rotate_tiktok_catalog.py: --sales-csv (ean,sold_units,last_sale_date) + --retire-never-sold + --retire-stale-sale-days N. Retire-Grund wird im Audit-Log ausgewiesen (never_sold/stale_sale/libri_stock_lte_0). Retire = Bestand auf 0 setzen, kein Löschen.

## Workflow-Änderungen (später per Browser, nicht in diesem PR)
- Cron täglich statt wöchentlich (z. B. 04:30), replace_count-Cap 3 -> 25, Preflight-Grenze entsprechend.
- Collect: --preset tiktok-daily --limit 300 --limit-per-source 50; Fetch --limit 300; Pipeline --limit 100.
- Sales-CSV erzeugen (TikTok-Order-Export/API) und --retire-never-sold --retire-stale-sale-days 180 übergeben. Erst Dry Run, Liste prüfen, dann live in Tranchen (z. B. 25/Tag), damit nicht der ganze Shop auf einmal leer läuft.
- Achtung Pre-Release: Menge 0 = nicht bestellbar, nur sichtbar/Vorbestellung im Text. Echte Vorbestellung mit Versanddatum kann TikTok so nicht; Inventory-Workflow setzt Menge bei Libri-Verfügbarkeit hoch.

## Offene Entscheidungen Paul
- Tranchen-Größe pro Tag (Vorschlag 25), Stale-Grenze (Vorschlag 180 Tage ohne Verkauf), Pre-Release-Fenster (45 Tage).
- Verkaufsdaten-Quelle bestätigen: Order-Automation kennt Bestellungen, aber kein Sales-Export im Repo gefunden.

## Stand 25.12.2026: konservative Vorgaben (ersetzt abweichende Punkte oben)
- Dark Romance/Spice/Erotik bleibt "review" (kein automatischer Upload) bis zur Entscheidung.
- Pre-Release ist aus (--prerelease-days 0); Listing mit Menge 0 ist noch nicht gegen TikTok geprüft.
- "Nie verkauft" greift nur mit first_listed_date älter als 90 Tage; ohne Listungsalter bleibt der Titel.

## Preset tiktok-daily (Opt-in, nicht aktiviert)

- Workflow: nur manueller Dispatch mit `preset=tiktok-daily` (Default `none`); der Wochen-Cron nutzt nie ein Preset.
- Dry Run: `gh workflow run tiktok-weekly-catalog-rotation.yml -f preset=tiktok-daily -f dry_run=true`
- CLI: `collect_libri_candidates.py --preset tiktok-daily` (300 Kandidaten, 50 je Quelle), `rotate_tiktok_catalog.py --preset tiktok-daily` (hart max. 3 neue Titel).
- Fetch-Limit 300 und Pipeline-Limit 100 setzt der Workflow.
- Unverändert: Dark Romance/Spice nur Review, Pre-Release aus, Never-Sold erst nach >90 Tagen Listing-Alter.
- Befund Dry Run 25.12.: Bei Limit 300 füllen BookTok (58) und Bestseller (242) alles; Novitäten fallen im Preset weg.
- Titel ohne Hersteller-ID in TIKTOK_MANUFACTURER_IDS_JSON werden übersprungen, die nächsten grünen Titel rücken nach; der Run-Report nennt die betroffenen Verlage (gilt mit und ohne Preset).
- Bekannte Dark-Romance/Spice-Autoren und -Reihen stehen in REVIEW_AUTHORS/REVIEW_SERIES (tiktok_libri_pipeline.py) und bleiben "review".
