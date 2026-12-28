from django.utils import timezone

from .report_export import _safe
from .tests_screen import ScreenCase, post


class ReportExportTests(ScreenCase):
    def setUp(self):
        super().setUp()
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        post(self.c, "/api/sales/checkout/cash/", {"tendered": "4000"})
        self.url = f"/manage/sales-report/?from={timezone.localdate()}&to={timezone.localdate()}"

    def test_manager_downloads_payments_and_products(self):
        self.client.force_login(self.manager)
        response = self.client.get(self.url + "&csv=1")
        self.assertIn("attachment", response["Content-Disposition"])
        text = response.content.decode("utf-8-sig")
        self.assertIn("Cash,1,3500.00", text)
        self.assertIn("Johnnie Walker Black 750ml", text)

    def test_page_shows_the_payment_summary(self):
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(self.url), "Payments on sales")

    def test_cashier_cannot_download(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(self.url + "&csv=1").status_code, 403)

    def test_formula_like_names_are_neutralised(self):
        self.assertEqual(_safe("=1+1"), "'=1+1")
