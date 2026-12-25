"""Statischer Generator für indexierbare Buchseiten (Prototyp, kein Deploy).

Liest eine Katalog-CSV (nur lesend) und schreibt nach --out:
index.html, buecher/<isbn>.html, sitemap.xml, robots.txt, style.css.
Nur Standardbibliothek, ohne Zeitstempel: gleiche Eingabe ergibt gleiche Ausgabe.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from decimal import Decimal, InvalidOperation
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import urlsplit
from xml.sax.saxutils import escape as xml_escape

HERE = Path(__file__).resolve().parent
DEFAULT_INPUT = HERE.parent / "inputs" / "first5_bestseller_manual.csv"
DEFAULT_CONFIG = HERE / "config.json"
DEFAULT_OUT = HERE / "example-output"


def valid_isbn13(value: str) -> bool:
    if len(value) != 13 or not (value.isascii() and value.isdigit()) or not value.startswith(("978", "979")):
        return False
    return sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(value)) % 10 == 0


def parse_price(raw: str) -> str | None:
    """Gibt '17.00' zurück oder None, wenn kein brauchbarer Preis vorliegt."""
    try:
        price = Decimal(raw.strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not price.is_finite() or price <= 0:
        return None
    return f"{price:.2f}"


def natural_name(author: str) -> str:
    """'Nachname, Vorname' -> 'Vorname Nachname'; alles andere bleibt unverändert."""
    parts = [p.strip() for p in author.split(",")]
    return f"{parts[1]} {parts[0]}" if len(parts) == 2 and all(parts) else author.strip()


def load_books(path: Path) -> list[dict]:
    books: dict[str, dict] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), start=2):
            field = lambda name: (row.get(name) or "").strip()
            isbn, title, author = field("ean"), field("title"), natural_name(field("author"))
            if not (valid_isbn13(isbn) and title and author):
                print(f"Übersprungen (Zeile {line}): ISBN, Titel oder Autor fehlt/ungültig", file=sys.stderr)
                continue
            if isbn in books:
                raise ValueError(f"ISBN doppelt in {path.name}: {isbn}")
            books[isbn] = {
                "isbn": isbn,
                "title": title,
                "author": author,
                "subtitle": field("subtitle"),
                "publisher": field("publisher"),
                "language": field("language"),
                "binding": field("binding"),
                "price": parse_price(field("price")),
                "description": field("blurb"),
            }
    if not books:
        raise ValueError(f"Keine verwendbaren Bücher in {path}")
    return sorted(books.values(), key=lambda b: (b["title"].casefold(), b["isbn"]))


def load_config(path: Path) -> dict:
    config = json.loads(path.read_text(encoding="utf-8"))
    base = str(config.get("base_url", "")).rstrip("/")
    parts = urlsplit(base)
    if parts.scheme != "https" or not parts.netloc or parts.query or parts.fragment:
        raise ValueError("base_url muss eine https-URL ohne Query/Fragment sein")
    config["base_url"] = base
    return config


def book_path(book: dict) -> str:
    return f"buecher/{book['isbn']}.html"


def json_ld(book: dict, url: str, currency: str) -> str:
    data = {
        "@context": "https://schema.org",
        "@type": "Book",
        "name": book["title"],
        "author": {"@type": "Person", "name": book["author"]},
        "isbn": book["isbn"],
        "url": url,
    }
    if book["publisher"]:
        data["publisher"] = {"@type": "Organization", "name": book["publisher"]}
    if book["description"]:
        data["description"] = book["description"]
    if book["language"] == "Deutsch":
        data["inLanguage"] = "de"
    # Bewusst ohne availability/priceValidUntil: dafür gibt es keine verlässlichen Daten.
    if book["price"]:
        data["offers"] = {"@type": "Offer", "price": book["price"], "priceCurrency": currency}
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # Verhindert, dass Katalogtexte den <script>-Block beenden.
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def template(name: str) -> Template:
    return Template((HERE / "templates" / name).read_text(encoding="utf-8"))


def render_book(book: dict, config: dict) -> str:
    url = f"{config['base_url']}/{book_path(book)}"
    rows = [("Autor", book["author"]), ("ISBN", book["isbn"]), ("Verlag", book["publisher"]),
            ("Einband", book["binding"]), ("Sprache", book["language"])]
    if book["price"]:
        rows.append(("Preis", f"{book['price'].replace('.', ',')} {config['currency']}"))
    details = "\n".join(f"<dt>{escape(k)}</dt><dd>{escape(v)}</dd>" for k, v in rows if v)
    subtitle = f'<p class="subtitle">{escape(book["subtitle"])}</p>' if book["subtitle"] else ""
    description = (f"<h2>Beschreibung</h2>\n<p>{escape(book['description'])}</p>"
                   if book["description"] else "")
    meta = f"{book['title']} von {book['author']}, ISBN {book['isbn']}"
    return template("book.html").substitute(
        title=escape(book["title"]),
        site_name=escape(config["site_name"]),
        meta_description=escape(meta),
        canonical=escape(url),
        subtitle=subtitle,
        details=details,
        description=description,
        json_ld=json_ld(book, url, config["currency"]),
    )


def render_index(books: list[dict], config: dict) -> str:
    items = "\n".join(
        f'<li><a href="{book_path(b)}">{escape(b["title"])}</a> – {escape(b["author"])}</li>'
        for b in books
    )
    return template("index.html").substitute(
        site_name=escape(config["site_name"]),
        canonical=escape(config["base_url"] + "/"),
        items=items,
    )


def render_sitemap(books: list[dict], base: str) -> str:
    urls = [base + "/"] + [f"{base}/{book_path(b)}" for b in books]
    entries = "\n".join(f"  <url><loc>{xml_escape(u)}</loc></url>" for u in urls)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{entries}\n</urlset>\n")


def write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def generate(input_csv: Path, config_path: Path, out: Path) -> list[dict]:
    config = load_config(config_path)
    books = load_books(input_csv)
    # Seiten entfernter Bücher löschen, damit sie nicht liegen bleiben.
    for old in (out / "buecher").glob("*.html"):
        if valid_isbn13(old.stem):
            old.unlink()
    for book in books:
        write(out / book_path(book), render_book(book, config))
    write(out / "index.html", render_index(books, config))
    write(out / "sitemap.xml", render_sitemap(books, config["base_url"]))
    write(out / "robots.txt", f"User-agent: *\nAllow: /\n\nSitemap: {config['base_url']}/sitemap.xml\n")
    write(out / "style.css", (HERE / "templates" / "style.css").read_text(encoding="utf-8"))
    return books


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    books = generate(args.input, args.config, args.out)
    print(f"{len(books)} Buchseiten nach {args.out} erzeugt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
