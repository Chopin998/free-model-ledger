# Changelog / 更新日志

## Unreleased

- Fixed import of UTF-8 snapshots saved with a byte-order mark (BOM). Both input files accept UTF-8 with or without a BOM; comparison and validation rules are unchanged.

## 0.3.0 (2026-12-05)

- Added an opt-in regression exit gate distinguishing confirmed free-access and comparable quota loss from missing or inconclusive evidence.
- Added three tests for mixed changes, machine-readable reasons, and non-failing missing entries.
- 新增明确退化门槛；目录缺项、额度单位不同不触发失败。

## 0.2.0 (2026-12-05)

- Added an opt-in freshness review for missing or old evidence-check dates on free routes, without reclassifying them.
- Kept older snapshots readable and documented the date boundary with synthetic examples.
- Added three regression tests for freshness, invalid dates, and unchanged route status.
- 新增免费渠道证据时效提示，不把待复核等同于下架。

## 0.1.0 (2026-12-05)

- Added local snapshot validation, deterministic route comparison, and plain-text and JSON reports.
- Separated “not observed” and “no longer verified” from confirmed paid or retired status.
- Added read-only GitHub Actions CI, synthetic fixtures and automated tests for status transitions, quota/access changes, input validation, and CLI exit codes.
- 首版支持离线比较；区分未观察到、未重新核实与确认失效，附模拟样例和测试。
