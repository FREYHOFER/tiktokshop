import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import libri_customer_submit  # noqa: E402
import libri_lieferschein_sync  # noqa: E402
import order_pipeline as pipeline  # noqa: E402
import order_safety as safety  # noqa: E402
import sync_libri_tracking_to_tiktok as tracking  # noqa: E402
from tiktok_order_automation import TikTokShopClient  # noqa: E402

EAN = "9783423221696"
NEW_ID, OLD_ID = "580000000000111111", "580000000000222222"
NAME, STREET, ZIP = "Erika Beispiel", "Musterweg 7", "22457"
LIVE_ENV = {safety.LIVE_VAR: "true", safety.CONFIRM_VAR: "LIVE"}


def raw_order(order_id, name=NAME, **extra):
    order = {
        "id": order_id,
        "status": "AWAITING_SHIPMENT",
        "packages": [{"id": "P" + order_id}],
        "recipient_address": {
            "name": name, "address_line1": STREET, "postal_code": ZIP, "region_code": "DE",
            "district_info": [{"address_level": "L3", "address_name": "Hamburg"}],
        },
        "line_items": [{"seller_sku": f"LIBRI-{EAN}", "product_name": "Testbuch", "product_id": "PR1",
                        "original_price": "12.00", "currency": "EUR", "package_id": "P" + order_id,
                        "display_status": "AWAITING_SHIPMENT"}],
    }
    order.update(extra)
    return order


class FakeTikTok(TikTokShopClient):
    """Real client logic, fake transport."""

    def __init__(self, orders, read_back=True):
        self.shop_cipher, self.version = "cipher", "202309"
        self.orders = {o["id"]: o for o in orders}
        self.read_back = read_back
        self.calls, self.shipped = [], {}

    def request(self, method, path, params=None, body=None, retry_alt_signature=True):
        self.calls.append((method, path, retry_alt_signature))
        if path == "/order/202309/orders/search":
            return {"data": {"orders": [{"id": i} for i in self.orders]}}
        if path == "/order/202309/orders":
            return {"data": {"orders": [self.orders[i] for i in params["ids"].split(",")]}}
        if path.startswith("/product/"):
            return {"data": {"status": "ACTIVATE"}}
        if path.endswith("/ship"):
            if self.read_back:
                self.shipped[path.split("/")[-2]] = body["self_shipment"]["tracking_number"]
            return {}
        if path.endswith("/shipping_providers"):
            return {"data": {"shipping_providers": [{"id": "DHL1", "name": "DHL Paket"}]}}
        package_id = path.split("/")[-1]
        order = self.orders[package_id[1:]]
        return {"data": {"package_status": "PROCESSING" if package_id in self.shipped else "TO_FULFILL",
                         "tracking_number": self.shipped.get(package_id, ""),
                         "delivery_option_id": "D", "recipient_address": order["recipient_address"]}}

    def writes(self):
        return [c for c in self.calls if c[0] != "GET" and c[1] != "/order/202309/orders/search"]


class Response(io.BytesIO):
    def __init__(self, url, body):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url


class FakeLibri:
    """Raw Libri session below the guard."""

    def __init__(self, references=("Anna Alt",), notes=(), stock=5, listed=True, detail_name=""):
        self.references = list(references) if listed else []
        self.notes, self.stock, self.detail_name = list(notes), stock, detail_name
        self.requests = []

    def open(self, request, timeout=60):
        url = request.full_url
        self.requests.append((request.get_method(), url))
        query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        today = pipeline.dt.date.today().strftime("%d.%m.%Y")
        if "Bestellungen.html" in url:
            body = '<div id="snippetModuleOrderListOverview"><table>' + "".join(
                f'<tr class="item"><td class="column-date">{today}</td><td class="column-action">'
                f'<a href="&#x2F;Auftrag&#x2F;auftraege&#x2F;{i}&#x2F;?ps=200">x</a></td></tr>'
                for i, _ in enumerate(self.references)) + "</table></div>"
        elif "/auftraege/" in url:
            reference = self.references[int(url.rstrip("/").split("/")[-1])]
            body = (f'<p>{self.detail_name}</p><table><tr><td class="column-article_number">{EAN}</td>'
                    f'<td class="column-custom_order_position_code">{reference}</td></tr></table>')
        elif "/produkt/" in url:
            body = (f"<h1>Testbuch</h1><p>Ladenpreis 12,00 EUR</p><p>Verlag</p><p>X</p>"
                    f"<p>Bestand</p><p>{self.stock}</p><p>Artikel-Nr./EAN</p><p>{EAN}</p>")
        elif "lieferscheine" in url:
            body = "" if query.get("p") else "<table>" + "".join(
                f'<tr><td class="column-date">{date}</td><td class="column-number">{doc}</td>'
                f'<td class="column-identcode">{number}</td><td class="column-description">Direktversand</td>'
                f'<td class="column-avis_pdf"><a href="/pdf/{doc}">pdf</a></td></tr>'
                for doc, date, number in self.notes) + "</table>"
        else:
            return Response(url, b"%PDF-fake")
        return Response(url, body.encode("utf-8"))


class PipelineCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        today = pipeline.dt.date.today().strftime("%d.%m.%Y")
        self.note = ("DOC1", today, "00340000000000000001")
        self.persisted = []
        self.write_state()
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        for key in (safety.KILL_SWITCH_VAR, safety.LIVE_VAR, safety.CONFIRM_VAR, "GITHUB_STEP_SUMMARY"):
            os.environ.pop(key, None)
        self.pdf_text = f"{NAME} {STREET} {ZIP} Hamburg {EAN}"
        text = mock.patch.object(tracking, "extract_pdf_text", lambda data: self.pdf_text)
        text.start()
        self.addCleanup(text.stop)

    def write_state(self, submissions=None, prepared=None, documents=None):
        if submissions is None:
            submissions = {OLD_ID: {"status": "submitted", "submitted_at": pipeline.now(), "eans": [EAN]}}
        for name, data in [("order_state", {"prepared_orders": prepared or {}}),
                           ("libri_order_state", {"libri_submissions": submissions}),
                           ("libri_tracking_sync_state", {"documents": documents or {}})]:
            (self.dir / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    def states(self):
        return {p.name: p.read_text(encoding="utf-8") for p in self.dir.glob("*.json")}

    def submissions(self):
        return json.loads(self.states()["libri_order_state.json"])["libri_submissions"]

    def run_pipeline(self, orders, libri=None, live=False, suffix="", tiktok=None,
                     confirm=True, checkout_error=None, persist=None, **options):
        gate = safety.Gate(live)
        tiktok = safety.guard_tiktok(tiktok or FakeTikTok(orders), gate)
        libri = libri or FakeLibri()
        adapter = pipeline.LibriAdapter(self.dir / ".env", gate, self.dir)
        self.checkouts, self.confirms = [], []

        def prepare(order_dir, eans, reference, customer):
            gate.check("test checkout")  # raises unless the write window is open
            self.checkouts.append(reference)
            if checkout_error:
                raise checkout_error
            return "url", "html"

        adapter.prepare_checkout = prepare
        adapter.confirm = lambda *a: self.confirms.append(1) or confirm
        with mock.patch.object(pipeline, "login", lambda path: libri):
            report = pipeline.Pipeline(
                tiktok=tiktok, libri=adapter, gate=gate, state_dir=self.dir, work_dir=self.dir,
                order_suffix=suffix, persist=persist or (lambda paths: self.persisted.append(self.states())),
                verify_tracking=lambda number: {}, **options,
            ).run()
        return report, tiktok, libri


class ShadowNeverWrites(PipelineCase):
    def test_full_shadow_run_only_reads(self):
        before = self.states()
        libri = FakeLibri(notes=[self.note])
        report, tiktok, libri = self.run_pipeline(
            [raw_order(NEW_ID, name="Max Muster"), raw_order(OLD_ID)], libri=libri)
        self.assertEqual(report.errors, [])
        self.assertEqual(report.libri_check, "ok")
        self.assertEqual({d.order_id: d.action for d in report.decisions},
                         {NEW_ID: "submit", OLD_ID: "sync_tracking"})
        self.assertEqual(tiktok.writes(), [])
        self.assertEqual({method for method, _ in libri.requests}, {"GET"})
        self.assertEqual((report.writes, report.blocked_writes, self.persisted), ([], 0, []))
        self.assertEqual(self.states(), before)

    def test_transport_rejects_writes_even_with_live_variables_set(self):
        os.environ.update(LIVE_ENV)
        gate = safety.Gate(False)
        tiktok = safety.guard_tiktok(FakeTikTok([]), gate)
        libri = FakeLibri()
        with self.assertRaises(safety.WriteBlocked):
            tiktok.request("POST", "/fulfillment/202309/packages/1/ship", body={})
        with self.assertRaises(safety.WriteBlocked):
            safety.GuardedOpener(libri, gate).open("https://www.mein.libri.de/x", data=b"a=1")
        with self.assertRaises(safety.WriteBlocked), gate.writes():
            pass
        self.assertEqual((tiktok.calls, libri.requests), ([], []))

    def test_bare_libri_host_is_rewritten_to_www(self):
        libri = FakeLibri()
        safety.GuardedOpener(libri, safety.Gate(False)).open("https://mein.libri.de/produkt/1/")
        self.assertEqual(libri.requests[0][1], "https://www.mein.libri.de/produkt/1/")

    def test_report_holds_no_customer_data_or_full_ids(self):
        report, _, _ = self.run_pipeline([raw_order(NEW_ID)])
        text = pipeline.render_markdown(report) + json.dumps(pipeline.report_dict(report))
        for secret in (NAME, STREET, ZIP, "Hamburg", NEW_ID):
            self.assertNotIn(secret, text)


class LiveNeedsEverything(PipelineCase):
    def run_main(self, argv):
        with mock.patch.object(pipeline, "TikTokShopClient") as client, \
                mock.patch.object(pipeline, "login") as login, contextlib.redirect_stdout(io.StringIO()):
            code = pipeline.main(argv + ["--output-dir", str(self.dir / "out"), "--state-dir", str(self.dir)])
        client.assert_not_called()
        login.assert_not_called()
        return code

    def test_live_without_flag_confirmation_or_target_is_refused(self):
        argv = ["--mode", "live", "--order-suffix", "111111"]
        for env in ({}, {safety.LIVE_VAR: "true"}, {safety.CONFIRM_VAR: "LIVE"}):
            with mock.patch.dict(os.environ, env):
                self.assertEqual(self.run_main(argv), 2, env)
        with mock.patch.dict(os.environ, LIVE_ENV):
            self.assertEqual(self.run_main(["--mode", "live"]), 2)

    def test_kill_switch_stops_shadow_and_live(self):
        for value in ("on", "1", "STOP"):
            with mock.patch.dict(os.environ, {**LIVE_ENV, safety.KILL_SWITCH_VAR: value}):
                self.assertEqual(self.run_main(["--mode", "shadow"]), 0)
                self.assertEqual(self.run_main(["--mode", "live", "--order-suffix", "111111"]), 0)
                report = (self.dir / "out" / "report.md").read_text(encoding="utf-8")
                self.assertIn("kill switch", report)
                with self.assertRaises(safety.WriteBlocked):
                    safety.require_live_writes("test")
        self.assertFalse(safety.kill_switch_engaged({safety.KILL_SWITCH_VAR: "off"}))

    def test_old_scripts_cannot_write_without_the_flag(self):
        with self.assertRaises(safety.WriteBlocked):
            libri_customer_submit.main(["--order-dir", str(self.dir / "x")])
        with self.assertRaises(safety.WriteBlocked):
            libri_customer_submit.main(["--order-dir", str(self.dir / "x"), "--review-only"])
        with self.assertRaises(safety.WriteBlocked):
            tracking.main(["--live", "--env", str(self.dir / ".env")])
        self.assertFalse(hasattr(libri_lieferschein_sync, "send_tracking_to_tiktok"))


class Orders(PipelineCase):
    def live(self, orders, **kwargs):
        os.environ.update(LIVE_ENV)
        return self.run_pipeline(orders, live=True, suffix=orders[0]["id"][-6:], **kwargs)

    def test_live_orders_only_the_named_order_once(self):
        orders = [raw_order(NEW_ID), raw_order("580000000000333333", name="Max Muster")]
        report, tiktok, _ = self.live(orders)
        self.assertEqual(report.errors, [])
        self.assertEqual(self.checkouts, [f"{NEW_ID}; tiktokshop"])
        self.assertEqual(len(self.confirms), 1)
        # write-ahead: the intent was persisted before anything was sent
        self.assertIn('"attempted"', self.persisted[0]["libri_order_state.json"])
        self.assertEqual(self.submissions()[NEW_ID]["status"], "submitted")
        self.assertEqual(tiktok.writes(), [])
        self.live(orders)
        self.assertEqual((self.checkouts, self.confirms), ([], []))

    def test_reference_already_in_libri_is_not_ordered_again(self):
        for reference in (f"{NEW_ID}; tiktokshop", NEW_ID[:15]):  # also when Libri cuts it short
            report, _, _ = self.live([raw_order(NEW_ID)], libri=FakeLibri(references=("Anna Alt", reference)))
            self.assertIn("already_in_libri_history", report.decisions[0].reasons)
            self.assertEqual(self.confirms, [])

    def test_manual_libri_order_without_order_id_is_noticed(self):
        report, _, _ = self.live([raw_order(NEW_ID)], libri=FakeLibri(detail_name="Beispiel, Erika"))
        self.assertIn("possible_duplicate_in_libri", report.decisions[0].reasons)
        self.assertEqual(self.confirms, [])

    def test_failed_history_self_test_blocks_all_writes(self):
        report, _, _ = self.live([raw_order(NEW_ID)], libri=FakeLibri(listed=False))
        self.assertIn("libri_history_check_failed", report.errors)
        self.assertEqual((self.checkouts, self.persisted), ([], []))

    def test_unconfirmed_order_is_never_retried(self):
        self.live([raw_order(NEW_ID)], confirm=False)
        self.assertEqual(self.submissions()[NEW_ID]["status"], "uncertain")
        report, _, _ = self.live([raw_order(NEW_ID)])
        self.assertIn("previous_submission_unconfirmed", report.decisions[0].reasons)
        self.assertEqual(self.confirms, [])

    def test_checkout_failure_before_confirmation_withdraws_the_intent(self):
        self.live([raw_order(NEW_ID)], checkout_error=SystemExit("basket"))
        self.assertNotIn(NEW_ID, self.submissions())
        self.assertEqual(self.confirms, [])

    def test_nothing_is_sent_if_state_cannot_be_saved(self):
        def broken(paths):
            raise RuntimeError("push failed")

        report, _, _ = self.live([raw_order(NEW_ID)], persist=broken)
        self.assertIn("live_write_failed", report.errors)
        self.assertEqual((self.checkouts, self.confirms), ([], []))

    def test_earlier_prepared_order_goes_to_review(self):
        self.write_state(prepared={NEW_ID: {"status": "prepared"}},
                         submissions={OLD_ID: {"status": "submitted", "submitted_at": pipeline.now(), "eans": [EAN]}})
        report, _, _ = self.live([raw_order(NEW_ID)])
        self.assertIn("prepared_earlier_never_confirmed", report.decisions[0].reasons)
        self.assertEqual(self.confirms, [])

    def test_damaged_state_stops_the_run(self):
        (self.dir / "libri_order_state.json").write_text("{", encoding="utf-8")
        report, tiktok, _ = self.run_pipeline([raw_order(NEW_ID)])
        self.assertEqual((report.errors, tiktok.calls), (["state_unreadable"], []))

    def test_limits_stop_the_whole_batch(self):
        orders = [raw_order(f"58000000000044444{i}") for i in range(4)]
        for options in ({}, {"max_orders": 10, "max_value": 40}):
            report, _, _ = self.run_pipeline(orders, **options)
            self.assertEqual({d.action for d in report.decisions}, {"review"})
            self.assertTrue(all("run_limit_exceeded" in d.reasons for d in report.decisions))
        report, _, _ = self.live([raw_order(NEW_ID)], max_value=5)
        self.assertIn("run_limit_exceeded", report.decisions[0].reasons)
        self.assertEqual(self.confirms, [])

    def test_unclear_orders_go_to_the_review_queue(self):
        def change(path, value):
            order = raw_order(NEW_ID)
            target = order
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = value
            return order

        cases = {
            "address_masked": change(["recipient_address", "name"], "E*** B***"),
            "address_missing_house_number": change(["recipient_address", "address_line1"], "Musterweg"),
            "address_additional_line": change(["recipient_address", "address_line2"], "bei Familie X"),
            "cancellation_requested": change(["is_buyer_request_cancel"], True),
            "sku_without_valid_isbn": change(["line_items", 0, "seller_sku"], "ABC"),
            "price_below_libri_list_price": change(["line_items", 0, "original_price"], "9.00"),
            "sample_order_needs_confirmation": change(["is_sample_order"], True),
            "status_not_awaiting_shipment": change(["status"], "CANCELLED"),
        }
        for reason, order in cases.items():
            report, _, _ = self.run_pipeline([order])
            self.assertEqual(report.decisions[0].action, "review", reason)
            self.assertIn(reason, report.decisions[0].reasons)
        report, _, _ = self.run_pipeline([raw_order(NEW_ID)], libri=FakeLibri(stock=0))
        self.assertIn("libri_out_of_stock", report.decisions[0].reasons)


class Tracking(PipelineCase):
    def test_unique_note_is_sent_once_and_read_back(self):
        os.environ.update(LIVE_ENV)
        kwargs = dict(live=True, suffix=OLD_ID[-6:])
        report, tiktok, _ = self.run_pipeline([raw_order(OLD_ID)], libri=FakeLibri(notes=[self.note]), **kwargs)
        self.assertEqual(report.errors, [])
        self.assertEqual([c[1] for c in tiktok.writes()], [f"/fulfillment/202309/packages/P{OLD_ID}/ship"])
        self.assertFalse(tiktok.writes()[0][2], "writes must not be retried")
        self.assertEqual(report.decisions[0].result, "synced")

    def test_shadow_keeps_the_alarm_open_until_tracking_is_sent(self):
        report, tiktok, _ = self.run_pipeline([raw_order(OLD_ID)], libri=FakeLibri(notes=[self.note]))
        self.assertIn(f"tracking_ready_not_sent {safety.mask_id(OLD_ID)}", report.problems)
        self.assertEqual((report.errors, tiktok.writes()), ([], []))
        os.environ.update(LIVE_ENV)
        report, _, _ = self.run_pipeline([raw_order(OLD_ID)], libri=FakeLibri(notes=[self.note]),
                                         live=True, suffix=OLD_ID[-6:])
        self.assertEqual(report.problems, [])

    def test_missing_read_back_is_recorded_and_not_resent(self):
        os.environ.update(LIVE_ENV)
        kwargs = dict(live=True, suffix=OLD_ID[-6:])
        order = raw_order(OLD_ID)
        report, _, _ = self.run_pipeline([order], libri=FakeLibri(notes=[self.note]),
                                         tiktok=FakeTikTok([order], read_back=False), **kwargs)
        self.assertIn("tracking_write_unconfirmed", report.decisions[0].reasons)
        report, tiktok, _ = self.run_pipeline([order], libri=FakeLibri(notes=[self.note]), **kwargs)
        self.assertEqual(tiktok.writes(), [])
        self.assertIn("tracking_write_unconfirmed", report.decisions[0].reasons)

    def assert_no_tracking(self, orders, notes, reason=None):
        os.environ.update(LIVE_ENV)
        report, tiktok, _ = self.run_pipeline(orders, libri=FakeLibri(notes=notes), live=True, suffix=OLD_ID[-6:])
        self.assertEqual(tiktok.writes(), [])
        if reason:
            self.assertIn(reason, report.problems[0] + " ".join(report.problems))

    def test_ambiguous_assignments_are_never_sent(self):
        second = ("DOC2", self.note[1], "00340000000000000002")
        self.assert_no_tracking([raw_order(OLD_ID)], [self.note, second], "multiple_delivery_notes")
        self.assert_no_tracking([raw_order(OLD_ID), raw_order(NEW_ID)], [self.note], "delivery_note_ambiguous")
        self.assert_no_tracking([raw_order(OLD_ID)], [("DOC1", "01.01.2020", "1")])
        self.pdf_text = f"{NAME} 99999 {EAN}"
        self.assert_no_tracking([raw_order(OLD_ID)], [self.note], "delivery_note_zip_mismatch")

    def test_order_not_submitted_by_us_gets_no_tracking(self):
        self.write_state(submissions={})
        self.assert_no_tracking([raw_order(OLD_ID)], [self.note])


class Alarm(unittest.TestCase):
    def test_one_issue_that_only_changes_with_the_problems(self):
        issues, calls = [], []

        def api(url, token, method="GET", payload=None):
            if method == "GET":
                return list(issues)
            calls.append(method)
            if method == "POST" and url.endswith("/issues"):
                issues.append({"number": 1, "body": payload["body"]})
            if method == "PATCH":
                issues[0]["body"] = payload["body"]
            return {}

        def alarm(problems):
            return pipeline.raise_alarm(problems, "url", "owner/repo", "t", api=api)

        self.assertEqual(alarm([]), "nothing")
        self.assertEqual(alarm(["libri_login_failed"]), "created")
        for _ in range(5):
            self.assertEqual(alarm(["libri_login_failed"]), "unchanged")
        self.assertEqual(calls, ["POST"])
        self.assertEqual(alarm(["libri_login_failed", "on_hold …111111"]), "updated")
        self.assertEqual(alarm([]), "updated")
        self.assertEqual(alarm([]), "unchanged")
        self.assertEqual(len(issues), 1)


class OrderWorkflow(unittest.TestCase):
    text = (ROOT / ".github" / "workflows" / "tiktok-order-automation.yml").read_text(encoding="utf-8")

    def test_no_push_trigger_and_only_the_report_is_uploaded(self):
        self.assertIsNone(re.search(r"(?m)^  push:", self.text))
        self.assertEqual(set(re.findall(r"(?m)^          path: (.+)$", self.text)), {"outputs/order_report/"})

    def test_schedule_reaches_the_shadow_job_only(self):
        self.assertIn('- cron: "23 */2 * * *"', self.text)
        self.assertIn("if: github.event_name != 'workflow_dispatch' || inputs.mode != 'live'", self.text)

    def test_only_a_confirmed_dispatch_can_reach_the_live_job(self):
        shadow, live = self.text.split("\n  live:\n")
        self.assertIn("contents: read", shadow.split("\n  shadow:\n")[1])
        self.assertNotIn("ORDER_AUTOMATION_LIVE:", shadow)
        self.assertNotIn("--mode live", shadow)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.mode == 'live'", live)


if __name__ == "__main__":
    unittest.main()
