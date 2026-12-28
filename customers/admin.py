from django.contrib import admin

from .models import CreditEntry, Customer, LoyaltyEntry, LoyaltySettings, SMSMessage, SMSMessageTemplate


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "phone", "customer_type", "status", "credit_enabled", "credit_limit", "registered_at")
    list_filter = ("status", "customer_type", "credit_enabled")
    search_fields = ("name", "phone", "email", "reference")
    readonly_fields = ("registered_at", "updated_at")


@admin.register(CreditEntry)
class CreditEntryAdmin(admin.ModelAdmin):
    list_display = ("customer", "kind", "amount", "due_at", "reference", "created_at")
    list_filter = ("kind", "due_at")
    search_fields = ("customer__name", "reference", "idempotency_key")
    readonly_fields = tuple(field.name for field in CreditEntry._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoyaltyEntry)
class LoyaltyEntryAdmin(admin.ModelAdmin):
    list_display = ("customer", "kind", "points", "sale", "created_at")
    search_fields = ("customer__name", "idempotency_key")
    readonly_fields = tuple(field.name for field in LoyaltyEntry._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(LoyaltySettings)
class LoyaltySettingsAdmin(admin.ModelAdmin):
    list_display = ("points_per_100_kes", "kes_per_point", "minimum_redeem_points", "expiry_months")


@admin.register(SMSMessage)
class SMSMessageAdmin(admin.ModelAdmin):
    list_display = ("created_at", "customer", "phone", "kind", "status", "attempts", "provider_message_id")
    list_filter = ("status", "kind", "created_at")
    search_fields = ("customer__name", "phone", "idempotency_key", "provider_message_id")
    readonly_fields = tuple(field.name for field in SMSMessage._meta.fields)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SMSMessageTemplate)
class SMSMessageTemplateAdmin(admin.ModelAdmin):
    list_display = ("kind", "active")
