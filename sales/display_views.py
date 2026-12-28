from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from core.models import ShopSettings


@require_GET
def customer_display(request):
    """The customer-facing screen. It holds no data: the sales screen on the same till sends it the cart."""
    till_number = request.session.get("pos_till")
    if not request.user.is_authenticated or not request.user.can("sales.make") or not till_number:
        return redirect("/app/pos/")
    response = render(request, "sales/customer_display.html", {
        "shop_name": ShopSettings.load().shop_name, "till_number": till_number})
    response["Cache-Control"] = "no-store"
    return response
