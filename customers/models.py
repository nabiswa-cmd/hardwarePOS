from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Sum


class Customer(models.Model):
    ACTIVE, INACTIVE, BLOCKED = "ACTIVE", "INACTIVE", "BLOCKED"
    STATUSES = [(ACTIVE, "Active"), (INACTIVE, "Inactive"), (BLOCKED, "Blocked")]
    REGULAR, BUSINESS = "REGULAR", "BUSINESS"
    TYPES = [(REGULAR, "Regular"), (BUSINESS, "Business")]
    NO_DISCOUNT, PERCENT, FIXED = "NONE", "PERCENT", "FIXED"
    DISCOUNTS = [(NO_DISCOUNT, "No discount"), (PERCENT, "Percentage"), (FIXED, "Fixed amount")]

    name = models.CharField(max_length=160)
    phone = models.CharField(max_length=32, blank=True, db_index=True)
    email = models.EmailField(blank=True)
    address = models.TextField(blank=True)
    reference = models.CharField(max_length=60, blank=True, null=True, unique=True)
    customer_type = models.CharField(max_length=12, choices=TYPES, default=REGULAR)
    status = models.CharField(max_length=12, choices=STATUSES, default=ACTIVE, db_index=True)
    notes = models.TextField(blank=True)
    sms_consent = models.BooleanField(default=False)
    sms_receipts = models.BooleanField(default=False)
    sms_account_reminders = models.BooleanField(default=False)
    credit_enabled = models.BooleanField(default=False)
    credit_limit = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_type = models.CharField(max_length=8, choices=DISCOUNTS, default=NO_DISCOUNT)
    discount_value = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    registered_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="customers_created")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.CheckConstraint(condition=models.Q(credit_limit__gte=0), name="customer_credit_limit_nonnegative"),
                       models.CheckConstraint(condition=models.Q(discount_value__gte=0), name="customer_discount_nonnegative")]

    def __str__(self):
        return self.name

    @property
    def credit_balance(self):
        total = self.credit_entries.aggregate(value=Sum("amount"))["value"]
        return total or Decimal("0.00")

    @property
    def loyalty_balance(self):
        from django.db.models import Q
        from django.utils import timezone
        total = self.loyalty_entries.filter(Q(expires_at__isnull=True) | Q(expires_at__gte=timezone.localdate())) \
            .aggregate(value=Sum("points"))["value"]
        return max(total or 0, 0)


class CreditEntry(models.Model):
    OPENING, SALE, REPAYMENT, ADJUSTMENT = "OPENING", "SALE", "REPAYMENT", "ADJUSTMENT"
    KINDS = [(OPENING, "Opening balance"), (SALE, "Credit sale"),
             (REPAYMENT, "Repayment"), (ADJUSTMENT, "Adjustment")]

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="credit_entries")
    sale = models.ForeignKey("sales.Sale", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="customer_credit_entries")
    kind = models.CharField(max_length=12, choices=KINDS)
    # Positive increases the amount owed; negative records a repayment or credit adjustment.
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    due_at = models.DateField(null=True, blank=True)
    reference = models.CharField(max_length=80, blank=True)
    idempotency_key = models.CharField(max_length=100, unique=True, null=True, blank=True)
    reason = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="credit_entries_created")
    authorized_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="credit_entries_authorized")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [models.CheckConstraint(condition=~models.Q(amount=0), name="credit_entry_nonzero")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Customer credit ledger entries are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Customer credit ledger entries cannot be deleted.")


class LoyaltyEntry(models.Model):
    EARN, REDEEM, ADJUSTMENT = "EARN", "REDEEM", "ADJUSTMENT"
    KINDS = [(EARN, "Earned"), (REDEEM, "Redeemed"), (ADJUSTMENT, "Adjustment")]
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="loyalty_entries")
    sale = models.ForeignKey("sales.Sale", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="customer_loyalty_entries")
    kind = models.CharField(max_length=12, choices=KINDS)
    points = models.IntegerField()
    idempotency_key = models.CharField(max_length=100, unique=True)
    expires_at = models.DateField(null=True, blank=True)
    reason = models.CharField(max_length=250, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="loyalty_entries_created")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [models.CheckConstraint(condition=~models.Q(points=0), name="loyalty_entry_nonzero")]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("Customer loyalty entries are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("Customer loyalty entries cannot be deleted.")


class LoyaltySettings(models.Model):
    points_per_100_kes = models.PositiveSmallIntegerField(default=1)
    kes_per_point = models.DecimalField(max_digits=7, decimal_places=2, default=Decimal("0.10"))
    minimum_redeem_points = models.PositiveIntegerField(default=100)
    expiry_months = models.PositiveSmallIntegerField(default=0, help_text="Zero means points do not expire.")

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def __str__(self):
        return "Loyalty settings"


class SMSMessage(models.Model):
    RECEIPT, PAYMENT, REPAYMENT, REMINDER, STATEMENT = "RECEIPT", "PAYMENT", "REPAYMENT", "REMINDER", "STATEMENT"
    KINDS = [(RECEIPT, "Receipt"), (PAYMENT, "Payment confirmation"), (REPAYMENT, "Repayment confirmation"),
             (REMINDER, "Balance reminder"), (STATEMENT, "Account statement")]
    QUEUED, SENDING, SENT, FAILED = "QUEUED", "SENDING", "SENT", "FAILED"
    STATUSES = [(QUEUED, "Queued"), (SENDING, "Sending"), (SENT, "Accepted by provider"), (FAILED, "Failed")]

    customer = models.ForeignKey(Customer, null=True, blank=True, on_delete=models.PROTECT, related_name="sms_messages")
    phone = models.CharField(max_length=32)
    kind = models.CharField(max_length=12, choices=KINDS)
    body = models.CharField(max_length=1000)
    idempotency_key = models.CharField(max_length=120, unique=True)
    status = models.CharField(max_length=8, choices=STATUSES, default=QUEUED, db_index=True)
    provider_message_id = models.CharField(max_length=120, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_error = models.CharField(max_length=500, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.get_kind_display()} to {self.phone} ({self.status})"


class SMSMessageTemplate(models.Model):
    kind = models.CharField(max_length=12, choices=SMSMessage.KINDS, unique=True)
    body = models.CharField(max_length=500)
    active = models.BooleanField(default=True)

    def __str__(self):
        return self.get_kind_display()
