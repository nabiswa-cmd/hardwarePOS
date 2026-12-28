import json
from datetime import date

from django.http import JsonResponse
from django.views.decorators.http import require_GET, require_POST

from core.http import bad, login_required_json

from . import services
from .models import Customer


@require_GET
@login_required_json
def search(request):
    if not request.user.can("sales.make"):
        return bad("You are not allowed to search customers.", 403)
    rows = services.search_customers(request.GET.get("q", ""))
    return JsonResponse({"ok": True, "customers": [
        {"id": row.pk, "name": row.name, "phone": row.phone, "reference": row.reference,
         "credit_enabled": row.credit_enabled, "credit_limit": str(row.credit_limit),
         "credit_balance": str(row.credit_balance), "loyalty_points": row.loyalty_balance}
        for row in rows
    ]})


@require_POST
@login_required_json
def create(request):
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError
        customer = services.create_customer(request.user, data)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return bad(str(exc) or "Invalid customer details.")
    return JsonResponse({"ok": True, "id": customer.pk, "name": customer.name}, status=201)


@require_POST
@login_required_json
def repayment(request, customer_id):
    if not request.user.is_manager:
        return bad("A manager must record customer repayments.", 403)
    try:
        data = json.loads(request.body.decode("utf-8") or "{}")
        entry = services.record_repayment(customer_id=customer_id, amount=data.get("amount"), user=request.user,
                                          reference=data.get("reference", ""),
                                          idempotency_key=data.get("idempotency_key", ""))
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError, Customer.DoesNotExist) as exc:
        return bad(str(exc) or "Invalid repayment.")
    return JsonResponse({"ok": True, "entry_id": entry.pk, "balance": str(entry.customer.credit_balance)})


@require_GET
@login_required_json
def account_statement(request, customer_id):
    if not request.user.is_manager and not request.user.can("sales.view_all"):
        return bad("You are not allowed to view customer statements.", 403)
    try:
        customer = Customer.objects.get(pk=customer_id)
    except Customer.DoesNotExist:
        return bad("Customer not found.", 404)
    rows = services.statement(customer)
    return JsonResponse({"ok": True, "customer": customer.name, "balance": str(customer.credit_balance),
                         "entries": [{"date": row["entry"].created_at.isoformat(),
                                      "kind": row["entry"].get_kind_display(),
                                      "reference": row["entry"].reference,
                                      "amount": str(row["entry"].amount),
                                      "balance": str(row["balance"])} for row in rows]})
