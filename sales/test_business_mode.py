from decimal import Decimal as D

from catalog.models import SellingUnit
from core.models import ShopSettings

from .tests_screen import ScreenCase, post


class BusinessModePosTests(ScreenCase):
    def test_partial_liquid_api_is_disabled_by_default_but_whole_items_work(self):
        shop = ShopSettings.load()
        self.assertEqual(shop.business_type, ShopSettings.BUSINESS_WINES)
        self.assertFalse(shop.partial_liquid_selling_enabled)
        unit = SellingUnit.objects.create(
            product=self.product, name="Measure", volume_ml=D("30"), selling_price=D("100"),
        )

        blocked = post(self.c, "/api/sales/cart/add/", {"selling_unit_id": unit.pk, "quantity": 1})
        self.assertEqual(blocked.status_code, 400)
        self.assertFalse(blocked.json()["ok"])

        whole = post(self.c, "/api/sales/cart/add/", {"product_id": self.product.pk, "quantity": 2})
        self.assertTrue(whole.json()["ok"], whole.json())
        self.assertEqual(whole.json()["cart"]["items"][0]["quantity"], 2)

    def test_pos_config_exposes_the_selected_business_mode(self):
        shop = ShopSettings.load()
        shop.business_type = ShopSettings.BUSINESS_HARDWARE
        shop.save(update_fields=["business_type"])

        response = self.c.get("/api/sales/config/")

        self.assertEqual(response.json()["business_type"], ShopSettings.BUSINESS_HARDWARE)
        self.assertFalse(response.json()["partial_liquid_selling_enabled"])
