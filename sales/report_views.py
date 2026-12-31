"""Management sales and partial-stock reports."""
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.paginator import Paginator
from django.db.models import Count, Max, Min, Sum
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from catalog.services import can_see_cost
from core.decorators import perm_required
from core.models import ShopSettings
from catalog.models import Product
from inventory import movement_rules as mr
from inventory.models import StockLot

from . import report_export, reporting

MOVEMENT_PAGE_SIZE = 50


def _day(raw, default):
    try:
        return datetime.strptime(str(raw), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return default


@perm_required("reports.sales.view")
def sales_report(request):
    hardware_mode = ShopSettings.load().business_type == ShopSettings.BUSINESS_HARDWARE
    today = timezone.localdate()
    day_to = _day(request.GET.get("to"), today)
    day_from = _day(request.GET.get("from"), day_to.replace(day=1))
    if day_from > day_to:
        day_from = day_to

    if request.GET.get("csv"):
        response = HttpResponse(report_export.csv_for(day_from, day_to, hardware_mode=hardware_mode),
                                content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="sales-{day_from.isoformat()}-to-{day_to.isoformat()}.csv"'
        return response

    start_of_week = today - timedelta(days=today.weekday())
    start_of_last_week = start_of_week - timedelta(days=7)
    first_this_month = today.replace(day=1)
    last_month_end = first_this_month - timedelta(days=1)
    presets = [
        ("Today", today, today),
        ("This week", start_of_week, today),
        ("Last week", start_of_last_week, start_of_week - timedelta(days=1)),
        ("This month", first_this_month, today),
        ("Last month", last_month_end.replace(day=1), last_month_end),
    ]
    selected_preset = next((label for label, start, end in presets
                            if day_from == start and day_to == end), None)

    report = reporting.report(day_from, day_to)
    daily_rows = {}
    product_totals = {}
    for row in report["sales_by_cashier"]:
        daily = daily_rows.setdefault(row["day"], {"sales": 0, "revenue": Decimal("0.00")})
        daily["sales"] += row["sale_count"]
        daily["revenue"] += row["sales_revenue"]
    for row in report["selling_units"]:
        product = product_totals.setdefault(
            row["product_id"], {"name": row["product_name"], "units": 0, "revenue": Decimal("0.00")})
        product["units"] += row["quantity_sold"]
        product["revenue"] += row["sales_gross"]

    chart_start = day_from if (day_to - day_from).days < 31 else day_to - timedelta(days=30)
    chart_days = []
    day = chart_start
    while day <= day_to:
        values = daily_rows.get(day, {"sales": 0, "revenue": Decimal("0.00")})
        chart_days.append({"day": day, **values})
        day += timedelta(days=1)
    max_daily_revenue = max((row["revenue"] for row in chart_days), default=Decimal("0.00"))
    for row in chart_days:
        row["width"] = round(row["revenue"] * 100 / max_daily_revenue) if max_daily_revenue else 0

    best_products = sorted(product_totals.values(), key=lambda item: (-item["units"], -item["revenue"], item["name"].casefold()))[:10]
    max_product_units = max((values["units"] for values in best_products), default=0)
    products_chart = [
        {**values, "width": round(values["units"] * 100 / max_product_units) if max_product_units else 0}
        for values in best_products
    ]

    context = {
        "r": report, "day_from": day_from, "day_to": day_to,
        "payments": report_export.payments_by_method(day_from, day_to),
        "today": today, "presets": presets, "selected_preset": selected_preset,
        "daily_chart": chart_days, "product_chart": products_chart,
        "chart_start": chart_start,
        "show_stock": request.user.can("stock.view"),
        "show_audit": request.user.can("audit.view"),
        "show_cost": can_see_cost(request.user),
        "hardware_mode": hardware_mode,
        "hardware_units": [row for row in report["selling_units"] if not row["is_partial"]],
    }
    if context["show_stock"]:
        context["inventory"] = reporting.inventory_position()
        if hardware_mode:
            for row in context["inventory"]["products"]:
                row["stock_value"] = (row["product"].avg_cost * row["product"].stock_qty).quantize(Decimal("0.01"))
        context["movement_summary"] = reporting.movement_summary(day_from, day_to)
        movement_rows = reporting.stock_movements(day_from, day_to).select_related(
            "product", "user", "approved_by", "bottle").order_by("-created_at", "-pk")
        if hardware_mode:
            wine_movement_types = mr.BOTTLE_TYPES | mr.PRODUCT_VOLUME_TYPES
            context["movement_summary"] = [row for row in context["movement_summary"]
                                           if row["movement_type"] not in wine_movement_types]
            movement_rows = movement_rows.exclude(movement_type__in=wine_movement_types)
        context["movement_page"] = Paginator(movement_rows, MOVEMENT_PAGE_SIZE).get_page(
            request.GET.get("movement_page"))
    if context["show_audit"]:
        activity_page = Paginator(reporting.audit_activity(day_from, day_to), MOVEMENT_PAGE_SIZE).get_page(
            request.GET.get("activity_page"))
        context["activity_page"] = activity_page
    return render(request, "sales/sales_report.html", context)


@perm_required("reports.sales.view")
def slow_moving_report(request):
    """Current stock with sales frequency and stock age over a selectable period."""
    try:
        days = int(request.GET.get("days", "90"))
    except (TypeError, ValueError):
        days = 90
    if days not in (30, 60, 90, 180):
        days = 90
    today = timezone.localdate()
    show_cost = can_see_cost(request.user)
    since = today - timedelta(days=days - 1)
    sold = (reporting.SaleItem.objects.filter(sale__status="COMPLETED", sale__completed_at__date__gte=since,
                                               sale__completed_at__date__lte=today)
            .values("product_id").annotate(units=Sum("quantity"), transactions=Count("sale_id", distinct=True),
                                            last_sale=Max("sale__completed_at")))
    sold_by_product = {row["product_id"]: row for row in sold}
    oldest_lot_by_product = {}
    for row in (StockLot.objects.filter(remaining_qty__gt=0).values("product_id")
                .annotate(first_received=Min("received_at"))):
        oldest_lot_by_product[row["product_id"]] = row["first_received"]
    rows = []
    for product in Product.objects.filter(active=True, stock_qty__gt=0).order_by("name"):
        activity = sold_by_product.get(product.pk, {})
        last_sale = activity.get("last_sale")
        rows.append({
            "product": product, "units_sold": activity.get("units") or 0,
            "transactions": activity.get("transactions") or 0, "last_sale": last_sale,
            "days_since_sale": (today - timezone.localtime(last_sale).date()).days if last_sale else None,
            "stock_days": ((today - timezone.localtime(oldest_lot_by_product[product.pk]).date()).days
                           if oldest_lot_by_product.get(product.pk) else None),
            "stock_value": product.stock_qty * product.avg_cost if show_cost else None,
        })
    rows.sort(key=lambda row: (row["units_sold"] > 0, row["units_sold"], row["product"].name.casefold()))
    return render(request, "sales/slow_moving_report.html", {
        "rows": rows, "days": days, "since": since, "today": today,
        "no_sales_count": sum(1 for row in rows if row["transactions"] == 0),
        "stock_value": sum((row["stock_value"] for row in rows), Decimal("0.00")) if show_cost else None,
        "show_cost": show_cost,
    })
