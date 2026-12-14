import uuid
from datetime import time

from django.db import models
from django.utils import timezone


class Product(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    category = models.CharField(max_length=100, blank=True, null=True)
    rfid_tag = models.CharField(max_length=100, unique=True, null=True, blank=True)
    price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    purchase_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    unit_weight = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    current_stock = models.PositiveIntegerField(default=0)
    minimum_stock = models.PositiveIntegerField(default=0)
    supplier = models.CharField(max_length=180, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def stock_state(self):
        if self.current_stock == 0:
            return "out"
        if self.current_stock <= self.minimum_stock:
            return "low"
        return "healthy"


class Trolley(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        SHOPPING = "shopping", "Shopping"
        ALERT = "alert", "Alert"
        CHECKOUT = "checkout", "Checkout"
        OFFLINE = "offline", "Offline"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trolley_number = models.CharField(max_length=80, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)
    firmware_version = models.CharField(max_length=40, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["trolley_number"]

    def __str__(self):
        return self.trolley_number


class CartItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trolley = models.ForeignKey(Trolley, on_delete=models.CASCADE, related_name="cart_items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="cart_items")
    quantity = models.PositiveIntegerField(default=1)
    expected_weight = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    actual_weight = models.DecimalField(max_digits=10, decimal_places=3, null=True, blank=True)
    verified = models.BooleanField(default=False)
    added_at = models.DateTimeField(auto_now_add=True)

    @property
    def line_total(self):
        return self.product.price * self.quantity


class RetailTransaction(models.Model):
    class PaymentMethod(models.TextChoices):
        UPI = "upi", "UPI"
        CASH = "cash", "Cash"
        CARD = "card", "Card"
        OTHER = "other", "Other"
        UNKNOWN = "unknown", "Unknown"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trolley = models.ForeignKey(Trolley, on_delete=models.PROTECT, related_name="transactions")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_status = models.CharField(max_length=30, default="paid", null=True, blank=True)
    payment_method = models.CharField(
        max_length=12,
        choices=PaymentMethod.choices,
        default=PaymentMethod.UNKNOWN,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return str(self.id)


class TransactionItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    transaction = models.ForeignKey(RetailTransaction, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="transaction_items")
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)


class StockOrder(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PARTIALLY_RECEIVED = "partially_received", "Partially received"
        RECEIVED = "received", "Received"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    supplier = models.CharField(max_length=180, blank=True, null=True)
    order_date = models.DateField(default=timezone.localdate, null=True, blank=True)
    expected_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        ordering = ["-created_at"]


class StockOrderItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(StockOrder, on_delete=models.CASCADE, related_name="items")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="stock_order_items")
    quantity_ordered = models.PositiveIntegerField(default=0)
    quantity_received = models.PositiveIntegerField(default=0)
    purchase_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    @property
    def quantity_remaining(self):
        return max(0, self.quantity_ordered - self.quantity_received)


class InventoryMovement(models.Model):
    class MovementType(models.TextChoices):
        SALE = "SALE", "Sale"
        PURCHASE = "PURCHASE", "Purchase"
        ADJUSTMENT = "ADJUSTMENT", "Adjustment"
        DISCREPANCY = "DISCREPANCY", "Discrepancy"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="movements")
    type = models.CharField(max_length=16, choices=MovementType.choices)
    quantity = models.IntegerField()
    reference_id = models.CharField(max_length=100, blank=True, null=True)
    notes = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class Alert(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    trolley = models.ForeignKey(Trolley, on_delete=models.SET_NULL, null=True, blank=True, related_name="alerts")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="alerts")
    type = models.CharField(max_length=60, blank=True, null=True)
    expected_value = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True)
    actual_value = models.CharField(max_length=120, null=True, blank=True)
    status = models.CharField(max_length=20, default="active")
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]


class StoreSettings(models.Model):
    store_name = models.CharField(max_length=150, default="Smart Retail Store 01")
    store_id = models.CharField(max_length=60, default="STORE-01")
    currency = models.CharField(max_length=3, default="INR")
    low_stock_alerts = models.BooleanField(default=True)
    default_minimum_stock = models.PositiveIntegerField(default=5)
    opening_time = models.TimeField(default=time(9, 0))
    closing_time = models.TimeField(default=time(22, 0))
    require_verification = models.BooleanField(default=True)
    auto_reset_trolley = models.BooleanField(default=True)

    def __str__(self):
        return self.store_name
