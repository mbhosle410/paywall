from django.urls import path

from . import views

urlpatterns = [
    path("", views.account, name="account"),
    path("subscribe", views.subscribe, name="subscribe"),
    path("cancel", views.cancel_subscription, name="cancel"),
    path("api/plans", views.PlansView.as_view()),
    path("api/checkout", views.CheckoutView.as_view()),
    path("api/subscription", views.MySubscriptionView.as_view()),
    path("api/subscription/cancel", views.CancelView.as_view()),
    path("api/entitlements/<str:user_sub>", views.EntitlementView.as_view()),
    path("webhooks/payments", views.payment_webhook),
    path("health", views.health),
    path("health/live", views.live),
    path("demo/", views.demo_start, name="demo"),
    path("demo/logout", views.demo_logout, name="demo_logout"),
]
