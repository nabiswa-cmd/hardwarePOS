"""The sales report as a CSV file (opens in Excel), and totals by payment method."""
import csv
import io
from decimal import Decimal

from django.db.models import Count, Sum

from .models import Payment
from . import reporting


def payments_by_method(day_from, day_to):
    """Money taken on completed sales, by method. Refunds are not subtracted."""
    labels = dict(Payment.METHODS)
    rows = (Payment.objects.filter(sale__in=reporting._sales(day_from, day_to))
            .values("method").annotate(count=Count("id"), total=Sum("amount")).order_by("method"))
    return [{"method": labels.get(r["method"], r["method"]), "count": r["count"], "total": r["total"].quantize(Decimal("0.01"))} for r in rows]


def _safe(value):
    # Stop Excel from running a name such as "=1+1" as a formula.
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + value
    return value


def csv_for(day_from, day_to, *, hardware_mode=False):
    report = reporting.report(day_from, day_to)
    out = io.StringIO()
    out.write("\ufeff")                     # tells Excel the file is UTF-8
    writer = csv.writer(out)

    def row(*values):
        writer.writerow([_safe(v) for v in values])

    row("Sales report", day_from.isoformat(), "to", day_to.isoformat())
    row()
    row("Payments on sales (before refunds)")
    row("Method", "Payments", "KES")
    for p in payments_by_method(day_from, day_to):
        row(p["method"], p["count"], p["total"])
    row()
    row("Sales by day and cashier")
    row("Day", "Cashier", "Authorized by", "Sales", "Revenue excl. VAT (KES)")
    for r in report["sales_by_cashier"]:
        row(r["day"].isoformat(), r["cashier"], r["authorized_by"], r["sale_count"], r["sales_revenue"])
    row()
    row("Products")
    row("Product", "Selling unit", "Quantity sold", "Quantity refunded", "Gross sales (KES)", "Gross refunds (KES)",
        "Net revenue excl. VAT (KES)")
    for r in report["selling_units"]:
        if hardware_mode and r["is_partial"]:
            continue
        row(r["product_name"], r["selling_unit"], r["quantity_sold"], r["quantity_refunded"],
            r["sales_gross"], r["refunds_gross"], r["net_revenue"])
    return out.getvalue()
