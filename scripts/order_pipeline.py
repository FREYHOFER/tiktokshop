#!/usr/bin/env python3
"""Order pipeline: TikTok -> checks -> Mein.Libri -> tracking -> TikTok.

Shadow mode (default) only reads and writes a report without customer data.
Live mode handles exactly one explicitly named order per run and needs the
variables described in docs/hybrid-automation.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import order_safety as safety  # noqa: E402
import refresh_tiktok_access_token  # noqa: E402
import libri_customer_submit as libri_submit  # noqa: E402
import sync_libri_tracking_to_tiktok as tracking  # noqa: E402
from fetch_libri_product_pages import PRODUCT_URL, fetch, load_env_file, login  # noqa: E402
from tiktok_libri_pipeline import parse_libri_detail_html  # noqa: E402
from tiktok_order_automation import (  # noqa: E402
    TikTokShopClient,
    clean,
    extract_ean,
    normalize_api_order,
    parse_int,
    verified_ean_override,
)

ORDERS_URL = "https://www.mein.libri.de/Auftrag/Bestellungen.html"
HISTORY_DAYS = 365

DEFAULT_MAX_ORDERS = 3
DEFAULT_MAX_VALUE_EUR = 100.0
HARD_MAX_ORDERS = 10
HARD_MAX_VALUE_EUR = 500.0
MAX_QUANTITY_PER_TITLE = 5
DELIVERY_NOTE_GRACE_HOURS = 36
DELIVERY_NOTE_LOOKBACK_HOURS = 24 * 45
ALARM_MARKER = "<!-- order-automation-alarm -->"
ALARM_TITLE = "TikTok order automation needs attention"

NEXT_STEPS = {
    "already_in_libri_history": "In Mein.Libri pruefen: Die Bestellung existiert dort bereits. Nicht erneut bestellen.",
    "prepared_earlier_never_confirmed": "Aeltere Bestellung ohne bestaetigte Libri-Uebergabe: in Mein.Libri und Seller Center pruefen und ggf. von Hand bestellen.",
    "previous_submission_unconfirmed": "Libri-Uebergabe unklar: in Mein.Libri nach der TikTok-Order-ID suchen. Nie blind neu bestellen.",
    "libri_history_unknown": "Mein.Libri-Bestellhistorie konnte nicht sicher gelesen werden. Von Hand pruefen.",
    "possible_duplicate_in_libri": "In Mein.Libri gibt es schon eine Bestellung mit gleichem Empfaenger und Titel. Vor jeder Bestellung pruefen.",
    "libri_reference_not_readable": "Bestellt, aber die Referenz ist in Mein.Libri nicht wiederzufinden: dort pruefen.",
    "libri_history_check_failed": "Die Dublettenpruefung besteht den Selbsttest nicht. Live ist blockiert, bis der Parser angepasst ist.",
    "libri_login_failed": "Zugang unter https://www.mein.libri.de/Login.html pruefen; nicht in kurzer Folge wiederholen.",
    "tiktok_read_failed": "Run-Log pruefen; meist TikTok-Token erneuern (Secret TIKTOK_REFRESH_TOKEN im Environment shop).",
    "run_limit_exceeded": "Obergrenze erreicht: Bestellungen pruefen, dann ORDER_AUTOMATION_MAX_ORDERS / _MAX_VALUE_EUR bewusst anpassen.",
    "delivery_note_overdue": "Lieferschein fehlt: Status der Libri-Bestellung in Mein.Libri pruefen.",
    "tracking_write_unconfirmed": "Versandbestaetigung unklar: im Seller Center pruefen. Nicht erneut senden.",
    "tracking_ready_not_sent": "Lieferschein ist da, TikTok kennt das Tracking noch nicht: im Seller Center eintragen oder einen Live-Lauf freigeben.",
}
DEFAULT_NEXT_STEP = "Bestellung im Seller Center pruefen und von Hand bearbeiten (docs/hybrid-automation.md)."


@dataclass
class Decision:
    order_id: str
    action: str = "review"  # submit | await_delivery | sync_tracking | review
    reasons: list[str] = field(default_factory=list)
    items: dict[str, int] = field(default_factory=dict)
    value: float = 0.0
    sample: bool = False
    result: str = ""
    customer: dict = field(default_factory=dict)  # never written to the report
    titles: dict = field(default_factory=dict)


@dataclass
class Report:
    mode: str
    stopped: str = ""
    awaiting: int = 0
    decisions: list[Decision] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    libri_check: str = "not_needed"
    writes: list[str] = field(default_factory=list)
    blocked_writes: int = 0


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def parse_money(value: object) -> float | None:
    try:
        number = float(clean(value).replace(",", "."))
    except ValueError:
        return None
    return number if number > 0 else None


def valid_isbn13(value: str) -> bool:
    if not re.fullmatch(r"97[89]\d{10}", value):
        return False
    return sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(value)) % 10 == 0


def build_customer(raw: dict) -> tuple[dict[str, str], list[str]]:
    address = raw.get("recipient_address") or {}
    order = normalize_api_order(raw, "tiktok_api")
    reasons: list[str] = []
    line1, line2 = clean(address.get("address_line1")), clean(address.get("address_line2"))
    street = line1
    if clean(address.get("address_line3")) or clean(address.get("address_line4")):
        reasons.append("address_additional_line")
    if line2:
        if not re.search(r"\d", line1) and re.fullmatch(r"\d+\s*[a-zA-Z]?(\s*[-/]\s*\d+\s*[a-zA-Z]?)?", line2):
            street = f"{line1} {line2}"
        else:
            reasons.append("address_additional_line")
    customer = {
        "name": order.address.name,
        "firma": "",
        "strasse": street,
        "plz": order.address.zipcode,
        "ort": order.address.city,
        "country": order.address.country.upper(),
    }
    if not all(customer[key] for key in ("name", "strasse", "plz", "ort", "country")):
        reasons.append("address_incomplete")
    elif any("*" in value for value in customer.values()):
        reasons.append("address_masked")
    else:
        digits = {"DE": 5, "AT": 4, "CH": 4}.get(customer["country"])
        if not digits:
            reasons.append("country_not_supported")
        elif not re.fullmatch(rf"\d{{{digits}}}", customer["plz"]):
            reasons.append("zipcode_invalid")
        if not re.search(r"\d", street):
            reasons.append("address_missing_house_number")
    return customer, list(dict.fromkeys(reasons))


def read_items(raw: dict, sample: bool) -> tuple[dict[str, dict], list[str]]:
    reasons: list[str] = []
    items: dict[str, dict] = {}
    lines = raw.get("line_items") or []
    if not lines:
        reasons.append("no_line_items")
    for line in lines:
        display = clean(line.get("display_status")).upper()
        if display and display != "AWAITING_SHIPMENT":
            reasons.append("line_not_awaiting_shipment")
        if clean(line.get("cancel_reason")):
            reasons.append("cancellation_requested")
        sku = clean(line.get("seller_sku"))
        ean = extract_ean(sku) or verified_ean_override(sku, clean(line.get("product_name")))
        if not valid_isbn13(ean):
            reasons.append("sku_without_valid_isbn")
            continue
        currency = clean(line.get("currency")).upper()
        if currency and currency != "EUR":
            reasons.append("currency_not_eur")
        price = parse_money(line.get("original_price")) or parse_money(line.get("sale_price"))
        if price is None and not sample:
            reasons.append("price_missing")
        item = items.setdefault(
            ean, {"quantity": 0, "price": price, "title": clean(line.get("product_name")), "product_ids": set()}
        )
        item["quantity"] += parse_int(line.get("quantity"), 1) or 1
        if price is not None:
            item["price"] = min(price, item["price"] or price)
        item["product_ids"].add(clean(line.get("product_id")))
    if any(item["quantity"] > MAX_QUANTITY_PER_TITLE for item in items.values()):
        reasons.append("quantity_above_limit")
    return items, reasons


def order_checks(raw: dict, targeted: bool) -> tuple[dict, dict, list[str]]:
    sample = bool(raw.get("is_sample_order"))
    reasons: list[str] = []
    if clean(raw.get("status")).upper() != "AWAITING_SHIPMENT":
        reasons.append("status_not_awaiting_shipment")
    if raw.get("is_buyer_request_cancel") or clean(raw.get("cancel_reason")):
        reasons.append("cancellation_requested")
    if raw.get("is_on_hold_order"):
        reasons.append("on_hold")
    if sample and not targeted:
        reasons.append("sample_order_needs_confirmation")
    if clean(raw.get("fulfillment_type")).upper() == "FULFILLMENT_BY_TIKTOK":
        reasons.append("fulfilled_by_tiktok")
    packages = {clean(p.get("id")) for p in raw.get("packages") or [] if isinstance(p, dict)}
    packages |= {clean(l.get("package_id")) for l in raw.get("line_items") or []}
    if len(packages - {""}) != 1:
        reasons.append("package_ambiguous")
    customer, address_reasons = build_customer(raw)
    items, item_reasons = read_items(raw, sample)
    return customer, items, list(dict.fromkeys(reasons + address_reasons + item_reasons))


class LibriAdapter:
    """All Mein.Libri access. One login per run, writes only through the gate."""

    def __init__(self, env_path: Path, gate: safety.Gate, work_dir: Path):
        self.env_path = env_path
        self.gate = gate
        self.work_dir = work_dir
        self._opener = None
        self._customer_orders: list[dict] | None = None
        self._login_error: BaseException | None = None

    def opener(self):
        if self._login_error is not None:
            raise RuntimeError("libri_login_failed")
        if self._opener is None:
            try:
                self._opener = safety.GuardedOpener(login(self.env_path), self.gate)
            except (Exception, SystemExit) as exc:
                self._login_error = exc
                raise RuntimeError("libri_login_failed") from exc
        return self._opener

    def customer_orders(self) -> list[dict]:
        """Every Libri customer order of the last year, read from its detail page.

        Libri's reference filter finds nothing and its date presets only reach 30
        days, so the list is read with an explicit date range and matched here.
        Raises if anything is incomplete: then nothing may be ordered.
        """
        if self._customer_orders is not None:
            return self._customer_orders
        today = dt.date.today()
        query = urllib.parse.urlencode({
            "freshSearch": "1", "ps": "200", "filter[order_type]": "c",
            "filter[date_start]": (today - dt.timedelta(days=HISTORY_DAYS)).strftime("%d.%m.%Y"),
            "filter[date_end]": today.strftime("%d.%m.%Y"),
        })
        final_url, page = fetch(self.opener(), f"{ORDERS_URL}?{query}")
        if "Login.html" in final_url or "snippetModuleOrderListOverview" not in page:
            raise RuntimeError("libri order list unreadable")
        rows = re.findall(r"""(?is)<tr[^>]*class=["'][^"']*\bitem\b[^"']*["'][^>]*>(.*?)</tr>""", page)
        if len(rows) >= 200 or re.search(r"[?&]p=[2-9]", html.unescape(page)):
            raise RuntimeError("libri order list has more than one page")
        orders = []
        for row in rows:
            date = re.search(r"""(?is)<td[^>]*column-date(?![_a-z])[^>]*>\s*(\d\d\.\d\d\.\d{4})""", row)
            href = re.search(r"""href=["']([^"']*auftraege[^"']*)""", row)
            if not date or not href:
                raise RuntimeError("libri order row unreadable")
            target = urllib.parse.urljoin(ORDERS_URL, html.unescape(html.unescape(href.group(1))))
            path = urllib.parse.urlsplit(target).path
            _, detail = fetch(self.opener(), "https://www.mein.libri.de" + path)

            def cells(column: str) -> list[str]:
                found = re.findall(rf"(?is)<td[^>]*{column}[^>]*>(.*?)</td>", detail)
                return [" ".join(re.sub(r"<[^>]+>", " ", html.unescape(c)).split()) for c in found]

            references = cells("column-custom_order_position_code")
            eans = set(re.findall(r"97[89]\d{10}", " ".join(cells("column-article_number"))))
            if not references or not eans:
                raise RuntimeError("libri order detail unreadable")
            orders.append({
                "date": dt.datetime.strptime(date.group(1), "%d.%m.%Y").date(),
                "references": references,
                "eans": eans,
                "words": set(tracking.normalized_text(
                    re.sub(r"<[^>]+>", " ", html.unescape(detail))).split()),
            })
        self._customer_orders = orders
        return orders

    def forget_customer_orders(self) -> None:
        self._customer_orders = None

    def history_lookup(self, order_id: str, recipient: str = "", eans: set | None = None) -> str:
        """'found' (reference), 'possible' (same recipient and title), 'not_found' or 'unknown'."""
        try:
            orders = self.customer_orders()
        except Exception:
            return "unknown"
        for order in orders:
            for reference in order["references"]:
                for digits in re.findall(r"\d{14,}", reference):
                    # Libri may cut long references short.
                    if order_id.startswith(digits) or digits.startswith(order_id):
                        return "found"
        name = set(tracking.normalized_text(recipient).split())
        for order in orders:
            if name and name <= order["words"] and (eans or set()) & order["eans"]:
                return "possible"
        return "not_found"

    def product(self, ean: str) -> tuple[float | None, int | None]:
        _, body = fetch(self.opener(), PRODUCT_URL.format(ean=ean))
        path = self.work_dir / f"{ean}.html"
        path.write_text(body, encoding="utf-8")
        record = parse_libri_detail_html(path)
        if record.ean and ean not in re.sub(r"\D", "", record.ean):
            return None, None
        stock = record.stock if re.search(r"Bestand", body) else None
        return record.price, stock

    def delivery_notes(self) -> list:
        return tracking.fetch_delivery_notes(self.opener())

    def delivery_note_text(self, note) -> str:
        return tracking.extract_pdf_text(tracking.download_pdf(self.opener(), note))

    def prepare_checkout(self, order_dir: Path, eans: list[str], reference: str, customer: dict) -> tuple[str, str]:
        opener = self.opener()
        _, page = fetch(opener, libri_submit.ORDER_PAGE_URL)
        if not libri_submit.basket_is_empty(page) and not libri_submit.basket_matches_expected(page, eans):
            raise RuntimeError("libri_basket_not_empty")
        basket = libri_submit.ensure_eans_in_basket(opener, page, eans, order_dir)
        step_url, step_html, _ = libri_submit.post_customer_checkout_step(opener, basket, eans, reference, order_dir)
        review_url, review_html = libri_submit.post_customer_data(opener, step_url, step_html, customer, order_dir)
        libri_submit.verify_review(review_html, eans, customer, order_dir)
        return review_url, review_html

    def confirm(self, review_url: str, review_html: str, order_dir: Path) -> bool:
        return libri_submit.submit_reviewed_order(self.opener(), review_url, review_html, order_dir)


def load_state(path: Path, required: bool) -> dict:
    """Never treat a damaged state file as empty: that would allow duplicates."""
    if not path.exists():
        if required:
            raise RuntimeError(f"state file missing: {path.name}")
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise RuntimeError(f"state file invalid: {path.name}")
    return data


def git_persist(paths: list[Path]) -> None:
    """Commit and push state. Raises on failure so no write follows unsaved state."""

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True)

    git("add", *[str(path) for path in paths if path.exists()])
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        return
    git("-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit", "-m", "Update TikTok and Libri automation state")
    git("-c", "user.name=github-actions[bot]",
        "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "pull", "--rebase")
    git("push")


class Pipeline:
    def __init__(self, *, tiktok, libri, gate: safety.Gate, state_dir: Path, work_dir: Path,
                 persist=git_persist, order_suffix: str = "", max_orders: int = DEFAULT_MAX_ORDERS,
                 max_value: float = DEFAULT_MAX_VALUE_EUR, check_libri: bool = False,
                 verify_tracking=tracking.verify_dhl_tracking):
        self.tiktok = tiktok
        self.libri = libri
        self.gate = gate
        self.live = gate.live
        self.work_dir = work_dir
        self.persist = persist
        self.suffix = order_suffix
        self.max_orders = max_orders
        self.max_value = max_value
        self.check_libri = check_libri
        self.verify_tracking = verify_tracking
        self.order_path = state_dir / "order_state.json"
        self.libri_path = state_dir / "libri_order_state.json"
        self.tracking_path = state_dir / "libri_tracking_sync_state.json"
        self.report = Report(mode="live" if self.live else "shadow")
        self._active: dict[str, bool] = {}

    # ---- state -----------------------------------------------------------
    def save_and_persist(self, path: Path, data: dict) -> None:
        if not self.live:
            raise safety.WriteBlocked("Shadow mode never writes state.")
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        self.persist([self.libri_path, self.tracking_path])

    def submissions(self) -> dict:
        return self.libri_state.setdefault("libri_submissions", {})

    # ---- read phase ------------------------------------------------------
    def fetch_orders(self) -> list[dict]:
        found = self.tiktok.search_awaiting_orders("AWAITING_SHIPMENT", page_size=50, hours_back=0)
        ids = list(dict.fromkeys(clean(o.get("id") or o.get("order_id")) for o in found))
        ids = [i for i in ids if i]
        details = self.tiktok.get_order_details(ids) if ids else []
        if {clean(d.get("id")) for d in details} != set(ids):
            raise RuntimeError("order details incomplete")
        return details

    def canary(self) -> None:
        """Prove the duplicate check can see an order we know we placed."""
        oldest = dt.date.today() - dt.timedelta(days=HISTORY_DAYS - 5)
        known = sorted(
            (entry["submitted_at"][:10], set(entry["eans"]))
            for entry in self.submissions().values()
            if entry.get("status") == "submitted" and entry.get("eans")
            and entry.get("submitted_at", "")[:10] >= oldest.isoformat()
        )
        try:
            orders = self.libri.customer_orders()
        except Exception as exc:
            if str(exc) == "libri_login_failed":
                raise
            self.report.libri_check = "history_unreadable"
            self.report.errors.append("libri_history_check_failed")
            return
        if not known:
            self.report.libri_check = "login_ok_history_uncalibrated"
            return
        date, eans = dt.date.fromisoformat(known[-1][0]), known[-1][1]
        if any(eans & order["eans"] and abs((order["date"] - date).days) <= 1 for order in orders):
            self.report.libri_check = "ok"
        else:
            self.report.libri_check = f"history_check_failed(known_order_missing, listed={len(orders)})"
            self.report.errors.append("libri_history_check_failed")

    def product_reasons(self, items: dict) -> list[str]:
        reasons = []
        cipher = self.tiktok.ensure_shop_cipher()
        for product_id in sorted({pid for item in items.values() for pid in item["product_ids"]}):
            if not product_id:
                reasons.append("product_status_unknown")
                continue
            if product_id not in self._active:
                try:
                    data = self.tiktok.request(
                        "GET", f"/product/202309/products/{product_id}", params={"shop_cipher": cipher}
                    ).get("data") or {}
                except Exception:
                    reasons.append("product_status_unknown")
                    continue
                self._active[product_id] = clean(data.get("status")).upper() == "ACTIVATE"
            if not self._active[product_id]:
                reasons.append("product_not_active")
        return reasons

    def evaluate(self, raw: dict, targeted: bool) -> Decision:
        order_id = clean(raw.get("id"))
        decision = Decision(order_id=order_id, sample=bool(raw.get("is_sample_order")))
        customer, items, reasons = order_checks(raw, targeted)
        decision.items = {ean: item["quantity"] for ean, item in items.items()}
        decision.value = sum((item["price"] or 0) * item["quantity"] for item in items.values())

        entry = self.submissions().get(order_id) or {}
        legacy = (self.order_state.get("prepared_orders") or {}).get(order_id) or {}
        status = entry.get("status")
        if status == "submitted" or (not status and legacy.get("status") == "submitted_to_libri"):
            decision.action = "await_delivery"
            decision.reasons = [r for r in reasons if r in {"cancellation_requested", "on_hold"}]
            if decision.reasons:
                decision.action = "review"
            return decision
        if status:
            reasons.append("previous_submission_unconfirmed")
        elif legacy:
            reasons.append("prepared_earlier_never_confirmed")

        reasons += self.product_reasons(items)
        try:
            value = 0.0
            for ean, item in items.items():
                price, stock = self.libri.product(ean)
                if stock is None:
                    reasons.append("libri_stock_unknown")
                elif stock < item["quantity"]:
                    reasons.append("libri_out_of_stock")
                if price is None:
                    reasons.append("libri_price_unknown")
                elif not decision.sample and item["price"] is not None and item["price"] < price - 0.005:
                    reasons.append("price_below_libri_list_price")
                value += max(price or 0, item["price"] or 0) * item["quantity"]
            decision.value = value
            history = self.libri.history_lookup(order_id, customer["name"], set(items))
            if history == "found":
                reasons.append("already_in_libri_history")
            elif history == "possible":
                reasons.append("possible_duplicate_in_libri")
            elif history != "not_found" or "libri_history_check_failed" in self.report.errors:
                reasons.append("libri_history_unknown")
        except Exception:
            reasons.append("libri_unavailable")
        decision.reasons = list(dict.fromkeys(reasons))
        decision.action = "review" if decision.reasons else "submit"
        decision.customer = customer
        decision.titles = {ean: item["title"] for ean, item in items.items()}
        return decision

    def apply_limits(self, decisions: list[Decision]) -> None:
        planned = [d for d in decisions if d.action == "submit"]
        if len(planned) > self.max_orders or sum(d.value for d in planned) > self.max_value + 0.005:
            for decision in planned:
                decision.action = "review"
                decision.reasons.append("run_limit_exceeded")

    def match_delivery_notes(self, details: list[dict]) -> dict[str, object]:
        """Attach a delivery note to a submitted order only if the match is unambiguous."""
        waiting = {d.order_id: d for d in self.report.decisions if d.action == "await_delivery"}
        if not waiting:
            return {}
        orders = [normalize_api_order(raw, "tiktok_api") for raw in details]
        documents = self.tracking_state.get("documents") or {}
        used, unconfirmed = set(), {}
        for number, doc in documents.items():
            if doc.get("status") in {"synced", "already_synced", "attempted", "unconfirmed"}:
                used.add(clean((doc.get("document") or {}).get("tracking_number") or doc.get("tracking_number")))
            if doc.get("status") in {"attempted", "unconfirmed"}:
                unconfirmed[doc.get("order_id")] = number
        matches: dict[str, list] = {}
        for note in self.libri.delivery_notes():
            if not tracking.note_is_recent(note, DELIVERY_NOTE_LOOKBACK_HOURS):
                continue
            if (documents.get(note.document_number) or {}).get("status") in {"synced", "already_synced"}:
                continue
            try:
                text = self.libri.delivery_note_text(note)
                order = tracking.unique_order_match(text, orders)
            except tracking.NoMatchingOrder:
                continue
            except Exception:
                self.report.problems.append("delivery_note_ambiguous_or_unreadable")
                continue
            if order.order_id in waiting:
                matches.setdefault(order.order_id, []).append((note, text, order))

        selected = {}
        for order_id, decision in waiting.items():
            found = matches.get(order_id, [])
            entry = self.submissions().get(order_id) or {}
            try:
                submitted = dt.datetime.fromisoformat(entry.get("submitted_at", "").replace("Z", "+00:00"))
            except ValueError:
                submitted = None
            reason = ""
            if order_id in unconfirmed:
                reason = "tracking_write_unconfirmed"
            elif not found:
                age = (dt.datetime.now(dt.timezone.utc) - submitted).total_seconds() / 3600 if submitted else None
                if age is None or age >= DELIVERY_NOTE_GRACE_HOURS:
                    reason = "delivery_note_overdue"
                else:
                    continue
            elif len(found) > 1:
                reason = "multiple_delivery_notes"
            else:
                note, text, order = found[0]
                if submitted is None:
                    reason = "submission_date_unknown"
                elif dt.datetime.strptime(note.date, "%d.%m.%Y").date() < submitted.date():
                    reason = "delivery_note_older_than_order"
                elif not order.address.zipcode or order.address.zipcode not in text:
                    reason = "delivery_note_zip_mismatch"
                elif clean(note.tracking_number) in used:
                    reason = "tracking_number_reused"
                else:
                    decision.action = "sync_tracking"
                    selected[order_id] = (note, order)
                    continue
            decision.action = "review"
            decision.reasons.append(reason)
        return selected

    # ---- write phase (live, one named order) ------------------------------
    def submit(self, decision: Decision) -> None:
        current = self.tiktok.get_order_details([decision.order_id])
        _, _, reasons = order_checks(current[0], targeted=True) if current else ({}, {}, ["order_not_readable"])
        if reasons:
            decision.action, decision.reasons = "review", reasons
            return
        order_dir = self.work_dir / "submission"
        order_dir.mkdir(parents=True, exist_ok=True)
        eans = [ean for ean, quantity in decision.items.items() for _ in range(quantity)]
        (order_dir / "tiktok_order.json").write_text(
            json.dumps({"lines": [{"ean": e, "product_name": decision.titles[e]} for e in decision.items]}),
            encoding="utf-8",
        )
        package_id = normalize_api_order(current[0], "tiktok_api").package_id
        entry = {"status": "attempted", "attempted_at": now(), "package_id": package_id,
                 "eans": list(decision.items), "source": "order_pipeline.py"}
        with self.gate.writes():
            # Write-ahead: if anything dies after this point the order is never resent.
            self.submissions()[decision.order_id] = entry
            self.save_and_persist(self.libri_path, self.libri_state)
            self.report.writes.append("libri_basket")
            try:
                review_url, review_html = self.libri.prepare_checkout(
                    order_dir, eans, f"{decision.order_id}; tiktokshop", decision.customer
                )
            except (Exception, SystemExit):
                # Nothing was ordered yet, so the intent can be withdrawn.
                del self.submissions()[decision.order_id]
                self.save_and_persist(self.libri_path, self.libri_state)
                decision.action = "review"
                decision.reasons.append("libri_checkout_failed")
                return
            self.report.writes.append("libri_order_confirmation")
            try:
                confirmed = self.libri.confirm(review_url, review_html, order_dir)
            except (Exception, SystemExit):
                confirmed = False
            entry["status"] = "submitted" if confirmed else "uncertain"
            if confirmed:
                entry["submitted_at"] = now()
            self.save_and_persist(self.libri_path, self.libri_state)
            if confirmed:
                # Read the order back so the next run can also find it in Libri.
                self.libri.forget_customer_orders()
                entry["reference_verified"] = self.libri.history_lookup(decision.order_id) == "found"
                if not entry["reference_verified"]:
                    self.report.problems.append(f"libri_reference_not_readable {safety.mask_id(decision.order_id)}")
                self.save_and_persist(self.libri_path, self.libri_state)
        decision.result = entry["status"]
        if not confirmed:
            decision.action = "review"
            decision.reasons.append("previous_submission_unconfirmed")

    def sync_tracking(self, decision: Decision, note, order) -> None:
        cipher = self.tiktok.ensure_shop_cipher()
        number = clean(note.tracking_number)

        def reject(reason: str) -> None:
            decision.action = "review"
            decision.reasons.append(reason)

        def package_tracking(package: dict) -> str:
            return clean(package.get("last_mile_tracking_number") or package.get("tracking_number"))

        try:
            self.verify_tracking(number)
        except Exception:
            return reject("tracking_number_not_recognised")
        package = tracking.package_detail(self.tiktok, order.package_id, cipher)
        recipient = clean((package.get("recipient_address") or {}).get("name"))
        if tracking.normalized_text(recipient) != tracking.normalized_text(order.address.name):
            return reject("package_recipient_mismatch")
        documents = self.tracking_state.setdefault("documents", {})
        record = {"status": "already_synced", "order_id": decision.order_id, "package_id": order.package_id,
                  "document": {"document_number": note.document_number, "tracking_number": number},
                  "checked_at": now()}
        with self.gate.writes():
            if package_tracking(package) != number:
                if clean(package.get("package_status")) != "TO_FULFILL" or package_tracking(package):
                    return reject("package_not_open_for_tracking")
                provider = tracking.shipping_provider(self.tiktok, package, cipher, "DHL Paket")
                record["status"] = "attempted"
                documents[note.document_number] = record
                self.save_and_persist(self.tracking_path, self.tracking_state)
                self.report.writes.append("tiktok_ship_package")
                try:
                    self.tiktok.request(
                        "POST", f"/fulfillment/202309/packages/{order.package_id}/ship",
                        params={"shop_cipher": cipher},
                        body={"self_shipment": {"tracking_number": number,
                                                "shipping_provider_id": clean(provider.get("id"))}},
                    )
                    # Read back before calling it done.
                    after = tracking.package_detail(self.tiktok, order.package_id, cipher)
                    confirmed = package_tracking(after) == number
                    if not confirmed:
                        detail = self.tiktok.get_order_details([decision.order_id])
                        confirmed = bool(detail) and number in {
                            clean(detail[0].get("tracking_number")),
                            *[clean(line.get("tracking_number")) for line in detail[0].get("line_items") or []],
                        }
                except Exception:
                    confirmed = False
                record["status"] = "synced" if confirmed else "unconfirmed"
            documents[note.document_number] = record
            self.save_and_persist(self.tracking_path, self.tracking_state)
        decision.result = record["status"]
        if record["status"] == "unconfirmed":
            reject("tracking_write_unconfirmed")

    # ---- run ---------------------------------------------------------------
    def run(self) -> Report:
        report = self.report
        stage = "state_unreadable"
        try:
            self.order_state = load_state(self.order_path, required=self.live)
            self.libri_state = load_state(self.libri_path, required=self.live)
            self.tracking_state = load_state(self.tracking_path, required=self.live)
            stage = "tiktok_read_failed"
            details = self.fetch_orders()
            report.awaiting = len(details)

            targets = [clean(d.get("id")) for d in details if self.suffix and clean(d.get("id")).endswith(self.suffix)]
            if self.live and len(targets) != 1:
                report.errors.append("target_order_not_unique")
                targets = []

            if details or self.check_libri:
                stage = "libri_login_failed"
                try:
                    self.canary()
                except Exception:
                    report.libri_check = "failed"
                    report.errors.append("libri_login_failed")

            stage = "evaluation_failed"
            report.decisions = [self.evaluate(raw, clean(raw.get("id")) in targets) for raw in details]
            eligible = [d for d in report.decisions if not self.live or d.order_id in targets]
            self.apply_limits(eligible)

            stage = "delivery_note_read_failed"
            matched = {}
            if "libri_login_failed" not in report.errors:
                matched = self.match_delivery_notes(details)
            if not self.live:
                # Shadow sends nothing: keep the alarm open until a human has done it.
                for decision in report.decisions:
                    if decision.action == "sync_tracking":
                        decision.reasons.append("tracking_ready_not_sent")

            if self.live and targets:
                stage = "live_write_failed"
                if report.libri_check != "ok":
                    report.errors.append("libri_history_check_failed")
                else:
                    for decision in eligible:
                        if decision.action == "submit":
                            self.submit(decision)
                        elif decision.action == "sync_tracking":
                            self.sync_tracking(decision, *matched[decision.order_id])
        except Exception as exc:
            report.errors.append(stage)
            print(f"::error title=Order automation::{stage}: {type(exc).__name__}: {safety.sanitize(exc) if stage == 'tiktok_read_failed' else ''}")
        report.errors = list(dict.fromkeys(report.errors))
        report.problems = list(dict.fromkeys(
            report.errors + report.problems
            + [f"{reason} {safety.mask_id(d.order_id)}" for d in report.decisions for reason in d.reasons]
        ))
        report.blocked_writes = self.gate.blocked
        return report


def report_dict(report: Report) -> dict:
    return {
        "generated_at": now(),
        "mode": report.mode,
        "stopped": report.stopped,
        "awaiting_orders": report.awaiting,
        "libri_check": report.libri_check,
        "writes_performed": report.writes,
        "blocked_write_attempts": report.blocked_writes,
        "errors": report.errors,
        "problems": report.problems,
        "orders": [
            {"order": safety.mask_id(d.order_id), "action": d.action, "reasons": d.reasons,
             "items": d.items, "value_eur": round(d.value, 2), "sample_order": d.sample, "result": d.result}
            for d in report.decisions
        ],
    }


def render_markdown(report: Report) -> str:
    title = "SHADOW (read only)" if report.mode == "shadow" else "LIVE"
    lines = [f"### Order automation: {title}", ""]
    if report.stopped:
        return "\n".join(lines + [f"Stopped: {report.stopped}. Nothing was read or written.", ""])
    lines += [
        f"* Orders awaiting shipment: {report.awaiting}",
        f"* Mein.Libri check: {report.libri_check}",
        f"* Writes to TikTok/Libri: {', '.join(report.writes) or 'none'}",
        f"* Blocked write attempts: {report.blocked_writes}",
        f"* Errors: {', '.join(report.errors) or 'none'}",
        "",
    ]
    planned = {"submit": "would order at Libri", "await_delivery": "ordered, waiting for delivery note",
               "sync_tracking": "would hand tracking to TikTok", "review": "REVIEW QUEUE (manual)"}
    if report.decisions:
        lines += ["| Order | Planned action | Items (EAN x qty) | Value EUR | Reasons / result |",
                  "| --- | --- | --- | ---: | --- |"]
        for d in report.decisions:
            items = ", ".join(f"{ean} x{qty}" for ean, qty in d.items.items())
            lines.append(f"| {safety.mask_id(d.order_id)} | {planned[d.action]} | {items} | {d.value:.2f} "
                         f"| {', '.join(d.reasons) or d.result} |")
    else:
        lines.append("No orders awaiting shipment.")
    other = [p for p in report.problems if " " not in p and p not in report.errors]
    if other:
        lines += ["", "Other problems: " + ", ".join(other)]
    return "\n".join(lines + [""])


def github_request(url: str, token: str, method: str = "GET", payload: dict | None = None):
    request = urllib.request.Request(
        url,
        data=None if payload is None else json.dumps(payload).encode("utf-8"),
        method=method,
        headers={"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
                 "Content-Type": "application/json", "User-Agent": "tiktok-order-automation",
                 "X-GitHub-Api-Version": "2022-11-28"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8") or "{}")


def raise_alarm(problems: list[str], run_url: str, repo: str, token: str, api=github_request) -> str:
    """Keep exactly one open issue. It only changes when the set of problems does."""
    base = f"https://api.github.com/repos/{repo}/issues"
    existing = None
    for page in range(1, 11):
        issues = api(f"{base}?state=open&per_page=100&page={page}", token)
        existing = next((i for i in issues if ALARM_MARKER in str(i.get("body") or "")), None)
        if existing or len(issues) < 100:
            break
    signature = hashlib.sha256("\n".join(sorted(problems)).encode()).hexdigest()[:12] if problems else "none"
    marker = f"<!-- signature:{signature} -->"
    if existing and marker in existing["body"]:
        return "unchanged"
    if not existing and not problems:
        return "nothing"
    lines = [ALARM_MARKER, marker, f"Letzter Lauf mit geaenderter Lage: {run_url}", ""]
    if not problems:
        lines.append("Aktuell keine offenen Probleme. Issue kann geschlossen werden.")
    for problem in sorted(problems):
        code, _, order = problem.partition(" ")
        lines.append(f"- `{code}` {order} - Naechster Schritt: {NEXT_STEPS.get(code, DEFAULT_NEXT_STEP)}")
    lines += ["", "Keine Kundendaten in diesem Issue."]
    body = "\n".join(lines)
    if not existing:
        owner = repo.split("/", 1)[0]
        api(base, token, "POST", {"title": ALARM_TITLE, "body": f"{body}\n\n@{owner}"})
        return "created"
    api(f"{base}/{existing['number']}", token, "PATCH", {"body": body})
    if problems:
        api(f"{base}/{existing['number']}/comments", token, "POST", {"body": f"Die Problemlage hat sich geaendert: {run_url}"})
    return "updated"


def limit_from_env(name: str, default: float, ceiling: float) -> float:
    try:
        value = float(os.environ.get(name, "").strip() or default)
    except ValueError:
        value = default
    return min(max(value, 0), ceiling)


def emit(report: Report, output_dir: Path, alarm: bool) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    markdown = render_markdown(report)
    (output_dir / "report.md").write_text(markdown, encoding="utf-8")
    (output_dir / "report.json").write_text(json.dumps(report_dict(report), indent=2), encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(markdown + "\n")
    print(markdown.replace("…", "..."))
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if alarm and token and repo and not report.stopped:
        url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
        try:
            print(f"Alarm issue: {raise_alarm(report.problems, url, repo, token)}")
        except Exception as exc:
            report.errors.append("alarm_failed")
            print(f"::error title=Order automation::alarm issue failed: {type(exc).__name__}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["shadow", "live"], default="shadow")
    parser.add_argument("--order-suffix", default="", help="Live only: last 6+ digits of the one order to process.")
    parser.add_argument("--env", default=".env")
    parser.add_argument("--state-dir", default=".automation")
    parser.add_argument("--output-dir", default="outputs/order_report")
    parser.add_argument("--check-libri", action="store_true", help="Log in and self-test even without open orders.")
    parser.add_argument("--alarm", action="store_true", help="Maintain the single deduplicated GitHub alarm issue.")
    args = parser.parse_args(argv)
    output_dir = Path(args.output_dir)
    live = args.mode == "live"

    if safety.kill_switch_engaged():
        emit(Report(mode=args.mode, stopped=f"kill switch {safety.KILL_SWITCH_VAR} is engaged"), output_dir, False)
        return 0
    if live:
        refusal = safety.live_refusal_reason()
        if not refusal and not re.fullmatch(r"\d{6,}", args.order_suffix):
            refusal = "live mode needs --order-suffix with at least 6 digits"
        if refusal:
            print(f"::error title=Live mode refused::{refusal}")
            emit(Report(mode=args.mode, stopped=f"live mode refused: {refusal}"), output_dir, False)
            return 2

    env_path = Path(args.env)
    try:
        refresh_tiktok_access_token.main(["--env", str(env_path)])
        env = load_env_file(env_path)
        gate = safety.Gate(live)
        tiktok = safety.guard_tiktok(TikTokShopClient(env, env_path), gate)
    except (Exception, SystemExit) as exc:
        print(f"::error title=Order automation::TikTok setup failed: {type(exc).__name__}")
        report = Report(mode=args.mode, errors=["tiktok_read_failed"], problems=["tiktok_read_failed"])
        emit(report, output_dir, args.alarm)
        return 1

    with tempfile.TemporaryDirectory() as temp:
        work_dir = Path(temp)
        report = Pipeline(
            tiktok=tiktok, libri=LibriAdapter(env_path, gate, work_dir), gate=gate,
            state_dir=Path(args.state_dir), work_dir=work_dir, order_suffix=args.order_suffix,
            max_orders=int(limit_from_env("ORDER_AUTOMATION_MAX_ORDERS", DEFAULT_MAX_ORDERS, HARD_MAX_ORDERS)),
            max_value=limit_from_env("ORDER_AUTOMATION_MAX_VALUE_EUR", DEFAULT_MAX_VALUE_EUR, HARD_MAX_VALUE_EUR),
            check_libri=args.check_libri,
        ).run()
    emit(report, output_dir, args.alarm)
    if report.errors:
        return 1
    if live and any(d.order_id.endswith(args.order_suffix) and d.action == "review" for d in report.decisions):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
