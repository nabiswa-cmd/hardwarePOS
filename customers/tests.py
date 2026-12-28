from decimal import Decimal as D
from datetime import date
from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.test import Client, override_settings
from django.utils import timezone

from sales import services as sales_services
from sales.models import Sale
from sales.tests import SalesCase

from . import services
from .models import CreditEntry, Customer, LoyaltyEntry, LoyaltySettings, SMSMessage


class CustomerAccountTests(SalesCase):
    def make_customer(self, **values):
        defaults = {"name": "Amina Wanjiku", "phone": "0712345678", "created_by": self.manager}
        defaults.update(values)
        customer = Customer.objects.create(**defaults)
        return customer

    def test_cashier_can_search_active_customers_without_leaking_inactive_accounts(self):
        active = self.make_customer()
        self.make_customer(name="Old account", status=Customer.INACTIVE, phone="0700000000")
        client = Client()
        client.force_login(self.cashier)
        response = client.get("/api/customers/search/?q=071234")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()["customers"]], [active.pk])

    def test_customer_can_be_selected_and_snapshot_is_kept_on_sale(self):
        customer = self.make_customer()
        sale, _ = sales_services.add_item(self.cashier, self.shift, product_id=self.product.pk)
        sales_services.set_customer(self.cashier, self.shift, customer_id=customer.pk)
        sale.refresh_from_db()
        self.assertEqual((sale.customer_id, sale.customer_name), (customer.pk, customer.name))

    def test_credit_sale_creates_ledger_debt_without_a_payment(self):
        customer = self.make_customer(credit_enabled=True, credit_limit=D("5000.00"))
        self.scan()
        sale = sales_services.checkout_credit(self.cashier, self.shift, customer.pk, due_at="2027-01-10")
        self.assertEqual(sale.status, Sale.COMPLETED)
        self.assertFalse(sale.payments.exists())
        entry = CreditEntry.objects.get(sale=sale, kind=CreditEntry.SALE)
        self.assertEqual((entry.amount, entry.due_at, customer.credit_balance),
                         (D("3500.00"), date(2027, 1, 10), D("3500.00")))
        self.assertEqual(customer.loyalty_balance, 35)

    def test_credit_limit_is_checked_before_stock_and_sale_are_committed(self):
        customer = self.make_customer(credit_enabled=True, credit_limit=D("1000.00"))
        self.scan()
        before_stock = self.stock()
        with self.assertRaises(sales_services.ApprovalNeeded):
            sales_services.checkout_credit(self.cashier, self.shift, customer.pk)
        sale = Sale.objects.get(status=Sale.OPEN)
        self.assertEqual(self.stock(), before_stock)
        self.assertFalse(CreditEntry.objects.exists())
        self.assertFalse(sale.payments.exists())

    def test_authorized_manager_can_exception_over_the_credit_limit(self):
        customer = self.make_customer(credit_enabled=True, credit_limit=D("1.00"))
        self.scan()
        sale = Sale.objects.get(status=Sale.OPEN)
        detail = {"customer_id": customer.pk, "sale_id": sale.pk, "sale_total": "3500.00",
                  "balance": "0.00", "credit_limit": "1.00"}
        token = self.approval("credit_limit_exception", f"customer-{customer.pk}", detail=detail)
        sale = sales_services.checkout_credit(self.cashier, self.shift, customer.pk, approval_token=token)
        entry = CreditEntry.objects.get(sale=sale)
        self.assertEqual(entry.authorized_by_id, self.supervisor.pk)

    def test_repayment_is_auditable_and_cannot_exceed_balance(self):
        customer = self.make_customer(credit_enabled=True, credit_limit=D("5000.00"))
        CreditEntry.objects.create(customer=customer, kind=CreditEntry.OPENING, amount=D("2000.00"),
                                   created_by=self.manager, authorized_by=self.manager)
        entry = services.record_repayment(customer_id=customer.pk, amount="500", user=self.manager,
                                          reference="RCPT-1", idempotency_key="repayment-1")
        self.assertEqual(customer.credit_balance, D("1500.00"))
        self.assertEqual(entry.amount, D("-500.00"))
        self.assertEqual(services.record_repayment(customer_id=customer.pk, amount="500", user=self.manager,
                                                   idempotency_key="repayment-1").pk, entry.pk)
        with self.assertRaisesRegex(services.CustomerError, "greater than"):
            services.record_repayment(customer_id=customer.pk, amount="1600", user=self.manager,
                                      idempotency_key="repayment-too-large")

    def test_opening_entries_and_loyalty_entries_are_immutable(self):
        customer = self.make_customer()
        entry = services.open_balance(customer_id=customer.pk, amount="400", user=self.manager,
                                      reason="Migration opening balance", idempotency_key="opening-1")
        with self.assertRaises(PermissionError):
            entry.delete()
        loyalty = LoyaltyEntry.objects.create(customer=customer, kind=LoyaltyEntry.ADJUSTMENT,
                                              points=10, idempotency_key="manual-points-1", created_by=self.manager)
        with self.assertRaises(PermissionError):
            loyalty.delete()
        self.assertEqual(customer.credit_balance, D("400.00"))

    def test_loyalty_expiry_and_redemption_consume_existing_points(self):
        customer = self.make_customer()
        LoyaltySettings.objects.create(pk=1, points_per_100_kes=2, minimum_redeem_points=10,
                                       kes_per_point=D("0.50"), expiry_months=1)
        self.scan()
        sales_services.set_customer(self.cashier, self.shift, customer_id=customer.pk)
        sale = sales_services.checkout_cash(self.cashier, self.shift, "3500")
        earn = LoyaltyEntry.objects.get(sale=sale, kind=LoyaltyEntry.EARN)
        self.assertEqual((earn.points, earn.expires_at), (70, date(2027, 1, 28)))
        redemption = services.redeem_points(customer_id=customer.pk, points=20, user=self.manager,
                                            idempotency_key="loyalty-redeem-1")
        self.assertEqual((redemption.points, customer.loyalty_balance), (-20, 50))
        with self.assertRaisesRegex(services.CustomerError, "enough"):
            services.redeem_points(customer_id=customer.pk, points=60, user=self.manager,
                                   idempotency_key="loyalty-redeem-2")

    def test_sms_requires_consent_and_is_idempotently_queued(self):
        customer = self.make_customer(phone="0712345678", sms_receipts=True)
        self.assertIsNone(services.enqueue_sms(customer, body="Receipt R-1", kind=SMSMessage.RECEIPT,
                                               idempotency_key="sms-receipt-1"))
        customer.sms_consent = True
        customer.save(update_fields=["sms_consent"])
        one = services.enqueue_sms(customer, body="Receipt R-1", kind=SMSMessage.RECEIPT,
                                   idempotency_key="sms-receipt-1")
        two = services.enqueue_sms(customer, body="Receipt R-1", kind=SMSMessage.RECEIPT,
                                   idempotency_key="sms-receipt-1")
        self.assertEqual(one.pk, two.pk)
        self.assertEqual(SMSMessage.objects.count(), 1)

    @override_settings(SMS_PROVIDER="test", SMS_API_URL="https://sms.example/messages",
                       SMS_API_KEY="secret", SMS_SENDER_ID="MareMare", SMS_TIMEOUT=2)
    @patch("requests.post")
    def test_sms_worker_tracks_provider_acceptance_and_retries_failures(self, post):
        customer = self.make_customer(phone="0712345678", sms_consent=True, sms_receipts=True)
        message = services.enqueue_sms(customer, body="Receipt R-2", kind=SMSMessage.RECEIPT,
                                       idempotency_key="sms-receipt-2")
        ok = Mock()
        ok.content = b'{"message_id":"provider-9"}'
        ok.json.return_value = {"message_id": "provider-9"}
        ok.raise_for_status.return_value = None
        post.return_value = ok
        self.assertEqual(services.process_sms_queue(), {"sent": 1, "failed": 0})
        message.refresh_from_db()
        self.assertEqual((message.status, message.provider_message_id, message.attempts),
                         (SMSMessage.SENT, "provider-9", 1))
        self.assertEqual(post.call_args.kwargs["headers"]["Idempotency-Key"], "sms-receipt-2")

        failed = services.enqueue_sms(customer, body="Receipt R-3", kind=SMSMessage.RECEIPT,
                                      idempotency_key="sms-receipt-3")
        post.side_effect = requests.ConnectionError("network down")
        result = services.process_sms_queue()
        self.assertEqual(result["failed"], 1)
        failed.refresh_from_db()
        self.assertEqual((failed.status, failed.attempts), (SMSMessage.FAILED, 1))
        self.assertIsNotNone(failed.next_attempt_at)

    def test_overdue_reminders_are_once_per_customer_per_day(self):
        customer = self.make_customer(phone="0712345678", sms_consent=True, sms_account_reminders=True,
                                      credit_enabled=True, credit_limit=D("10000"))
        CreditEntry.objects.create(customer=customer, kind=CreditEntry.OPENING, amount=D("1000"),
                                   due_at=date(2026, 12, 1), created_by=self.manager)
        # A due credit entry is what makes an account eligible for a reminder.
        CreditEntry.objects.create(customer=customer, kind=CreditEntry.SALE, amount=D("500"),
                                   due_at=date(2026, 12, 1), created_by=self.manager)
        today = date(2026, 12, 28)
        self.assertEqual(services.enqueue_overdue_reminders(today), 1)
        self.assertEqual(services.enqueue_overdue_reminders(today), 0)
        self.assertEqual(SMSMessage.objects.filter(kind=SMSMessage.REMINDER).count(), 1)
