import uuid

from django.conf import settings
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import Http404, HttpRequest, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import services
from .auth import TokenClaims
from .models import Plan, Subscription


class PlansView(APIView):
    permission_classes = [permissions.AllowAny]
    authentication_classes = []

    def get(self, request):
        plans = Plan.objects.filter(active=True).order_by("price_paise")
        return Response(
            [
                {"code": p.code, "name": p.name, "price_paise": p.price_paise, "currency": p.currency, "interval": p.interval}
                for p in plans
            ]
        )


class CheckoutView(APIView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "checkout"

    def post(self, request):
        key = request.headers.get("Idempotency-Key", "").strip()
        if not key or len(key) > 100:
            return Response({"detail": "Send an Idempotency-Key header (a UUID per checkout attempt)"}, status=400)
        plan = request.data.get("plan")
        if not isinstance(plan, str):
            return Response({"detail": "plan is required"}, status=400)
        result = services.checkout(request.user.username, plan, key)
        return Response(result.body, status=result.status)


class MySubscriptionView(APIView):
    def get(self, request):
        sub = Subscription.objects.select_related("plan").filter(user_sub=request.user.username).order_by("-created_at").first()
        if sub is None:
            return Response({"detail": "No subscription"}, status=404)
        return Response(services.subscription_view(sub))


class CancelView(APIView):
    def post(self, request):
        result = services.cancel(request.user.username)
        return Response(result.body, status=result.status)


class CanReadEntitlements(permissions.BasePermission):
    """A reader may see their own entitlement; services need the entitlements-reader role."""

    def has_permission(self, request, view):
        token = request.auth if isinstance(request.auth, TokenClaims) else None
        if token and "entitlements-reader" in token.roles:
            return True
        return request.user.is_authenticated and request.user.username == view.kwargs["user_sub"]


class EntitlementView(APIView):
    permission_classes = [CanReadEntitlements]

    def get(self, request, user_sub: str):
        return Response(services.entitlement_for(user_sub))


@csrf_exempt  # the provider can't send a CSRF token; the signature proves who sent it
@require_POST
def payment_webhook(request: HttpRequest):
    # Verify against the raw bytes: re-serialised JSON would not match the signature.
    result = services.handle_webhook(request.body, request.headers.get("Paywall-Signature"))
    return JsonResponse(result.body, status=result.status)


def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except Exception:
        return JsonResponse({"status": "down"}, status=503)
    return JsonResponse({"status": "ok"})


def live(request):
    return JsonResponse({"status": "ok"})


# ---------- account pages (browser sign-in through Keycloak) ----------


@login_required
def account(request):
    sub = Subscription.objects.select_related("plan").filter(user_sub=request.user.username).order_by("-created_at").first()
    return render(
        request,
        "billing/account.html",
        {
            "subscription": sub,
            "entitlement": services.entitlement_for(request.user.username),
            "plans": Plan.objects.filter(active=True).order_by("price_paise"),
            # A fresh key per page view: a double-clicked Subscribe button sends the
            # same key twice, and the second click changes nothing.
            "idempotency_key": uuid.uuid4(),
            "demo_mode": settings.DEMO_MODE,
        },
    )


@login_required
@require_POST
def subscribe(request):
    services.checkout(request.user.username, request.POST.get("plan", ""), request.POST.get("idempotency_key", ""))
    return redirect("account")


@login_required
@require_POST
def cancel_subscription(request):
    services.cancel(request.user.username)
    return redirect("account")


# ---------- demo sign-in (DEMO_MODE only) ----------


def demo_start(request):
    """One click makes a throwaway reader account and signs it in. No Keycloak needed."""
    if not settings.DEMO_MODE:
        raise Http404
    if request.method == "POST":
        user = get_user_model().objects.create_user(username=f"demo-{uuid.uuid4().hex[:12]}", first_name="Demo reader")
        user.set_unusable_password()
        user.save(update_fields=["password"])
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("account")
    return render(request, "billing/demo.html")


@require_POST
def demo_logout(request):
    if not settings.DEMO_MODE:
        raise Http404
    logout(request)
    return redirect("demo")
