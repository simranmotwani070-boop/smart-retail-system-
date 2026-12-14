from django.contrib import admin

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


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "category", "rfid_tag", "price", "current_stock", "minimum_stock")
    list_filter = ("category",)
    search_fields = ("name", "category", "rfid_tag", "supplier")


@admin.register(Trolley)
class TrolleyAdmin(admin.ModelAdmin):
    list_display = ("trolley_number", "status", "firmware_version", "updated_at")
    list_filter = ("status",)


@admin.register(StockOrder)
class StockOrderAdmin(admin.ModelAdmin):
    list_display = ("supplier", "order_date", "expected_date", "status")
    list_filter = ("status",)
    search_fields = ("supplier",)


@admin.register(RetailTransaction)
class RetailTransactionAdmin(admin.ModelAdmin):
    list_display = ("id", "trolley", "total_amount", "payment_method", "payment_status", "created_at")
    list_filter = ("payment_method", "payment_status")


admin.site.register(
    [Alert, CartItem, InventoryMovement, StockOrderItem, StoreSettings, TransactionItem]
)
