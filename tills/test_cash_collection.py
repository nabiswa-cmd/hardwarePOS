from decimal import Decimal as D

from django.test import Client

from core.models import AuditLog
from sales.tests import SalesCase

from . import cash_collection, cashup
from .cashup_rules import CashupError
from .models import CashCollection, CashUp


class CashCollectionTests(SalesCase):
    def test_supervisor_collection_reduces_live_drawer_and_has_a_receipt(self):
        collection = cash_collection.collect_cash(self.supervisor, self.shift.pk, "1200.00", "Safe drop")

        self.assertEqual((collection.amount, cashup.snapshot(self.shift)["expected_cash"]),
                         (D("1200.00"), D("3800.00")))
        self.assertTrue(AuditLog.objects.filter(action="cash_drawer.collected", object_ref=str(collection.pk)).exists())
        client = Client()
        client.force_login(self.manager)
        receipt = client.get(f"/manage/cash-collections/{collection.pk}/receipt/")
        self.assertContains(receipt, collection.receipt_number)
        self.assertContains(receipt, "KES 1200.00")

    def test_collection_cannot_exceed_drawer_or_be_recorded_by_cashier(self):
        with self.assertRaisesMessage(cash_collection.CashCollectionError, "collect no more than"):
            cash_collection.collect_cash(self.supervisor, self.shift.pk, "5001", "Too much")
        with self.assertRaises(PermissionError):
            cash_collection.collect_cash(self.cashier, self.shift.pk, "100", "No supervisor")
        self.assertEqual(CashCollection.objects.count(), 0)

    def test_cashup_saves_collections_and_uses_them_in_expected_cash(self):
        cash_collection.collect_cash(self.supervisor, self.shift.pk, "1000", "Safe drop")

        saved, _warnings = cashup.close_shift(self.supervisor, self.shift.pk, {"1000": "4"})

        self.assertEqual((saved.cash_collected, saved.expected_cash, saved.counted_cash),
                         (D("1000.00"), D("4000.00"), D("4000.00")))
        self.assertEqual(CashUp.objects.get(pk=saved.pk).cash_collected, D("1000.00"))

    def test_open_cashup_report_shows_live_expected_and_collected_cash(self):
        cash_collection.collect_cash(self.supervisor, self.shift.pk, "300", "Safe drop")
        client = Client()
        client.force_login(self.manager)

        response = client.get("/manage/cashups/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "KES 4700.00")
        self.assertContains(response, "KES 300.00")
