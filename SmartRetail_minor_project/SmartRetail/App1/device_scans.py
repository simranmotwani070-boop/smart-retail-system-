from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import Alert, CartItem, Product, Trolley


def verify_device_scan(
    trolley: Trolley,
    product: Product,
    quantity: int,
    actual_weight: Decimal,
) -> dict:
    if product.unit_weight is None or product.unit_weight <= 0:
        raise ValidationError("Product unit weight must be greater than zero.")
    if quantity < 1 or actual_weight < 0:
        raise ValidationError("Quantity must be positive and actual weight cannot be negative.")

    expected_weight = product.unit_weight * quantity
    difference = abs(actual_weight - expected_weight) / expected_weight * Decimal("100")
    verified = difference <= Decimal("5")

    with transaction.atomic():
        if verified:
            item = CartItem.objects.create(
                trolley=trolley,
                product=product,
                quantity=quantity,
                expected_weight=expected_weight,
                actual_weight=actual_weight,
                verified=True,
            )
            if trolley.status == Trolley.Status.AVAILABLE:
                trolley.status = Trolley.Status.SHOPPING
                trolley.save(update_fields=["status", "updated_at"])
            result = {"cart_item_id": str(item.pk)}
        else:
            alert = Alert.objects.create(
                trolley=trolley,
                product=product,
                type="weight_mismatch",
                expected_value=expected_weight,
                actual_value=str(actual_weight),
            )
            trolley.status = Trolley.Status.ALERT
            trolley.save(update_fields=["status", "updated_at"])
            result = {"alert_id": str(alert.pk)}

    result.update(
        {
            "verified": verified,
            "expected_weight": expected_weight,
            "actual_weight": actual_weight,
            "difference_percent": round(float(difference), 2),
        }
    )
    return result
