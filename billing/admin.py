from django.contrib import admin

from .models import Entitlement, Payment, Plan, Subscription, WebhookEvent


@admin.register(Plan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ["code", "name", "price_paise", "currency", "interval", "active"]


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    readonly_fields = ["kind", "amount_paise", "currency", "status", "provider_payment_id", "created_at"]
    can_delete = False


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ["user_sub", "plan", "status", "current_period_end", "cancel_at_period_end"]
    list_filter = ["status", "plan"]
    search_fields = ["user_sub"]
    inlines = [PaymentInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ["id", "subscription", "kind", "amount_paise", "status", "provider_payment_id", "created_at"]
    list_filter = ["status", "kind"]


admin.site.register(Entitlement)
admin.site.register(WebhookEvent)
