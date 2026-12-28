from decimal import Decimal, InvalidOperation
from datetime import date
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from .models import CreditEntry, Customer, LoyaltyEntry, LoyaltySettings, SMSMessage, SMSMessageTemplate


class CustomerError(ValueError):
    pass


def clean_money(value, label):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        raise CustomerError(f"Enter a valid {label} amount.") from None
    if not amount.is_finite():
        raise CustomerError(f"Enter a valid {label} amount.")
    return amount.quantize(Decimal("0.01"))


def clean_name(value):
    name = " ".join(str(value or "").split())
    if not name or len(name) > 160:
        raise CustomerError("Enter a customer name (up to 160 characters).")
    return name


@transaction.atomic
def create_customer(user, data):
    if not user.is_manager and not user.can("customers.manage"):
        raise CustomerError("You are not allowed to manage customers.")
    name = clean_name(data.get("name"))
    reference = " ".join(str(data.get("reference") or "").split())[:60]
    customer = Customer(
        name=name, phone=" ".join(str(data.get("phone") or "").split())[:32],
        email=str(data.get("email") or "").strip(), address=str(data.get("address") or "").strip(),
        reference=reference or None, customer_type=data.get("customer_type") or Customer.REGULAR,
        notes=str(data.get("notes") or "").strip(), created_by=user,
    )
    try:
        customer.full_clean()
        customer.save()
    except ValidationError as exc:
        raise CustomerError(" ".join(exc.messages)) from exc
    return customer


def search_customers(query, *, limit=20):
    from django.db.models import Q
    q = " ".join(str(query or "").split())[:80]
    if len(q) < 2:
        return []
    return list(Customer.objects.filter(status=Customer.ACTIVE).filter(
        Q(name__icontains=q) | Q(phone__icontains=q) | Q(reference__icontains=q)
    ).order_by("name", "id")[:max(1, min(int(limit), 50))])


@transaction.atomic
def open_balance(*, customer_id, amount, user, reason, idempotency_key):
    if not user.is_manager:
        raise CustomerError("Only a manager can set an opening customer balance.")
    value = clean_money(amount, "opening balance")
    if value <= 0:
        raise CustomerError("Opening balance must be greater than zero.")
    if not str(idempotency_key or "").strip():
        raise CustomerError("Opening balances require a unique operation reference.")
    customer = Customer.objects.select_for_update().get(pk=customer_id)
    entry, created = CreditEntry.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={"customer": customer, "kind": CreditEntry.OPENING, "amount": value,
                  "reason": str(reason or "Opening balance")[:250], "created_by": user,
                  "authorized_by": user},
    )
    if not created and (entry.customer_id != customer.pk or entry.amount != value):
        raise CustomerError("That operation reference is already used for a different balance entry.")
    return entry


@transaction.atomic
def check_credit(customer_id, amount, *, manager_exception=False):
    customer = Customer.objects.select_for_update().filter(pk=customer_id).first()
    if not customer or customer.status != Customer.ACTIVE:
        raise CustomerError("Choose an active customer before completing this credit sale.")
    if not customer.credit_enabled:
        raise CustomerError("Credit purchasing is not enabled for this customer.")
    amount = Decimal(amount)
    balance = customer.credit_balance
    if balance + amount > customer.credit_limit and not manager_exception:
        raise CustomerError("This sale would exceed the customer credit limit.")
    return customer


@transaction.atomic
def record_credit_sale(customer, sale, *, user, due_at=None, manager_exception=None):
    if sale.status != "COMPLETED":
        raise CustomerError("Only a completed sale can be posted to customer credit.")
    if sale.customer_id != customer.pk:
        raise CustomerError("The sale customer does not match the credit account.")
    return CreditEntry.objects.get_or_create(
        idempotency_key=f"sale:{sale.pk}",
        defaults={"customer": customer, "sale": sale, "kind": CreditEntry.SALE,
                  "amount": sale.total, "due_at": due_at, "reference": sale.number or "",
                  "reason": "Credit sale", "created_by": user,
                  "authorized_by": manager_exception},
    )[0]


@transaction.atomic
def record_repayment(*, customer_id, amount, user, reference="", idempotency_key=""):
    value = clean_money(amount, "repayment")
    if value <= 0:
        raise CustomerError("Repayment must be greater than zero.")
    customer = Customer.objects.select_for_update().filter(pk=customer_id).first()
    if not customer:
        raise CustomerError("Customer account not found.")
    if not str(idempotency_key or "").strip():
        raise CustomerError("Repayments require a unique operation reference.")
    previous = CreditEntry.objects.filter(idempotency_key=idempotency_key).first()
    if previous:
        if previous.customer_id != customer.pk or previous.amount != -value:
            raise CustomerError("That operation reference is already used for a different repayment.")
        return previous
    if value > customer.credit_balance:
        raise CustomerError("Repayment cannot be greater than the outstanding balance.")
    entry = CreditEntry.objects.create(customer=customer, kind=CreditEntry.REPAYMENT, amount=-value,
                                       reference=str(reference or "")[:80], idempotency_key=idempotency_key,
                                       reason="Customer repayment", created_by=user)
    enqueue_account_notice(customer, sms_text(SMSMessage.REPAYMENT,
                           "Payment of KES {amount} received. Outstanding balance: KES {balance}.",
                           amount=f"{value:.2f}", balance=f"{customer.credit_balance:.2f}"),
                           idempotency_key=f"repayment:{entry.pk}", kind=SMSMessage.REPAYMENT)
    return entry


@transaction.atomic
def award_sale_points(customer, sale, *, user, points_per_100=1):
    if not customer or sale.status != "COMPLETED":
        return None
    settings = LoyaltySettings.load()
    points_per_100 = settings.points_per_100_kes
    points = int((sale.total / Decimal("100")) * int(points_per_100))
    if points <= 0:
        return None
    expires_at = None
    if settings.expiry_months:
        today = timezone.localdate()
        month = today.month - 1 + settings.expiry_months
        year = today.year + month // 12
        month = month % 12 + 1
        day = min(today.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                              31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        expires_at = date(year, month, day)
    return LoyaltyEntry.objects.get_or_create(
        idempotency_key=f"sale:{sale.pk}",
        defaults={"customer": customer, "sale": sale, "kind": LoyaltyEntry.EARN,
                  "points": points, "expires_at": expires_at, "reason": "Sale points", "created_by": user},
    )[0]


@transaction.atomic
def redeem_points(*, customer_id, points, user, idempotency_key, sale=None):
    try:
        points = int(points)
    except (TypeError, ValueError):
        raise CustomerError("Enter a valid number of loyalty points.") from None
    settings = LoyaltySettings.load()
    if points < settings.minimum_redeem_points:
        raise CustomerError(f"At least {settings.minimum_redeem_points} points are needed to redeem.")
    if not str(idempotency_key or "").strip():
        raise CustomerError("Loyalty redemption requires a unique operation reference.")
    customer = Customer.objects.select_for_update().filter(pk=customer_id, status=Customer.ACTIVE).first()
    if not customer:
        raise CustomerError("Customer account not found.")
    existing = LoyaltyEntry.objects.filter(idempotency_key=idempotency_key).first()
    if existing:
        if existing.customer_id != customer.pk or existing.points != -points:
            raise CustomerError("That operation reference is already used for another redemption.")
        return existing
    usable = customer.loyalty_balance
    if points > usable:
        raise CustomerError("The customer does not have enough unexpired loyalty points.")
    return LoyaltyEntry.objects.create(customer=customer, sale=sale, kind=LoyaltyEntry.REDEEM,
                                       points=-points, idempotency_key=idempotency_key,
                                       reason="Points redeemed", created_by=user)


def enqueue_sms(customer, *, body, kind, idempotency_key):
    if not customer or not customer.sms_consent or not customer.phone:
        return None
    if kind == SMSMessage.RECEIPT and not customer.sms_receipts:
        return None
    if kind in (SMSMessage.REPAYMENT, SMSMessage.REMINDER, SMSMessage.STATEMENT) and not customer.sms_account_reminders:
        return None
    message, _ = SMSMessage.objects.get_or_create(
        idempotency_key=idempotency_key,
        defaults={"customer": customer, "phone": customer.phone, "kind": kind, "body": body[:1000]},
    )
    if (message.customer_id != customer.pk or message.phone != customer.phone or message.body != body[:1000]):
        raise CustomerError("The SMS operation reference is already in use for a different message.")
    return message


def enqueue_sale_receipt(sale):
    if not sale.customer_id:
        return None
    customer = sale.customer
    body = sms_text(SMSMessage.RECEIPT, "{name}, receipt {number}: KES {total}. Thank you.",
                    name=customer.name, number=sale.number, total=f"{sale.total:.2f}")
    return enqueue_sms(customer, kind=SMSMessage.RECEIPT, body=body,
                       idempotency_key=f"sale:{sale.pk}:sms-receipt")


def enqueue_account_notice(customer, body, *, idempotency_key, kind=SMSMessage.REMINDER):
    return enqueue_sms(customer, body=body, kind=kind, idempotency_key=idempotency_key)


def enqueue_overdue_reminders(today=None):
    today = today or timezone.localdate()
    created = 0
    customer_ids = CreditEntry.objects.filter(kind=CreditEntry.SALE, due_at__lt=today) \
        .values_list("customer_id", flat=True).distinct()
    for customer in Customer.objects.filter(pk__in=customer_ids).iterator():
        balance = customer.credit_balance
        if balance <= 0:
            continue
        key = f"overdue:{customer.pk}:{today.isoformat()}"
        already_queued = SMSMessage.objects.filter(idempotency_key=key).exists()
        message = enqueue_account_notice(
            customer, sms_text(SMSMessage.REMINDER,
            "Reminder: your account has an overdue balance of KES {balance}. Please contact the shop.",
            balance=f"{balance:.2f}"),
            idempotency_key=key, kind=SMSMessage.REMINDER,
        )
        created += int(message is not None and not already_queued)
    return created


def process_sms_queue(*, limit=100):
    """Send queued messages through the configured generic JSON SMS API; safe to schedule repeatedly."""
    import requests
    from django.conf import settings

    if not settings.SMS_PROVIDER or not settings.SMS_API_URL or not settings.SMS_API_KEY:
        raise CustomerError("Configure SMS_PROVIDER, SMS_API_URL, and SMS_API_KEY before running the SMS worker.")
    sent = failed = 0
    for _ in range(max(1, min(int(limit), 500))):
        now = timezone.now()
        with transaction.atomic():
            message = (SMSMessage.objects.select_for_update().filter(attempts__lt=5)
                       .filter(models_expiry_filter_sms(now)).order_by("created_at", "id").first())
            if not message:
                break
            message.status = SMSMessage.SENDING
            message.attempts += 1
            message.next_attempt_at = now + timedelta(seconds=settings.SMS_TIMEOUT + 60)
            message.save(update_fields=["status", "attempts", "next_attempt_at"])
            payload = {"to": message.phone, "message": message.body, "sender_id": settings.SMS_SENDER_ID,
                       "idempotency_key": message.idempotency_key}
            message_id = message.pk
        error, provider_id = "", ""
        try:
            response = requests.post(settings.SMS_API_URL, json=payload,
                                     headers={"Authorization": f"Bearer {settings.SMS_API_KEY}",
                                              "Idempotency-Key": payload["idempotency_key"]},
                                     timeout=settings.SMS_TIMEOUT)
            response.raise_for_status()
            result = response.json() if response.content else {}
            provider_id = str((result.get("message_id") or result.get("id") or "")
                              if isinstance(result, dict) else "")[:120]
        except (requests.RequestException, ValueError) as exc:
            error = str(exc)[:500] or "SMS provider did not accept the message."
        with transaction.atomic():
            row = SMSMessage.objects.select_for_update().get(pk=message_id)
            if error:
                failed += 1
                row.status = SMSMessage.FAILED
                row.last_error = error
                row.next_attempt_at = (timezone.now() + timedelta(minutes=min(5 * 2 ** (row.attempts - 1), 360))
                                       if row.attempts < 5 else None)
                row.save(update_fields=["status", "last_error", "next_attempt_at"])
            else:
                sent += 1
                row.status = SMSMessage.SENT
                row.provider_message_id = provider_id
                row.last_error = ""
                row.next_attempt_at = None
                row.sent_at = timezone.now()
                row.save(update_fields=["status", "provider_message_id", "last_error", "next_attempt_at", "sent_at"])
    return {"sent": sent, "failed": failed}


def sms_text(kind, default, **values):
    template = SMSMessageTemplate.objects.filter(kind=kind, active=True).values_list("body", flat=True).first()
    try:
        return (template or default).format_map(values)[:1000]
    except (KeyError, ValueError):
        return default.format_map(values)[:1000]


def models_expiry_filter_sms(now):
    from django.db.models import Q
    return (Q(status=SMSMessage.QUEUED, next_attempt_at__isnull=True)
            | Q(status__in=(SMSMessage.QUEUED, SMSMessage.FAILED, SMSMessage.SENDING), next_attempt_at__lte=now))


def statement(customer, *, day_from=None, day_to=None):
    rows = customer.credit_entries.select_related("sale", "created_by").order_by("created_at", "id")
    if day_from:
        rows = rows.filter(created_at__date__gte=day_from)
    if day_to:
        rows = rows.filter(created_at__date__lte=day_to)
    running = Decimal("0.00")
    result = []
    for row in rows:
        running += row.amount
        result.append({"entry": row, "balance": running})
    return result
