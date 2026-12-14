import json
from decimal import Decimal, InvalidOperation

from django.db import IntegrityError
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .forms import ProductForm
from .models import (
    Alert,
    CartItem,
    Product,
    RetailTransaction,
    StockOrder,
    Trolley,
)
from .device_scans import verify_device_scan


def _json_body(request):
    try:
        payload = json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return None, JsonResponse({"error": "Request body must be a JSON object."}, status=400)
    return payload, None


def _product_data(product):
    return {
        "id": str(product.pk),
        "name": product.name,
        "category": product.category,
        "rfid_tag": product.rfid_tag,
        "price": str(product.price),
        "purchase_price": str(product.purchase_price),
        "unit_weight": str(product.unit_weight) if product.unit_weight is not None else None,
        "current_stock": product.current_stock,
        "minimum_stock": product.minimum_stock,
        "supplier": product.supplier,
    }


@require_http_methods(["GET"])
def health(request):
    return JsonResponse({"status": "healthy", "service": "django"})


@require_http_methods(["GET"])
def system_status(request):
    connection.ensure_connection()
    return JsonResponse({"django": "online", "database": "online", "mqtt": "not_configured"})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def products_api(request):
    if request.method == "GET":
        return JsonResponse({"products": [_product_data(item) for item in Product.objects.all()]})
    payload, error = _json_body(request)
    if error:
        return error
    form = ProductForm(payload)
    if not form.is_valid():
        return JsonResponse({"error": form.errors.get_json_data()}, status=400)
    try:
        product = form.save()
    except IntegrityError:
        return JsonResponse({"error": "That RFID tag is already assigned."}, status=409)
    return JsonResponse({"product": _product_data(product)}, status=201)


@require_http_methods(["GET"])
def product_by_rfid_api(request, rfid_tag):
    product = Product.objects.filter(rfid_tag=rfid_tag).first()
    if product is None:
        return JsonResponse({"error": "No product matches this RFID tag."}, status=404)
    return JsonResponse({"product": _product_data(product)})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def trolleys_api(request):
    if request.method == "POST":
        payload, error = _json_body(request)
        if error:
            return error
        trolley_number = str(payload.get("trolley_number", "")).strip()
        if not trolley_number:
            return JsonResponse({"error": "Trolley number is required."}, status=400)
        status = payload.get("status", Trolley.Status.AVAILABLE)
        if status not in {choice[0] for choice in Trolley.Status.choices}:
            return JsonResponse({"error": "Unsupported trolley status."}, status=400)
        try:
            trolley = Trolley.objects.create(
                trolley_number=trolley_number,
                status=status,
                firmware_version=payload.get("firmware_version", ""),
            )
        except IntegrityError:
            return JsonResponse({"error": "That trolley number is already registered."}, status=409)
        return JsonResponse(
            {"id": str(trolley.pk), "trolley_number": trolley.trolley_number, "status": trolley.status},
            status=201,
        )

    result = []
    for trolley in Trolley.objects.all():
        items = list(trolley.cart_items.select_related("product"))
        result.append(
            {
                "id": str(trolley.pk),
                "trolley_number": trolley.trolley_number,
                "status": trolley.status,
                "firmware_version": trolley.firmware_version,
                "cart_items": [
                    {
                        "id": str(item.pk),
                        "product_id": str(item.product_id),
                        "product": _product_data(item.product),
                        "quantity": item.quantity,
                        "verified": item.verified,
                    }
                    for item in items
                ],
            }
        )
    return JsonResponse({"trolleys": result})


@csrf_exempt
@require_http_methods(["GET", "POST"])
def cart_item_create_api(request):
    if request.method == "GET":
        items = CartItem.objects.select_related("trolley", "product")
        trolley_id = request.GET.get("trolley_id")
        if trolley_id:
            items = items.filter(trolley_id=trolley_id)
        return JsonResponse(
            [
                {
                    "id": str(item.pk),
                    "trolley_id": str(item.trolley_id),
                    "trolley_number": item.trolley.trolley_number,
                    "product_id": str(item.product_id),
                    "product": _product_data(item.product),
                    "quantity": item.quantity,
                    "expected_weight": str(item.expected_weight) if item.expected_weight is not None else None,
                    "actual_weight": str(item.actual_weight) if item.actual_weight is not None else None,
                    "verified": item.verified,
                }
                for item in items
            ],
            safe=False,
        )

    payload, error = _json_body(request)
    if error:
        return error
    trolley_id = payload.get("trolley_id")
    product_id = payload.get("product_id")
    try:
        quantity = int(payload.get("quantity", 1))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Quantity must be a positive integer."}, status=400)
    if quantity < 1:
        return JsonResponse({"error": "Quantity must be a positive integer."}, status=400)
    trolley = Trolley.objects.filter(pk=trolley_id).first()
    product = Product.objects.filter(pk=product_id).first()
    if trolley is None or product is None:
        return JsonResponse({"error": "A valid trolley and product are required."}, status=404)
    if product.current_stock < quantity:
        return JsonResponse({"error": "Insufficient product stock."}, status=409)
    item = CartItem.objects.create(
        trolley=trolley,
        product=product,
        quantity=quantity,
        verified=payload.get("verified") is True,
    )
    if trolley.status == Trolley.Status.AVAILABLE:
        trolley.status = Trolley.Status.SHOPPING
        trolley.save(update_fields=["status", "updated_at"])
    return JsonResponse(
        {"id": str(item.pk), "trolley_id": str(trolley.pk), "product": _product_data(product), "quantity": item.quantity},
        status=201,
    )


@csrf_exempt
@require_http_methods(["DELETE"])
def cart_item_delete_api(request, item_id):
    item = get_object_or_404(CartItem, pk=item_id)
    item.delete()
    return JsonResponse({"deleted": True})


@csrf_exempt
@require_http_methods(["POST"])
def verify_cart_item_api(request):
    payload, error = _json_body(request)
    if error:
        return error
    trolley_id = payload.get("trolley_id")
    trolley_number = payload.get("trolley_number")
    trolley = Trolley.objects.filter(pk=trolley_id).first() if trolley_id else Trolley.objects.filter(trolley_number=trolley_number).first()
    product = Product.objects.filter(pk=payload.get("product_id")).first()
    if trolley is None or product is None:
        return JsonResponse({"error": "A valid trolley and product are required."}, status=404)
    if product.unit_weight is None or product.unit_weight <= 0:
        return JsonResponse({"error": "Product unit weight must be greater than zero."}, status=400)
    try:
        quantity = int(payload.get("quantity", 1))
        actual_weight = Decimal(str(payload["actual_weight"]))
    except (KeyError, TypeError, ValueError, InvalidOperation):
        return JsonResponse({"error": "Quantity and actual_weight must be valid numbers."}, status=400)
    if quantity < 1 or actual_weight < 0:
        return JsonResponse({"error": "Quantity must be positive and actual weight cannot be negative."}, status=400)

    result = verify_device_scan(trolley, product, quantity, actual_weight)
    if result["verified"]:
        return JsonResponse(
            {
                "status": "verified",
                "verified": True,
                "cart_item_id": result["cart_item_id"],
                "product": _product_data(product),
                "expected_weight": str(result["expected_weight"]),
                "actual_weight": str(result["actual_weight"]),
                "difference_percent": result["difference_percent"],
            }
        )

    return JsonResponse(
        {
            "status": "mismatch",
            "verified": False,
            "alert_id": result["alert_id"],
            "expected_weight": str(result["expected_weight"]),
            "actual_weight": str(result["actual_weight"]),
            "difference_percent": result["difference_percent"],
        },
        status=409,
    )


@require_http_methods(["GET"])
def transactions_api(request):
    payload = []
    for sale in RetailTransaction.objects.select_related("trolley").prefetch_related("items"):
        payload.append(
            {
                "id": str(sale.pk),
                "trolley_number": sale.trolley.trolley_number,
                "items": sum(item.quantity for item in sale.items.all()),
                "total_amount": str(sale.total_amount),
                "payment_status": sale.payment_status,
                "payment_method": sale.payment_method,
                "created_at": sale.created_at.isoformat(),
            }
        )
    return JsonResponse(payload, safe=False)


@require_http_methods(["GET"])
def stock_orders_api(request):
    payload = []
    for order in StockOrder.objects.prefetch_related("items__product"):
        payload.append(
            {
                "id": str(order.pk),
                "supplier": order.supplier,
                "order_date": order.order_date.isoformat() if order.order_date else None,
                "expected_date": order.expected_date.isoformat() if order.expected_date else None,
                "status": order.status,
                "items": [
                    {
                        "product_id": str(item.product_id),
                        "product_name": item.product.name,
                        "quantity_ordered": item.quantity_ordered,
                        "quantity_received": item.quantity_received,
                    }
                    for item in order.items.all()
                ],
            }
        )
    return JsonResponse(payload, safe=False)


@csrf_exempt
@require_http_methods(["POST"])
def trolley_status_api(request, trolley_id):
    payload, error = _json_body(request)
    if error:
        return error
    trolley = get_object_or_404(Trolley, pk=trolley_id)
    status = payload.get("status")
    valid_statuses = {choice[0] for choice in Trolley.Status.choices}
    if status not in valid_statuses:
        return JsonResponse({"error": "Unsupported trolley status."}, status=400)
    trolley.status = status
    trolley.save(update_fields=["status", "updated_at"])
    return JsonResponse({"id": str(trolley.pk), "status": trolley.status})


@csrf_exempt
@require_http_methods(["POST"])
def resolve_alert_api(request, alert_id):
    alert = get_object_or_404(Alert, pk=alert_id)
    alert.status = "resolved"
    alert.resolved_at = timezone.now()
    alert.save(update_fields=["status", "resolved_at"])
    return JsonResponse({"id": str(alert.pk), "status": alert.status})
