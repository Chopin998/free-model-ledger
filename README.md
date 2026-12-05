# Free Model Ledger

An offline command-line tool for reviewing changes between two manually documented model-route catalogs. It separates a confirmed price/status change from an entry that was simply missing in the latest catalog. No SDK, API key, network, or persistent data store is required.

面向免费模型渠道核查的离线快照比较工具。目录没找到不等于下架，公布的优惠也不等于本地调用成功。本工具只比较人工记录的目录，不会发送请求，示例中的平台、模型和域名均为虚构。

## Quick start / 快速开始

Requires Python 3.10+; no third-party packages. From the repository root:

```shell
python ledger.py examples/before.json examples/after.json
python ledger.py examples/before.json examples/after.json --max-evidence-age 7
python ledger.py examples/before.json examples/after.json --json
python -m unittest discover -s tests -v
```

The example reports a new route, a route not observed in the current input, a newly verified route, and a known route whose quota fell from 50 to 30 requests/day and which now requires a key. With `--fail-on-change`, the exit code is 1 for any change, including an evidence URL update; ordinary successful runs return 0 and invalid input returns 2.

Use `--max-evidence-age N` to get a separate review list for free routes whose
evidence was checked more than N days before the current snapshot date, or
whose check date was never recorded. The boundary day is included as fresh.
A warning does not change a route's status, the diff, or its exit code.

`--max-evidence-age 7` 会单列超过七天未核实或没有核实日期的免费条目；不会把待复核条目标为下架。

Use `--fail-on-regression` to return 1 only when a previously free route is
confirmed paid or retired, changes from API to client-only or from anonymous
to key-required, or its quota drops in the **same unit and period**. Missing
entries, unverified status, and incomparable quotas are still shown in the
diff, but do not trip the gate. With `--json`, the gate emits a separate list
of explicit reasons. Combining both failure flags still returns 1 for any
change; use just the regression flag to ignore informational changes.

`--fail-on-regression` 仅对确认的可用性下降返回 1；未见条目或口径不同不算退化。

## Snapshot schema / 快照格式

- Root: `schema_version: 1`, `observed_on` in YYYY-MM-DD, `routes` array.
- Unique, case-sensitive key: `provider` and `model_id`. Keep provider names stable across snapshots.
- `status`: `free`, `paid`, `retired`, or `unverified`. Mark a listed but unchecked route as `unverified` if necessary; an absent record is reported separately as `not_observed`.
- `access`: `anonymous`, `key`, `client-only`, or null. `client-only` is **not** a general API.
- `quota`: null or `{"amount":50,"unit":"requests","per":"day"}`. Units are `requests`/`tokens`; periods are `minute`/`hour`/`day`/`month`. Null is **unknown**, not unlimited.
- `regions`: null or a nonempty list of documented labels. Reordering regions does not create false diffs.
- `evidence`: HTTPS model-specific documentation URL or null. Free entries require evidence and a known access type. Use public URLs only; strip credentials, session tokens, and any private identifiers before committing snapshot data.

- `verified_on`: optional local record of when the evidence was checked, in YYYY-MM-DD. Requires an evidence URL and cannot follow the snapshot date. It does not mean there was an actual API call.

The tool does not open evidence links, test inference, give privacy advice, or estimate model quality. It accepts one quota per route; do not convert unlike units or infer region support. A provider-only change should not be treated as an intelligence score change.

## Maintenance / 维护

Run the tests before each change. Record only verified implementation or documentation changes in [CHANGELOG.md](CHANGELOG.md); do not append empty maintenance entries. Small next steps: add fixture(s) for platform-policy changes and assess whether multiple quotas can be represented without breaking v1 input.
