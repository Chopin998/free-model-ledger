"""Compare two locally supplied snapshots of documented no-cost model routes."""
import argparse
from datetime import date
import json
from pathlib import Path
import sys

VERSION = 1
STATES = ("free", "paid", "retired", "unverified")
FIELDS = ("status", "quota", "access", "regions", "evidence")
ACCESS = ("anonymous", "key", "client-only")
UNITS = ("requests", "tokens")
PERIODS = ("minute", "hour", "day", "month")
LABELS = {"status": "status", "quota": "quota", "access": "access",
          "regions": "documented regions", "evidence": "source URL"}


class InputError(ValueError):
    """Invalid snapshot data."""


def require(condition, where, message):
    if not condition:
        raise InputError(f"{where}: {message}")


def text_field(value):
    return isinstance(value, str) and bool(value) and value == value.strip() and value.isprintable()


def iso_day(value):
    if not isinstance(value, str):
        return None
    try:
        result = date.fromisoformat(value)
    except ValueError:
        return None
    return result if result.isoformat() == value else None


def parse_snapshot(data, source):
    require(isinstance(data, dict), source, "expected an object")
    require(type(data.get("schema_version")) is int and data["schema_version"] == VERSION,
            source, "schema_version must be 1")
    stamp = data.get("observed_on")
    snapshot_day = iso_day(stamp)
    require(snapshot_day is not None, source, "observed_on must be YYYY-MM-DD")
    require(isinstance(data.get("routes"), list), source, "routes must be an array")
    routes = {}
    for idx, raw in enumerate(data["routes"], 1):
        where = f"{source}, route #{idx}"
        require(isinstance(raw, dict), where, "expected an object")
        provider, model = raw.get("provider"), raw.get("model_id")
        require(text_field(provider) and text_field(model), where, "provider and model_id are required")
        key = (provider, model)
        require(key not in routes, where, f"duplicate route {key!r}")
        state, access = raw.get("status"), raw.get("access")
        require(state in STATES, where, f"status must be one of {', '.join(STATES)}")
        require(access is None or access in ACCESS, where, f"access must be null or one of {', '.join(ACCESS)}")
        regions = raw.get("regions")
        require(regions is None or
                (isinstance(regions, list) and bool(regions) and all(text_field(r) for r in regions)),
                where, "regions must be null or a nonempty array of documented labels")
        quota = raw.get("quota")
        if quota is not None:
            require(isinstance(quota, dict) and type(quota.get("amount")) is int and quota["amount"] > 0
                    and quota.get("unit") in UNITS and quota.get("per") in PERIODS,
                    where, "quota must be null or a positive amount with valid unit and period")
            quota = {k: quota[k] for k in ("amount", "unit", "per")}
        evidence = raw.get("evidence")
        if evidence is not None:
            from urllib.parse import urlsplit
            try:
                parsed = urlsplit(evidence) if text_field(evidence) else None
                valid_url = (parsed is not None and parsed.scheme == "https" and parsed.hostname
                             and parsed.username is None and parsed.password is None
                             and not any(c.isspace() for c in evidence))
            except ValueError:
                valid_url = False
            require(valid_url, where, "evidence must be an HTTPS URL without embedded credentials")
        require(state != "free" or (evidence is not None and access is not None),
                where, "free routes require a source URL and an access type")
        verified_on = raw.get("verified_on")
        if verified_on is not None:
            verified_day = iso_day(verified_on)
            require(verified_day is not None, where, "verified_on must be YYYY-MM-DD or null")
            require(verified_day <= snapshot_day, where, "verified_on cannot follow observed_on")
            require(evidence is not None, where, "verified_on requires a source URL")
        routes[key] = dict(status=state, access=access, verified_on=verified_on,
                           regions=sorted(set(regions)) if regions is not None else None,
                           quota=quota, evidence=evidence)
    return stamp, routes


def compare(baseline, current):
    old_date, old = baseline
    new_date, new = current
    require(new_date >= old_date, "comparison", "current snapshot predates baseline")
    result = []
    for provider, model in sorted(old.keys() | new.keys()):
        key = (provider, model)
        before, after = old.get(key), new.get(key)
        identity = {"provider": provider, "model_id": model}
        if before is None:
            kind = "new_free" if after["status"] == "free" else "new_nonfree"
            result.append(dict(identity, kind=kind, before=None, after=after, fields={}))
        elif after is None:
            result.append(dict(identity, kind="not_observed", before=before, after=None, fields={}))
        else:
            fields = {field: {"before": before[field], "after": after[field]}
                      for field in FIELDS if before[field] != after[field]}
            if not fields:
                continue
            if "status" not in fields:
                kind = "details_changed"
            elif after["status"] == "free":
                kind = "confirmed_free" if before["status"] == "unverified" else "restored_free"
            elif after["status"] == "unverified":
                kind = "verification_lost"
            elif before["status"] == "free":
                kind = "no_longer_free"
            else:
                kind = "status_changed"
            result.append(dict(identity, kind=kind, before=before, after=after, fields=fields))
    return {"baseline": old_date, "current": new_date, "changes": result}


def confirmed_regressions(changes):
    """Report only changes backed by comparable records, not missing evidence."""
    results = []
    for change in changes:
        before, after = change["before"], change["after"]
        if not before or not after or before["status"] != "free":
            continue
        reasons = []
        if after["status"] in ("paid", "retired"):
            reasons.append("no_longer_free")
        elif after["status"] == "free":
            if before["access"] != "client-only" and after["access"] == "client-only":
                reasons.append("api_access_lost")
            if before["access"] == "anonymous" and after["access"] == "key":
                reasons.append("api_key_now_required")
            a, b = before["quota"], after["quota"]
            if (a and b and (a["unit"], a["per"]) == (b["unit"], b["per"])
                    and b["amount"] < a["amount"]):
                reasons.append("comparable_quota_reduced")
        if reasons:
            results.append({"provider": change["provider"], "model_id": change["model_id"],
                            "reasons": reasons})
    return results


def evidence_review(snapshot, max_age_days):
    observed_on, routes = snapshot
    end = date.fromisoformat(observed_on)
    warnings = []
    for (provider, model_id), route in sorted(routes.items()):
        if route["status"] != "free":
            continue
        verified_on = route["verified_on"]
        age = (end - date.fromisoformat(verified_on)).days if verified_on else None
        if age is None or age > max_age_days:
            warnings.append(dict(provider=provider, model_id=model_id, verified_on=verified_on,
                                 age_days=age, reason="missing_date" if age is None else "stale"))
    return {"as_of": observed_on, "max_age_days": max_age_days, "warnings": warnings}


def display(value):
    if value is None:
        return "unknown"
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, dict):
        return f"{value['amount']} {value['unit']}/{value['per']}"
    return value


def render(report):
    lines = [f"Route comparison: {report['baseline']} -> {report['current']}"]
    if not report["changes"]:
        lines.append("No changes observed.")
    for c in report["changes"]:
        lines.append(f"- {c['provider']} / {c['model_id']}: {c['kind'].replace('_', ' ')}")
        for field, values in c["fields"].items():
            lines.append(f"  {LABELS[field]}: {display(values['before'])} -> {display(values['after'])}")
        record = c["after"] or c["before"]
        if c["before"] is None or c["after"] is None:
            lines.append(f"  {'previous ' if c['after'] is None else ''}status: {record['status']}")
        if record["evidence"]:
            lines.append(f"  {'previous ' if c['after'] is None else ''}source: {record['evidence']}")
    if "confirmed_regressions" in report:
        lines.append("Confirmed regressions:")
        regressions = report["confirmed_regressions"]
        if not regressions:
            lines.append("- None.")
        for item in regressions:
            reasons = ", ".join(reason.replace("_", " ") for reason in item["reasons"])
            lines.append(f"- {item['provider']} / {item['model_id']}: {reasons}")
    if "evidence_review" in report:
        review = report["evidence_review"]
        lines.append(f"Evidence review (as of {review['as_of']}, max {review['max_age_days']} days):")
        if not review["warnings"]:
            lines.append("- No stale or missing verification dates.")
        for item in review["warnings"]:
            detail = ("verification date missing" if item["age_days"] is None
                      else f"last verified {item['age_days']} days ago")
            lines.append(f"- {item['provider']} / {item['model_id']}: {detail}")
    return "\n".join(lines)


def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{path}: {exc}") from exc
    return parse_snapshot(data, str(path))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", help="path to the older JSON snapshot")
    parser.add_argument("current", help="path to the newer JSON snapshot")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    parser.add_argument("--fail-on-change", action="store_true", help="exit 1 on any change")
    parser.add_argument("--fail-on-regression", action="store_true",
                        help="exit 1 only for confirmed free-route access or quota regressions")
    parser.add_argument("--max-evidence-age", type=int, metavar="DAYS",
                        help="flag free routes with missing or older verification dates")
    args = parser.parse_args(argv)
    if args.max_evidence_age is not None and args.max_evidence_age < 0:
        parser.error("--max-evidence-age must be non-negative")
    try:
        baseline, current = load(args.baseline), load(args.current)
        report = compare(baseline, current)
        if args.fail_on_regression:
            report["confirmed_regressions"] = confirmed_regressions(report["changes"])
        if args.max_evidence_age is not None:
            report["evidence_review"] = evidence_review(current, args.max_evidence_age)
    except InputError as exc:
        print(f"free-model-ledger: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else render(report))
    return int(bool((args.fail_on_change and report["changes"])
                    or report.get("confirmed_regressions")))


if __name__ == "__main__":
    raise SystemExit(main())
