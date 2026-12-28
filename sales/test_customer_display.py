from .tests_screen import ScreenCase


class CustomerDisplayPageTests(ScreenCase):
    def test_cashier_on_a_till_sees_the_display(self):
        response = self.c.get("/pos/display/")
        self.assertContains(response, 'data-till="1"')

    def test_signed_out_visitor_is_redirected(self):
        self.assertEqual(self.client_class().get("/pos/display/").status_code, 302)
