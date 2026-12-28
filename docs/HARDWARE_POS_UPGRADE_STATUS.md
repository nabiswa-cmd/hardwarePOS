# Hardware POS Upgrade Status

Updated: 2026-12-28

This is the phase-by-phase implementation record for the Marimari POS upgrade. It reflects the current worktree and test results; a feature is not marked complete until its application behavior has been checked.

## Phase 1: Delivered implementations

Inspected `apply_print_mode.py`, `apply_customer_display.py`, and `apply_sales_export.py` and compared their target changes with the current application. Their changes are already present: per-till server printing and migration `tills.0012`, the second-screen customer display, and the sales CSV/payment summary. The installer scripts were not rerun because their target changes are already in the worktree.

Verification: `sales.test_print_mode`, `sales.test_customer_display`, and `sales.test_report_export` passed (10 tests). Physical printer, drawer, and second-display checks remain pending; the automated tests do not establish device compatibility.

## Phase 2: Existing test failures

Baseline: `python manage.py test --verbosity 1` found 1,119 tests: 16 failures, 10 errors, and 4 skipped. The errors came from refund test helpers creating approval tokens without the exact refund snapshot now required by the application.

Updated the accounting and till test helpers to bind their approval tokens to the same refund snapshot as the production approval flow. The affected suites passed (61 tests). The generated deployment static files were absent; `collectstatic` copied 168 files, and `tills.tests_pure.test_logo_assets` passed (7 tests).

Latest complete elevated suite: 1,119 tests, 16 failures, 1 error, 4 skipped. The remaining error was the missing static copy and passed after `collectstatic`. The 16 failures remain to be diagnosed and fixed; they include manager-page markup, device-management display, received-product notices, and POS screen expectations. No failing test was deleted or skipped.

## Remaining phases

| Phase | Status | Next work |
| --- | --- | --- |
| 3 Customer accounts and credit | Not started | Add auditable customer, ledger, credit, loyalty, and discount workflows and connect checkout. |
| 4 SMS notifications | Not started | Add provider configuration, consent, delivery history, retry, and idempotent receipt dispatch. |
| 5 Card and bank payments | Not started | Define confirmed payment-provider interfaces and reconciliation; no credentials or terminal are available for live verification. |
| 6 Multi-branch | Not started | Add branch-scoped inventory, transfers, permissions, and reports with a single-branch default. |
| 7 Product bulk operations | Partial existing support | Audit and extend current bulk edit/import/export paths without creating a duplicate module. |
| 8 Expiry management | Partial existing support | Extend existing `StockLot` expiry data with alerts, reports, and batch-aware stock handling. |
| 9 Fingerprint authentication | Groundwork exists | Audit Windows biometric integration; actual reader enrollment and verification need a compatible device. |
| 10 Offline POS | Partial existing support | Audit local till and sync paths; add idempotent queued transactions and recovery coverage where missing. |
| 11 Central hardware management | Partial existing support | Consolidate printer/scanner/device controls and add real detection for supported interfaces. |
| 12 Slow-moving reports | Not started | Add configurable sales-frequency and stock-age reports using existing reporting services. |
| 13 PDF reports and filters | Partial existing support | Extend current CSV/Excel reports and add PDF output while reusing filtered querysets. |
| 14 Physical hardware testing | Pending | Requires printer, drawer, scanners, displays, scale, and fingerprint reader on target Windows tills. |
| 15 Deployment documentation | Partial existing docs | Update installation, hardware, offline, backup, branch, and troubleshooting procedures as phases land. |

## Database and deployment

No data migration was run against `dev.sqlite3`. The existing `tills.0012_till_server_printing` migration is present and applied in the test database. `collectstatic` generated the local `staticfiles` deployment directory.

## Worktree note

The repository already had uncommitted application changes and added upgrade files before this work began. Those were preserved. The only test-source edits made here are the refund approval helper updates described above.
