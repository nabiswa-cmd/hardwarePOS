from django.urls import path

from . import views

urlpatterns = [
    path("search/", views.search, name="customer-search"),
    path("", views.create, name="customer-create"),
    path("<int:customer_id>/repay/", views.repayment, name="customer-repayment"),
    path("<int:customer_id>/statement/", views.account_statement, name="customer-statement"),
]
