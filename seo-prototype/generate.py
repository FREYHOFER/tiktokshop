"""Statischer Generator für indexierbare Buchseiten (Prototyp, kein Deploy).

Liest eine Katalog-CSV (nur lesend) und schreibt nach --out:
index.html (ggf. seite-N.html), buecher/<titel-slug>-<isbn>.html, sitemap.xml
(bei Bedarf Sitemap-Index mit sitemap-N.xml), robots.txt, style.css.
Fehlerhafte Zeilen brechen den Lauf nicht ab, sondern landen im Report (CSV).
Nur Standardbibliothek, ohne Zeitstempel: gleiche Eingabe ergibt gleiche Ausgabe.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter
from decimal import Decimal
from functools import lru_cache
from html import escape, unescape
from pathlib import Path
from string import Template
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

HERE = Path(__file__).resolve().parent
DEFAULT_INPUT = HERE.parent / "inputs" / "first5_bestseller_manual.csv"
DEFAULT_CONFIG = HERE / "config.json"
DEFAULT_OUT = HERE / "example-output"
REQUIRED_COLUMNS = ("title", "author", "ean", "price")
SITEMAP_LIMIT = 50_000  # Obergrenze laut sitemaps.org
INDEX_PAGE_SIZE = 100
SLUG_MAX = 60
TITLE_TAG_MAX = 70
META_MAX = 160
TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "æ": "ae",
                          "œ": "oe", "ø": "o", "ł": "l", "đ": "d"})
NAME_SUFFIXES = {"jr.", "jr", "sr.", "sr", "ii", "iii", "iv"}
BOOK_FORMATS = (("gebunden", "Hardcover"), ("hardcover", "Hardcover"), ("kartoniert", "Paperback"),
                ("broschur", "Paperback"), ("taschenbuch", "Paperback"), ("paperback", "Paperback"),
                ("e-book", "EBook"), ("ebook", "EBook"))
LANGUAGES = {"deutsch": "de", "englisch": "en", "französisch": "fr", "spanisch": "es", "italienisch": "it"}


def valid_isbn13(value: str) -> bool:
    if len(value) != 13 or not (value.isascii() and value.isdigit()) or not value.startswith(("978", "979")):
        return False
    return sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(value)) % 10 == 0


def parse_price(raw: str) -> str | None:
    """Gibt '17.00' zurück oder None, wenn kein eindeutiger Preis vorliegt."""
    match = re.fullmatch(r"(\d{1,4}(?:[.,]\d{1,2})?)\s*(?:€|EUR)?", raw.strip(), re.ASCII)
    if not match:
        return None
    price = Decimal(match.group(1).replace(",", "."))
    return f"{price:.2f}" if price > 0 else None


def natural_name(author: str) -> str:
    """'Nachname, Vorname' -> 'Vorname Nachname'; alles andere bleibt unverändert."""
    parts = [p.strip() for p in author.split(",")]
    if len(parts) == 2 and all(parts) and parts[1].lower() not in NAME_SUFFIXES:
        return f"{parts[1]} {parts[0]}"
    return author.strip()


def clean(value: str) -> str:
    """NFC, ohne Steuerzeichen, Leerraum zusammengefasst."""
    value = unicodedata.normalize("NFC", value)
    value = "".join(c for c in value if c.isspace() or unicodedata.category(c) not in ("Cc", "Cs"))
    return " ".join(value.split())


def clean_description(value: str) -> str:
    """Entfernt übliche Formatierungs-Tags und löst HTML-Entities aus Katalogexporten auf."""
    value = re.sub(r"</?(?:p|br|b|i|u|em|strong|ul|ol|li|span|div)\b[^<>]*>", " ", value, flags=re.I)
    return clean(unescape(value))


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower().translate(TRANSLIT)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    if len(slug) > SLUG_MAX:
        cut = slug[:SLUG_MAX + 1]
        slug = (cut.rsplit("-", 1)[0] if "-" in cut else slug[:SLUG_MAX]).strip("-")
    return slug or "buch"


def shorten(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    head = cut.rsplit(" ", 1)[0] if " " in cut[limit // 2:] else cut[:-1]
    return head.rstrip(" ,;:-–") + "…"


def load_books(path: Path) -> tuple[list[dict], list[dict]]:
    """Liefert (Bücher, Report). Report-Einträge: line, severity, isbn, title, reason."""
    rows: dict[str, list[dict]] = {}
    report: list[dict] = []
    csv.field_size_limit(10_000_000)
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, strict=True)
            missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"{path.name}: Spalten fehlen: {', '.join(missing)} (Trennzeichen muss ',' sein)")
            for row in reader:
                _add_row(row, reader.line_num, rows, report)
    except (UnicodeDecodeError, csv.Error) as error:
        raise ValueError(f"{path.name} ist keine gültige UTF-8-CSV: {error}") from error
    books = [_merge(candidates, report) for candidates in rows.values()]
    report.sort(key=lambda e: e["line"])
    return sorted(books, key=lambda b: (slugify(b["title"]), b["isbn"])), report


def _entry(line: int, severity: str, isbn: str, title: str, reason: str) -> dict:
    return {"line": line, "severity": severity, "isbn": isbn, "title": shorten(title, 80), "reason": reason}


def _merge(candidates: list[dict], report: list) -> dict:
    """Ein Buch je ISBN, unabhängig von der Zeilenreihenfolge: die vollständigste Zeile gewinnt."""
    def rank(book: dict) -> tuple:
        content = [str(v or "") for k, v in book.items() if k != "line"]
        return (-sum(map(bool, content)), content)

    book, *others = sorted(candidates, key=rank)
    prices = {b["price"] for b in candidates if b["price"]}
    conflict = len(prices) > 1
    book["price"] = next(iter(prices)) if len(prices) == 1 else None
    for other in others:
        reason = f"ISBN doppelt, Zeile {book['line']} wird verwendet"
        if other["title"] != book["title"]:
            reason += "; Titel weicht ab"
        if conflict:
            reason += "; Preise widersprechen sich, Preis wird nicht angezeigt"
        report.append(_entry(other["line"], "skipped", other["isbn"], other["title"], reason))
    if not prices:
        reason = "Preis nicht eindeutig lesbar" if book["price_raw"] else "Preis fehlt"
        report.append(_entry(book["line"], "warning", book["isbn"], book["title"], reason))
    return book


def _add_row(row: dict, line: int, rows: dict, report: list) -> None:
    def raw(name: str) -> str:
        return (row.get(name) or "").strip()

    def skip(reason: str) -> None:
        report.append(_entry(line, "skipped", isbn, title, reason))

    isbn = re.sub(r"[\s-]", "", raw("ean"))
    title = clean(raw("title"))
    author_raw = raw("author")
    # Mehr/weniger Felder als Spalten: Werte sind vermutlich verrutscht.
    if None in row or None in row.values():
        return skip("Spaltenzahl passt nicht zur Kopfzeile")
    if "\n" in raw("title") or "\n" in author_raw:
        return skip("Zeilenumbruch in Titel/Autor (Anführungszeichen prüfen)")
    authors = [natural_name(a) for a in clean(author_raw).split(";") if a.strip()]
    problems = []
    if not isbn:
        problems.append("ISBN fehlt")
    elif not valid_isbn13(isbn):
        problems.append("ISBN ungültig")
    if not title:
        problems.append("Titel fehlt")
    if not authors:
        problems.append("Autor fehlt")
    if problems:
        return skip("; ".join(problems))

    rows.setdefault(isbn, []).append({
        "isbn": isbn,
        "line": line,
        "title": title,
        "authors": authors,
        "author": ", ".join(authors),
        "subtitle": clean(raw("subtitle")),
        "publisher": clean(raw("publisher")),
        "language": clean(raw("language")),
        "binding": clean(raw("binding")),
        "price": parse_price(raw("price")),
        "price_raw": raw("price"),
        "description": clean_description(raw("blurb")),
    })


def write_report(path: Path, report: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, ["line", "severity", "isbn", "title", "reason"])
        writer.writeheader()
        for entry in report:
            # Katalogtexte dürfen beim Öffnen in Excel nicht als Formel laufen.
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                             for k, v in entry.items()})


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    base = str(config.get("base_url", "")).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.netloc or parts.query or parts.fragment:
        raise ValueError("base_url muss eine https-URL ohne Query/Fragment sein")
    config["base_url"] = base
    return config


def book_path(book: dict) -> str:
    # Die ISBN macht den Pfad eindeutig, unabhängig von Reihenfolge und anderen Titeln.
    return f"buecher/{slugify(book['title'])}-{book['isbn']}.html"


def title_tags(books: list[dict], site_name: str) -> dict[str, str]:
    """Eindeutiger <title> je Buch; gleiche Kurztitel bekommen die ISBN angehängt."""
    short = {b["isbn"]: shorten(b["title"], TITLE_TAG_MAX) for b in books}
    counts = Counter(t.casefold() for t in short.values())
    return {isbn: f"{t} (ISBN {isbn}) – {site_name}" if counts[t.casefold()] > 1 else f"{t} – {site_name}"
            for isbn, t in short.items()}


def json_ld(book: dict, url: str, currency: str) -> str:
    persons = [{"@type": "Person", "name": name} for name in book["authors"]]
    data = {
        "@context": "https://schema.org",
        "@type": "Book",
        "name": book["title"],
        "author": persons[0] if len(persons) == 1 else persons,
        "isbn": book["isbn"],
        "url": url,
    }
    if book["publisher"]:
        data["publisher"] = {"@type": "Organization", "name": book["publisher"]}
    if book["description"]:
        data["description"] = book["description"]
    language = LANGUAGES.get(book["language"].lower())
    if language:
        data["inLanguage"] = language
    book_format = next((f for key, f in BOOK_FORMATS if key in book["binding"].lower()), None)
    if book_format:
        data["bookFormat"] = f"https://schema.org/{book_format}"
    # Bewusst ohne availability/priceValidUntil: dafür gibt es keine verlässlichen Daten.
    if book["price"]:
        data["offers"] = {"@type": "Offer", "price": book["price"], "priceCurrency": currency}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # Verhindert, dass Katalogtexte den <script>-Block beenden.
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


@lru_cache(maxsize=None)
def template(name: str) -> Template:
    return Template((HERE / "templates" / name).read_text(encoding="utf-8"))


def render_book(book: dict, config: dict, title_tag: str) -> str:
    url = f"{config['base_url']}/{book_path(book)}"
    rows = [("Autor", book["author"]), ("ISBN", book["isbn"]), ("Verlag", book["publisher"]),
            ("Einband", book["binding"]), ("Sprache", book["language"])]
    if book["price"]:
        rows.append(("Preis", f"{book['price'].replace('.', ',')} {config['currency']}"))
    details = "\n".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in rows if v)
    subtitle = f'<p class="subtitle">{escape(book["subtitle"])}</p>' if book["subtitle"] else ""
    description = (f"<h2>Beschreibung</h2>\n<p>{escape(book['description'])}</p>"
                   if book["description"] else "")
    suffix = f", ISBN {book['isbn']}"
    meta = shorten(f"{book['title']} von {book['author']}", META_MAX - len(suffix)) + suffix
    return template("book.html").substitute(
        title=escape(book["title"]),
        title_tag=escape(title_tag),
        site_name=escape(config["site_name"]),
        meta_description=escape(meta),
        canonical=escape(url),
        subtitle=subtitle,
        details=details,
        description=description,
        json_ld=json_ld(book, url, config["currency"]),
    )


def index_path(number: int) -> str:
    return "index.html" if number == 1 else f"seite-{number}.html"


def render_index(books: list[dict], config: dict, number: int, total: int) -> str:
    items = "\n".join(
        f'<li><a href="{book_path(b)}">{escape(b["title"])}</a> – {escape(b["author"])}</li>'
        for b in books
    )
    page = f" – Seite {number}" if number > 1 else ""
    pager = ""
    if total > 1:
        links = " ".join(
            f'<span aria-current="page">{n}</span>' if n == number else f'<a href="{index_path(n)}">{n}</a>'
            for n in range(1, total + 1))
        pager = f'<p class="pager">Seiten: {links}</p>'
    url = config["base_url"] + "/" + ("" if number == 1 else index_path(number))
    return template("index.html").substitute(
        site_name=escape(config["site_name"]),
        page=page,
        canonical=escape(url),
        items=items,
        pager=pager,
    )


def _xml(root: str, tag: str, urls: list[str]) -> str:
    entries = "\n".join(f"  <{tag}><loc>{xml_escape(u)}</loc></{tag}>" for u in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<{root} xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{entries}\n</{root}>\n")


def sitemaps(urls: list[str], base: str, size: int = SITEMAP_LIMIT) -> dict[str, str]:
    """Dateiname -> Inhalt. Ab mehr als `size` URLs wird sitemap.xml zum Sitemap-Index."""
    if not 1 <= size <= SITEMAP_LIMIT:
        raise ValueError(f"sitemap_size muss zwischen 1 und {SITEMAP_LIMIT} liegen")
    if len(urls) <= size:
        return {"sitemap.xml": _xml("urlset", "url", urls)}
    parts = {f"sitemap-{n}.xml": _xml("urlset", "url", urls[start:start + size])
             for n, start in enumerate(range(0, len(urls), size), start=1)}
    parts["sitemap.xml"] = _xml("sitemapindex", "sitemap", [f"{base}/{name}" for name in parts])
    return parts


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def remove_generated(out: Path) -> None:
    """Löscht nur Dateien, die nach Namensschema vom Generator stammen."""
    for folder, pattern in ((out / "buecher", r"(?:[a-z0-9-]+-)?97[89]\d{10}\.html"),
                            (out, r"seite-\d+\.html|sitemap-\d+\.xml")):
        for old in folder.glob("*"):
            if old.is_file() and re.fullmatch(pattern, old.name):
                old.unlink()


def generate(input_csv: Path, config_path: Path, out: Path, *, report_path: Path | None = None,
             sitemap_size: int = SITEMAP_LIMIT,
             page_size: int = INDEX_PAGE_SIZE) -> tuple[list[dict], list[dict]]:
    config = load_config(config_path)
    books, report = load_books(input_csv)
    if report_path:
        write_report(report_path, report)
    if not books:
        # Bestehende Ausgabe bleibt stehen: ein kaputter Export soll nichts leeren.
        raise ValueError(f"Keine verwendbaren Bücher in {input_csv}")
    base = config["base_url"]
    chunks = [books[i:i + page_size] for i in range(0, len(books), page_size)]
    urls = [base + "/"] + [f"{base}/{index_path(n)}" for n in range(2, len(chunks) + 1)]
    urls += [f"{base}/{book_path(b)}" for b in books]
    maps = sitemaps(urls, base, sitemap_size)

    remove_generated(out)
    tags = title_tags(books, config["site_name"])
    for book in books:
        write(out / book_path(book), render_book(book, config, tags[book["isbn"]]))
    for number, chunk in enumerate(chunks, start=1):
        write(out / index_path(number), render_index(chunk, config, number, len(chunks)))
    for name, content in maps.items():
        write(out / name, content)
    write(out / "robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {base}/sitemap.xml\n")
    write(out / "style.css", (HERE / "templates" / "style.css").read_text(encoding="utf-8"))
    return books, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--report", type=Path, help="Standard: <out>.report.csv neben dem Ausgabeordner")
    args = parser.parse_args(argv)
    report_path = args.report or args.out.resolve().with_name(args.out.resolve().name + ".report.csv")
    try:
        books, report = generate(args.input, args.config, args.out, report_path=report_path)
    except ValueError as error:
        print(f"Fehler: {error}", file=sys.stderr)
        return 1
    counts = Counter(entry["severity"] for entry in report)
    print(f"{len(books)} Buchseiten nach {args.out} erzeugt; {counts['skipped']} Zeilen übersprungen, "
          f"{counts['warning']} Warnungen (Report: {report_path})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
