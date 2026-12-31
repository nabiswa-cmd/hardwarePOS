"""Audited supervisor cash removals from an open till drawer."""
from decimal import Decimal, InvalidOperation

from django.db import transaction

from core import audit

from .cashup import snapshot
from .cashup_rules import money
from .models import CashCollection, CashierShift


class CashCollectionError(ValueError):
    pass


@transaction.atomic
def collect_cash(user, shift_id, amount, reason="", *, ip=None):
    if not user.can("shifts.close_any"):
        raise PermissionError("Only a supervisor or manager can collect cash from a till.")
    try:
        value = money(Decimal(str(amount)))
    except (InvalidOperation, ValueError, TypeError):
        raise CashCollectionError("Enter a valid cash amount.") from None
    if not value.is_finite() or value <= 0:
        raise CashCollectionError("Cash collected must be greater than zero.")
    note = " ".join(str(reason or "").split())
    if len(note) < 3:
        raise CashCollectionError("Enter a short reason for the cash collection.")
    if len(note) > 250:
        raise CashCollectionError("The reason must be 250 characters or fewer.")

    shift = (CashierShift.objects.select_for_update().select_related("till", "cashier")
             .filter(pk=shift_id, closed_at__isnull=True).first())
    if shift is None:
        raise CashCollectionError("That till shift is closed or no longer available.")
    current = snapshot(shift)["expected_cash"]
    if value > current:
        raise CashCollectionError(f"The drawer currently holds KES {current:,.2f}; collect no more than that amount.")

    collection = CashCollection.objects.create(shift=shift, amount=value, reason=note, collected_by=user)
    audit.record("cash_drawer.collected", actor=user, object_type="cash_collection",
                 object_ref=collection.pk,
                 new={"receipt": collection.receipt_number, "amount": str(value), "shift": shift.pk,
                      "till": shift.till.number, "cashier": shift.cashier.display_name},
                 reason=note, ip=ip, till_number=shift.till.number)
    return collection
