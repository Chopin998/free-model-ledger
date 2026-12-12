"""Behavior and contract tests for the offline comparator."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ledger import InputError, compare, confirmed_regressions, evidence_review, main, parse_snapshot, render


def route(model, **updates):
    defaults = dict(provider="Example Labs", model_id=model, status="free", access="anonymous",
                    quota={"amount": 40, "unit": "requests", "per": "day"},
                    regions=["Japan", "Singapore"], evidence="https://catalog.example/models")
    defaults.update(updates)
    return defaults


def snapshot(*routes, observed="2026-01-01"):
    return parse_snapshot({"schema_version": 1, "observed_on": observed, "routes": list(routes)}, "test")


class LedgerTests(unittest.TestCase):
    def test_cli_accepts_a_utf8_bom_in_either_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            raw = json.dumps({"schema_version": 1, "observed_on": "2026-01-01",
                              "routes": [route("fixture", provider="演示渠道")]},
                             ensure_ascii=False)
            clean, bom = root / "plain.json", root / "bom.json"
            clean.write_text(raw, encoding="utf-8")
            bom.write_text(raw, encoding="utf-8-sig")
            for baseline, current in ((clean, bom), (bom, clean), (bom, bom)):
                with self.subTest(baseline=baseline.name, current=current.name):
                    out, err = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = main([str(baseline), str(current), "--json", "--fail-on-change"])
                    self.assertEqual(code, 0, err.getvalue())
                    self.assertEqual(json.loads(out.getvalue())["changes"], [])

    def test_unknown_is_not_retired_and_new_unverified_is_not_free(self):
        r = compare(snapshot(route("gone"), route("lost")),
                    snapshot(route("new", status="unverified"), route("lost", status="unverified")))
        self.assertEqual([c["kind"] for c in r["changes"]],
                         ["not_observed", "verification_lost", "new_nonfree"])

    def test_status_transitions(self):
        r = compare(snapshot(route("confirmed", status="unverified"), route("paid"),
                             route("restored", status="retired")),
                    snapshot(route("confirmed"), route("paid", status="paid"), route("restored"),
                             route("welcome")))
        self.assertEqual([c["kind"] for c in r["changes"]],
                         ["confirmed_free", "no_longer_free", "restored_free", "new_free"])

    def test_quota_and_access_change_preserving_unknown(self):
        r = compare(snapshot(route("v1")), snapshot(route("v1", quota=None, access="key")))
        self.assertEqual(list(r["changes"][0]["fields"]), ["quota", "access"])
        self.assertIn("40 requests/day -> unknown", render(r))
        self.assertIn("anonymous -> key", render(r))

    def test_region_reordering_is_not_a_change(self):
        self.assertFalse(compare(snapshot(route("v1")), snapshot(
            route("v1", regions=["Singapore", "Japan", "Japan"])))["changes"])

    def test_model_slug_is_exact_and_case_sensitive(self):
        self.assertEqual(len(compare(snapshot(route("V1")), snapshot(route("v1")))["changes"]), 2)

    def test_duplicate_route_is_rejected(self):
        with self.assertRaisesRegex(InputError, "duplicate route"):
            snapshot(route("v1"), route("v1"))

    def test_free_needs_a_source_and_access_type(self):
        for kwargs in (dict(evidence=None), dict(access=None)):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(InputError, "require a source URL"):
                snapshot(route("v1", **kwargs))

    def test_disallow_credentials_in_evidence(self):
        with self.assertRaisesRegex(InputError, "embedded credentials"):
            snapshot(route("v1", evidence="https://u:p@catalog.example"))

    def test_reject_invalid_quotas(self):
        for amount in (True, -1, 2.5, "10"):
            with self.subTest(amount=amount), self.assertRaisesRegex(InputError, "positive amount"):
                snapshot(route("v1", quota={"amount": amount, "unit": "requests", "per": "day"}))

    def test_reject_reverse_chronology_and_bad_dates(self):
        with self.assertRaisesRegex(InputError, "predates"):
            compare(snapshot(observed="2026-04-01"), snapshot())
        for date_ in ("20260101", "2026-02-30", "yesterday"):
            with self.subTest(date_=date_), self.assertRaisesRegex(InputError, "YYYY-MM-DD"):
                snapshot(observed=date_)

    def test_fail_on_change_and_json(self):
        with patch("ledger.load", side_effect=(snapshot(), snapshot(route("v1")))),                 contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["old", "new", "--json", "--fail-on-change"]), 1)
        self.assertIn('"kind": "new_free"', out.getvalue())

    def test_bad_input_has_diagnostic_not_traceback(self):
        with patch("ledger.load", side_effect=InputError("broken fixture")),                 contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(["old", "new"]), 2)
        self.assertIn("broken fixture", err.getvalue())

    def test_flags_only_old_or_undated_free_routes(self):
        result = evidence_review(snapshot(
            route("stale", verified_on="2025-12-20"),
            route("boundary", verified_on="2025-12-25"),
            route("missing"),
            route("paid", status="paid"),
        ), 7)
        self.assertEqual([(w["model_id"], w["reason"], w["age_days"])
                          for w in result["warnings"]],
                         [("missing", "missing_date", None), ("stale", "stale", 12)])

    def test_rejects_invalid_or_unsupported_evidence_dates(self):
        for kwargs in (dict(verified_on="2026-01-02"), dict(verified_on="20251231"),
                       dict(verified_on="2025-12-31", status="paid", evidence=None)):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(InputError, "verified_on"):
                snapshot(route("model", **kwargs))

    def test_cli_review_does_not_reclassify_old_routes(self):
        current = snapshot(route("model"))
        with patch("ledger.load", side_effect=(current, current)), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["old", "new", "--max-evidence-age", "7", "--fail-on-change"]), 0)
        self.assertIn("No changes observed.", out.getvalue())
        self.assertIn("verification date missing", out.getvalue())

    def test_gate_reports_only_definite_regressions(self):
        old = snapshot(*(route(m) for m in ("key", "gone", "uncertain", "client", "paid", "units")))
        new = snapshot(route("key", access="key", quota={"amount": 20, "unit": "requests", "per": "day"}),
                       route("client", access="client-only", quota=None), route("uncertain", status="unverified"),
                       route("paid", status="paid"), route("units", quota={"amount": 1, "unit": "tokens", "per": "day"}))
        result = confirmed_regressions(compare(old, new)["changes"])
        self.assertEqual({r["model_id"]: r["reasons"] for r in result}, {
            "key": ["api_key_now_required", "comparable_quota_reduced"],
            "client": ["api_access_lost"], "paid": ["no_longer_free"]})

    def test_regression_flag_exits_one_and_writes_machine_readable_reasons(self):
        args = ["old", "new", "--fail-on-regression", "--json"]
        with patch("ledger.load", side_effect=(snapshot(route("model")), snapshot(route("model", status="retired")))), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 1)
        self.assertIn('"no_longer_free"', out.getvalue())

    def test_missing_route_does_not_trip_regression_gate(self):
        args = ["old", "new", "--fail-on-regression"]
        with patch("ledger.load", side_effect=(snapshot(route("model")), snapshot())), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 0)
        self.assertIn("not observed", out.getvalue())
