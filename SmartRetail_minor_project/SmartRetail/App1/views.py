from decimal import Decimal
from datetime import timedelta
import hashlib

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Sum
from django.db.models.deletion import ProtectedError
from django.db.models.functions import TruncDate
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import (
    CartItemForm,
    DeviceScanSimulationForm,
    ProductForm,
    StockOrderForm,
    StoreSettingsForm,
)
from .models import (
    Alert,
    CartItem,
    InventoryMovement,
    Product,
    RetailTransaction,
    StockOrder,
    StockOrderItem,
    StoreSettings,
    Trolley,
    TransactionItem,
)
from .sales_analytics import PERIOD_LABELS, build_sales_analytics
from .sales_forecast import forecast_daily_sales
from .device_scans import verify_device_scan


PAGES = {
    "dashboard": ("Dashboard", "Overview"),
    "live-store": ("Live Store", "Live store"),
    "products": ("Products", "Catalog"),
    "inventory": ("Inventory", "Stock control"),
    "stock-orders": ("Stock Orders", "Procurement"),
    "transactions": ("Transactions", "Sales"),
    "guardian": ("Retail Guardian", "Store safety"),
    "ai-insights": ("AI Insights", "Analytics"),
    "notifications": ("Notifications", "Activity"),
    "settings": ("Settings", "Configuration"),
}


def _store_settings():
    settings, _ = StoreSettings.objects.get_or_create(
        pk=1,
        defaults={"store_name": "Smart Retail Store 01", "store_id": "STORE-01"},
    )
    return settings


def _dashboard_context(request, page):
    settings = _store_settings()
    sales_forecast = None
    sales_analytics = None
    sales_period = request.GET.get("period", "week")
    if page == "ai-insights":
        today = timezone.localdate()
        sales_analytics = build_sales_analytics(sales_period, today)
        forecast_window_start = today - timedelta(days=28)
        daily_sales = {
            row["sale_date"]: row["revenue"]
            for row in RetailTransaction.objects.filter(
                created_at__date__gte=forecast_window_start,
                created_at__date__lt=today,
            )
            .annotate(sale_date=TruncDate("created_at"))
            .values("sale_date")
            .annotate(revenue=Sum("total_amount"))
        }
        sales_forecast = forecast_daily_sales(
            [
                daily_sales.get(forecast_window_start + timedelta(days=offset), Decimal("0"))
                for offset in range(28)
            ],
            today,
        )
        if sales_forecast:
            maximum_revenue = max(day["revenue"] for day in sales_forecast["days"])
            for day in sales_forecast["days"]:
                day["bar_width"] = (
                    round(day["revenue"] / maximum_revenue * 100)
                    if maximum_revenue
                    else 0
                )
    products = Product.objects.all()
    low_products = products.filter(current_stock__gt=0, current_stock__lte=F("minimum_stock"))
    out_products = products.filter(current_stock=0)
    trolleys = Trolley.objects.annotate(
        item_count=Count("cart_items"),
        cart_total=Sum(F("cart_items__quantity") * F("cart_items__product__price")),
    )
    selected_trolley = None
    requested_trolley = request.GET.get("trolley")
    if requested_trolley:
        selected_trolley = trolleys.filter(pk=requested_trolley).first()
    if selected_trolley is None:
        selected_trolley = trolleys.filter(status=Trolley.Status.SHOPPING).first()
    if selected_trolley is None:
        selected_trolley = trolleys.first()

    product_query = request.GET.get("q", "").strip()
    product_list = products
    if product_query:
        product_list = product_list.filter(
            name__icontains=product_query
        ) | products.filter(
            category__icontains=product_query
        ) | products.filter(
            rfid_tag__icontains=product_query
        )

    orders = StockOrder.objects.select_related().prefetch_related("items__product")
    transactions = RetailTransaction.objects.select_related("trolley").prefetch_related("items")
    all_alerts = Alert.objects.select_related("trolley", "product")
    active_alerts = all_alerts.exclude(status="resolved")
    movements = InventoryMovement.objects.select_related("product")
    cart_items = (
        selected_trolley.cart_items.select_related("product").all()
        if selected_trolley
        else CartItem.objects.none()
    )
    revenue = RetailTransaction.objects.aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
    today_revenue = RetailTransaction.objects.filter(
        created_at__date=timezone.localdate()
    ).aggregate(total=Sum("total_amount"))["total"] or Decimal("0")
    open_orders = orders.exclude(status=StockOrder.Status.RECEIVED)
    resolved_alert_count = all_alerts.filter(status="resolved").count()
    units_received = sum(
        item.quantity_received
        for order in orders
        for item in order.items.all()
    )

    notifications = []
    for alert in active_alerts[:6]:
        notifications.append(
            {
                "title": alert.get_type_display() if hasattr(alert, "get_type_display") else alert.type.replace("_", " ").title(),
                "detail": "{} · {}".format(
                    alert.trolley.trolley_number if alert.trolley else "Store alert",
                    alert.product.name if alert.product else (alert.actual_value or "Needs review"),
                ),
                "date": alert.created_at,
                "kind": "red",
            }
        )
    if settings.low_stock_alerts:
        for product in low_products.order_by("current_stock")[:4]:
            notifications.append(
                {
                    "title": "Low stock: {}".format(product.name),
                    "detail": "{} remaining · minimum {}".format(product.current_stock, product.minimum_stock),
                    "date": product.updated_at,
                    "kind": "amber",
                }
            )
        for product in out_products[:4]:
            notifications.append(
                {
                    "title": "Out of stock: {}".format(product.name),
                    "detail": "Replenishment required",
                    "date": product.updated_at,
                    "kind": "red",
                }
            )
    for order in orders.exclude(status=StockOrder.Status.RECEIVED)[:4]:
        notifications.append(
            {
                "title": "Stock order pending",
                "detail": "{} · {}".format(order.supplier, order.get_status_display()),
                "date": order.created_at,
                "kind": "blue",
            }
        )
    notification_signature = hashlib.sha256(
        "\n".join(
            "{}|{}|{}".format(
                item["title"],
                item["detail"],
                item["date"].isoformat() if item["date"] else "",
            )
            for item in notifications
        ).encode("utf-8")
    ).hexdigest()

    editing_product = None
    edit_id = request.GET.get("edit")
    if page == "products" and edit_id:
        try:
            editing_product = Product.objects.filter(pk=edit_id).first()
        except (ValidationError, ValueError):
            editing_product = None

    context = {
        "page": page,
        "page_title": PAGES[page][0],
        "page_eyebrow": PAGES[page][1],
        "pages": PAGES,
        "settings": settings,
        "currency_symbol": {"INR": "₹", "USD": "$", "EUR": "€"}.get(settings.currency, settings.currency + " "),
        "products": products,
        "product_list": product_list,
        "product_query": product_query,
        "low_products": low_products,
        "out_products": out_products,
        "trolleys": trolleys,
        "selected_trolley": selected_trolley,
        "cart_items": cart_items,
        "orders": orders,
        "transactions": transactions,
        "alerts": all_alerts,
        "active_alerts": active_alerts,
        "movements": movements,
        "revenue": revenue,
        "sales_forecast": sales_forecast,
        "sales_analytics": sales_analytics,
        "sales_period_options": PERIOD_LABELS,
        "payment_methods": [
            (value, label)
            for value, label in RetailTransaction.PaymentMethod.choices
            if value != RetailTransaction.PaymentMethod.UNKNOWN
        ],
        "today_revenue": today_revenue,
        "active_trolley_count": Trolley.objects.filter(status=Trolley.Status.SHOPPING).count(),
        "product_form": ProductForm(instance=editing_product)
        if editing_product
        else ProductForm(initial={"minimum_stock": settings.default_minimum_stock}),
        "editing_product": editing_product,
        "stock_order_form": StockOrderForm(),
        "cart_item_form": CartItemForm(),
        "device_simulator_form": DeviceScanSimulationForm(),
        "settings_form": StoreSettingsForm(instance=settings),
        "notifications": notifications,
        "notifications_unread": bool(notifications)
        and request.session.get("notification_signature") != notification_signature,
        "notification_signature": notification_signature,
        "notification_count": len(notifications),
        "recent_transactions": transactions[:6],
        "total_skus": products.count(),
        "healthy_count": products.filter(current_stock__gt=F("minimum_stock")).count(),
        "open_order_count": open_orders.count(),
        "units_received": units_received,
        "resolved_alert_count": resolved_alert_count,
    }

    for order in orders:
        order.total_ordered = sum(item.quantity_ordered for item in order.items.all())
        order.total_received = sum(item.quantity_received for item in order.items.all())
    return context


def store_admin_login(request):
    if request.user.is_authenticated:
        return redirect("home")

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_active and user.is_staff:
            login(request, user)
            next_url = request.POST.get("next", "")
            if next_url.startswith("/") and not next_url.startswith("//"):
                return redirect(next_url)
            return redirect("home")
        return render(
            request,
            "App1/admin_login.html",
            {
                "error": "Invalid username or password.",
                "username": username,
                "next": request.POST.get("next", ""),
            },
        )

    return render(
        request,
        "App1/admin_login.html",
        {"next": request.GET.get("next", "")},
    )


@require_POST
@login_required(login_url="store-admin-login")
def store_admin_logout(request):
    logout(request)
    return redirect("store-admin-login")


@login_required(login_url="store-admin-login")
def home(request):
    page = request.GET.get("page", "dashboard")
    if page not in PAGES:
        page = "dashboard"
    return render(request, "App1/dashboard.html", _dashboard_context(request, page))


def _form_error_message(form):
    errors = [str(error) for values in form.errors.values() for error in values]
    return "; ".join(errors) or "Please check the submitted information."


@require_POST
@login_required(login_url="store-admin-login")
def product_create(request):
    form = ProductForm(request.POST)
    if form.is_valid():
        try:
            form.save()
        except IntegrityError:
            messages.error(request, "That RFID tag is already assigned to another product.")
        else:
            messages.success(request, "Product added to the catalog.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("{}#product-form".format("/?page=products"))


@require_POST
@login_required(login_url="store-admin-login")
def product_update(request, product_id):
    product = get_object_or_404(Product, pk=product_id)
    form = ProductForm(request.POST, instance=product)
    if form.is_valid():
        try:
            form.save()
        except IntegrityError:
            messages.error(request, "That RFID tag is already assigned to another product.")
        else:
            messages.success(request, "Product details updated.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("/?page=products")


@require_POST
@login_required(login_url="store-admin-login")
def product_delete(request, product_id):
    product = get_object_or_404(Product, pk=product_id)
    try:
        product.delete()
    except ProtectedError:
        messages.error(request, "This product has recorded stock or sales history and cannot be removed.")
    else:
        messages.success(request, "Product removed.")
    return redirect("/?page=products")


@require_POST
@login_required(login_url="store-admin-login")
def stock_order_create(request):
    form = StockOrderForm(request.POST)
    if not form.is_valid():
        messages.error(request, _form_error_message(form))
        return redirect("/?page=stock-orders#new-order")

    with transaction.atomic():
        product = form.cleaned_data["product"]
        order = StockOrder.objects.create(
            supplier=form.cleaned_data["supplier"],
            expected_date=form.cleaned_data.get("expected_date"),
        )
        StockOrderItem.objects.create(
            order=order,
            product=product,
            quantity_ordered=form.cleaned_data["quantity"],
            purchase_price=form.cleaned_data.get("purchase_price") or product.purchase_price,
        )
    messages.success(request, "Purchase order created.")
    return redirect("/?page=stock-orders")


@require_POST
@login_required(login_url="store-admin-login")
def receive_stock(request, order_id):
    try:
        received_now = int(request.POST.get("quantity_received", ""))
    except (TypeError, ValueError):
        messages.error(request, "Enter a valid received quantity.")
        return redirect("/?page=stock-orders")
    if received_now < 1:
        messages.error(request, "Received quantity must be at least one.")
        return redirect("/?page=stock-orders")

    with transaction.atomic():
        order = get_object_or_404(StockOrder.objects.select_for_update(), pk=order_id)
        order_items = list(
            StockOrderItem.objects.select_for_update()
            .filter(order=order)
            .select_related("product")
        )
        requested_item = request.POST.get("item_id")
        if requested_item:
            order_item = next((item for item in order_items if str(item.pk) == requested_item), None)
        elif len(order_items) == 1:
            order_item = order_items[0]
        else:
            order_item = None
        if order_item is None:
            messages.error(request, "Select a valid product line from this order.")
            return redirect("/?page=stock-orders")
        remaining = order_item.quantity_remaining
        if received_now > remaining:
            messages.error(request, "Only {} units remain on this order.".format(remaining))
            return redirect("/?page=stock-orders")

        product = Product.objects.select_for_update().get(pk=order_item.product_id)
        order_item.quantity_received += received_now
        order_item.save(update_fields=["quantity_received"])
        product.current_stock += received_now
        product.save(update_fields=["current_stock", "updated_at"])
        InventoryMovement.objects.create(
            product=product,
            type=InventoryMovement.MovementType.PURCHASE,
            quantity=received_now,
            reference_id=str(order.id),
        )
        remaining_items = StockOrderItem.objects.filter(
            order=order, quantity_received__lt=F("quantity_ordered")
        )
        if not remaining_items.exists():
            order.status = StockOrder.Status.RECEIVED
        elif StockOrderItem.objects.filter(order=order, quantity_received__gt=0).exists():
            order.status = StockOrder.Status.PARTIALLY_RECEIVED
        else:
            order.status = StockOrder.Status.PENDING
        order.save(update_fields=["status", "updated_at"])
    messages.success(request, "{} units of {} added to inventory.".format(received_now, product.name))
    return redirect("/?page=stock-orders")


@require_POST
@login_required(login_url="store-admin-login")
def add_cart_item(request):
    form = CartItemForm(request.POST)
    if not form.is_valid():
        messages.error(request, _form_error_message(form))
        return redirect("/?page=live-store")
    trolley = form.cleaned_data["trolley"]
    product = form.cleaned_data["product"]
    quantity = form.cleaned_data["quantity"]
    if product.current_stock < quantity:
        messages.error(request, "{} does not have enough stock.".format(product.name))
        return redirect("/?page=live-store&trolley={}".format(trolley.pk))

    CartItem.objects.create(trolley=trolley, product=product, quantity=quantity)
    if trolley.status == Trolley.Status.AVAILABLE:
        trolley.status = Trolley.Status.SHOPPING
        trolley.save(update_fields=["status", "updated_at"])
    messages.success(request, "{} added to {}.".format(product.name, trolley.trolley_number))
    return redirect("/?page=live-store&trolley={}".format(trolley.pk))


@require_POST
@login_required(login_url="store-admin-login")
def checkout(request, trolley_id):
    payment_method = request.POST.get(
        "payment_method",
        RetailTransaction.PaymentMethod.UNKNOWN,
    )
    supported_methods = {
        value
        for value, _ in RetailTransaction.PaymentMethod.choices
        if value != RetailTransaction.PaymentMethod.UNKNOWN
    }
    if payment_method != RetailTransaction.PaymentMethod.UNKNOWN and payment_method not in supported_methods:
        messages.error(request, "Select a valid payment method.")
        return redirect("/?page=live-store&trolley={}".format(trolley_id))

    with transaction.atomic():
        trolley = get_object_or_404(Trolley.objects.select_for_update(), pk=trolley_id)
        cart_items = list(
            CartItem.objects.select_for_update()
            .filter(trolley=trolley)
            .select_related("product")
        )
        if not cart_items:
            messages.error(request, "This trolley has no items to check out.")
            return redirect("/?page=live-store&trolley={}".format(trolley.pk))

        total = Decimal("0.00")
        for item in cart_items:
            product = Product.objects.select_for_update().get(pk=item.product_id)
            if product.current_stock < item.quantity:
                messages.error(request, "{} does not have enough stock to complete checkout.".format(product.name))
                return redirect("/?page=live-store&trolley={}".format(trolley.pk))
            total += product.price * item.quantity

        sale = RetailTransaction.objects.create(
            trolley=trolley,
            total_amount=total,
            payment_status="paid",
            payment_method=payment_method,
        )
        for item in cart_items:
            product = Product.objects.select_for_update().get(pk=item.product_id)
            product.current_stock -= item.quantity
            product.save(update_fields=["current_stock", "updated_at"])
            TransactionItem.objects.create(
                transaction=sale,
                product=product,
                quantity=item.quantity,
                unit_price=product.price,
                total_price=product.price * item.quantity,
            )
            InventoryMovement.objects.create(
                product=product,
                type=InventoryMovement.MovementType.SALE,
                quantity=item.quantity,
                reference_id=str(sale.id),
            )
        CartItem.objects.filter(pk__in=[item.pk for item in cart_items]).delete()
        trolley.status = (
            Trolley.Status.AVAILABLE
            if _store_settings().auto_reset_trolley
            else Trolley.Status.CHECKOUT
        )
        trolley.save(update_fields=["status", "updated_at"])

    messages.success(request, "Checkout complete. Total: {}{:.2f}".format(_currency_symbol(_store_settings().currency), total))
    return redirect("/?page=transactions")


def _currency_symbol(currency):
    return {"INR": "₹", "USD": "$", "EUR": "€"}.get(currency, currency + " ")


@require_POST
@login_required(login_url="store-admin-login")
def alert_resolve(request, alert_id):
    alert = get_object_or_404(Alert, pk=alert_id)
    alert.status = "resolved"
    alert.resolved_at = timezone.now()
    alert.save(update_fields=["status", "resolved_at"])
    messages.success(request, "Alert marked as resolved.")
    return redirect("/?page=guardian")


@require_POST
@login_required(login_url="store-admin-login")
def notifications_mark_read(request):
    context = _dashboard_context(request, "notifications")
    request.session["notification_signature"] = context["notification_signature"]
    messages.success(request, "Notifications marked as read.")
    return redirect("/?page=notifications")


@require_POST
@login_required(login_url="store-admin-login")
def settings_save(request):
    settings = _store_settings()
    form = StoreSettingsForm(request.POST, instance=settings)
    if form.is_valid():
        form.save()
        messages.success(request, "Store settings saved.")
    else:
        messages.error(request, _form_error_message(form))
    return redirect("/?page=settings")


@require_POST
@login_required(login_url="store-admin-login")
def device_simulator_scan(request):
    form = DeviceScanSimulationForm(request.POST)
    if not form.is_valid():
        messages.error(request, _form_error_message(form))
        return redirect("/?page=settings")

    try:
        result = verify_device_scan(
            trolley=form.cleaned_data["trolley"],
            product=form.cleaned_data["product"],
            quantity=form.cleaned_data["quantity"],
            actual_weight=form.cleaned_data["actual_weight"],
        )
    except ValidationError as error:
        messages.error(request, "; ".join(error.messages))
    else:
        product = form.cleaned_data["product"]
        trolley = form.cleaned_data["trolley"]
        if result["verified"]:
            messages.success(
                request,
                "Demo scan verified: {} added to {}.".format(product.name, trolley.trolley_number),
            )
        else:
            messages.error(
                request,
                "Demo scan flagged: weight mismatch for {}. Guardian alert created.".format(product.name),
            )
    return redirect("/?page=settings")
