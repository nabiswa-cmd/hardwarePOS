from core.models import AuditLog, ReceiptSettings

from .models import ReceiptPrintJob, Sale
from .tests_screen import ScreenCase, post


class TillPrintModeTests(ScreenCase):
    def setUp(self):
        super().setUp()
        settings = ReceiptSettings.load()
        settings.printer_name = "XP-Q80B"
        settings.save(update_fields=["printer_name"])
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        response = post(self.c, "/api/sales/checkout/cash/", {"tendered": "4000"}).json()
        self.sale = Sale.objects.get(pk=response["sale_id"])

    def receipt_jobs(self):
        return ReceiptPrintJob.objects.exclude(kind=ReceiptPrintJob.DRAWER)

    def test_server_printing_is_the_default_and_queues_a_job(self):
        response = self.c.get(f"/api/sales/receipt/{self.sale.pk}/").json()
        self.assertIn("print_job_id", response)
        self.assertEqual(self.receipt_jobs().count(), 1)

    def test_normal_printing_returns_lines_without_queuing(self):
        self.till1.server_printing = False
        self.till1.save(update_fields=["server_printing"])
        response = self.c.get(f"/api/sales/receipt/{self.sale.pk}/").json()
        self.assertNotIn("print_job_id", response)
        self.assertTrue(response["lines"])
        self.assertEqual(self.receipt_jobs().count(), 0)

    def test_manager_can_switch_a_till_and_it_is_audited(self):
        self.client.force_login(self.manager)
        self.client.post("/app/settings/printer/", {"form": "tills"})
        self.till1.refresh_from_db()
        self.assertFalse(self.till1.server_printing)
        self.assertEqual(ReceiptSettings.load().printer_name, "XP-Q80B")
        self.assertTrue(AuditLog.objects.filter(action="settings.till_print_mode_changed").exists())

    def test_cashier_cannot_switch_the_mode(self):
        self.client.force_login(self.cashier)
        response = self.client.post("/app/settings/printer/", {"form": "tills"})
        self.assertEqual(response.status_code, 403)
        self.till1.refresh_from_db()
        self.assertTrue(self.till1.server_printing)
