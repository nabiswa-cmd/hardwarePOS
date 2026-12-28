# Hardware POS upgrade status

Updated: 2026-12-28

This tracks the 15 phases from the supplied upgrade plan. “Implemented” means application code is present; physical compatibility still needs testing on the target tills.

## Implemented in this worktree

### Phases 1–2: delivered work and existing tests

- Inspected `apply_print_mode.py`, `apply_customer_display.py`, and `apply_sales_export.py`. Their changes are already in the worktree, so the scripts were not rerun.
- Existing per-till printer mode, customer display, and CSV sales/payment summary tests passed (10 tests).
- Updated refund test helpers to use the exact refund snapshot required by the approval flow. Generated static deployment files with `collectstatic`.
- Fixed manager dashboard labels, mobile quick navigation, receipt-agent error text, and POS volume display found by the suite.
- Final full-suite run: 1,132 tests, all passed, 4 skipped. The run included the new customer, expiry, and slow-moving report coverage and the updated device/POS checks.

### Phases 3–4: customers, credit, loyalty, and SMS

- Added customer records, append-only credit and loyalty ledgers, admin support, customer search/create, account statements, repayments, and checkout customer selection.
- Added credit checkout with due dates, limit enforcement, and exact transaction-bound manager/supervisor approval for exceptions. Credit sales do not create fake payment rows.
- Added loyalty earn/redeem ledger services with idempotency and expiry tracking.
- Added consent-aware SMS queue, editable templates, idempotency, retry handling, repayment confirmations, receipt enqueueing, and overdue reminder scheduling. `python manage.py sms_worker` processes queued messages.
- Customer tests passed (11 tests). Provider delivery is not verified; “sent” currently means accepted by the configured provider, and no delivery callback is wired.
- Customer-specific discounts and loyalty redemption are not yet applied automatically during POS checkout.

### Phases 8 and 12: expiry and slow-moving stock

- Added an expiry dashboard at `/manage/stock/expiry/` using remaining batch quantities, with expired and 7/14/30/60 day groups. Expired items are directed to the existing audited stock-adjustment workflow.
- Added a slow-moving report at `/manage/slow-moving/` with 30/60/90/180 day periods, no-sale products, sales frequency, days since last sale, oldest remaining received stock age, and cost value only for users allowed to see cost.
- Added and passed tests for expiry grouping and slow-moving report access.

## Existing support that is still partial

| Phase | Current state | Remaining work |
| --- | --- | --- |
| 5 Card and bank payments | Checkout currently enables cash and confirmed M-PESA only. Card and bank are disabled. | Add a real terminal/provider confirmation adapter, bank confirmation and reconciliation workflow, transaction references, and refunds. No provider or terminal credentials are present for live verification. |
| 6 Multi-branch | Existing single-shop architecture. | Branch data model, scoped permissions/prices/stock, transfers, and branch reports are not implemented. |
| 7 Bulk product operations | Existing product import/edit paths. | Audit preview/error reporting, Excel support, filtered exports, and the full set of bulk price/stock/category/brand/status operations. |
| 9 Fingerprint | Assertion signing groundwork exists; `windows_hello_verify()` returns unavailable. | Windows Hello consent integration, enrollment/verification UX, reader checks, and device validation. No biometric data is stored by the app. |
| 10 Offline POS | Local-server operation, local till service, backups, and online-server sync exist. | Cloud-hosted local transaction queue and conflict-safe transaction sync are not implemented. Online payment processing remains unavailable offline. |
| 11 Hardware management | Receipt-agent pairing, printer queue reporting, scanner configuration, and customer display exist. | Central dashboard and real interfaces for label printers, scales, pole displays, and broader device error reporting. |
| 13 PDF and advanced filters | CSV sales export and several filtered reports exist. | PDF export and consistent filters across refunds, expenses, reconciliation, statements, and future branch reports. |
| 14 Physical verification | Automated integrations exist for current devices. | Run the supplied failure/recovery scenarios with actual printer, drawer, scanner, display, scale, and reader hardware. |
| 15 Deployment docs | Windows installation and printer setup docs exist. | Document SMS, customer credit, offline/cloud limitations, hardware capabilities, and any new branch/provider setup after those features land. |

## Validation and deployment notes

- `python manage.py check` passed.
- `python manage.py makemigrations --check --dry-run` reported no changes.
- No production database migration or hardware configuration was applied. Run migrations during deployment after backing up the target database.
- The worktree contained unrelated uncommitted application and script files before this work. Those changes were preserved.
