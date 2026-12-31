from django.test import Client

from catalog.tests import CatalogCase

from . import stocktake_services


class StocktakeEndpointTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.manager)

    def test_start_count_navigation_route_opens_and_creates_a_session(self):
        page = self.client.get("/manage/stocktaking/new/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Start a stocktake")

        response = self.client.post("/manage/stocktaking/new/", {"name": "Shelf count"})

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/manage/stocktaking/1/")

    def test_variance_route_lists_count_differences(self):
        session = stocktake_services.create_session(self.manager, name="Shelf count")
        count = session.counts.get(product=self.product)
        stocktake_services.submit_count(count_id=count.pk, user=self.cashier, quantity=count.snapshot_qty + 3)

        response = self.client.get("/manage/stocktaking/variances/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Stocktake variances")
        self.assertContains(response, self.product.name)
        self.assertContains(response, "+3")
        self.assertEqual(response.context["summary"]["count"], 1)
