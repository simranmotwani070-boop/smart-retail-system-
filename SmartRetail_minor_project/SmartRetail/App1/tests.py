import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .models import (
    Alert,
    CartItem,
    InventoryMovement,
    Product,
    RetailTransaction,
    StockOrder,
    StockOrderItem,
    Trolley,
    TransactionItem,
)
from .sales_forecast import forecast_daily_sales


class SalesForecastModelTests(SimpleTestCase):
    def test_linear_regression_forecasts_upward_sales_trend(self):
        daily_revenue = [Decimal(value) for value in range(1, 29)]

        forecast = forecast_daily_sales(daily_revenue, date(2026, 12, 1))

        self.assertIsNotNone(forecast)
        self.assertEqual(
            [item["revenue"] for item in forecast["days"]],
            [Decimal(value) for value in range(29, 36)],
        )
        self.assertEqual(forecast["total"], Decimal("224.00"))

    def test_model_does_not_forecast_with_stale_or_sparse_sales(self):
        stale_sales = [Decimal("10")] * 7 + [Decimal("0")] * 21
        sparse_sales = [Decimal("10")] + [Decimal("0")] * 27

        self.assertIsNone(forecast_daily_sales(stale_sales, date(2026, 12, 1)))
        self.assertIsNone(forecast_daily_sales(sparse_sales, date(2026, 12, 1)))


class RetailDashboardTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(
            username="storeadmin",
            email="admin@example.com",
            password="test-admin-password",
        )
        self.client.login(username="storeadmin", password="test-admin-password")
        self.product = Product.objects.create(
            name="Sample tea",
            category="Grocery",
            price=Decimal("10.00"),
            purchase_price=Decimal("7.00"),
            unit_weight=Decimal("0.500"),
            current_stock=12,
            minimum_stock=3,
        )
        self.trolley = Trolley.objects.create(trolley_number="Cart 01")

    def test_dashboard_renders_in_django(self):
        response = self.client.get(reverse("home"), {"page": "products"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Product catalog")
        self.assertContains(response, "Sample tea")

    def test_store_dashboard_requires_staff_login(self):
        self.client.logout()
        response = self.client.get(reverse("home"))
        self.assertRedirects(
            response,
            "{}?next={}".format(reverse("store-admin-login"), reverse("home")),
        )

    def test_store_admin_can_login_and_logout(self):
        self.client.logout()
        response = self.client.post(
            reverse("store-admin-login"),
            {"username": "storeadmin", "password": "test-admin-password"},
        )
        self.assertRedirects(response, reverse("home"))

        response = self.client.post(reverse("store-admin-logout"))
        self.assertRedirects(response, reverse("store-admin-login"))

    def test_all_dashboard_sections_render(self):
        for page in (
            "dashboard",
            "live-store",
            "products",
            "inventory",
            "stock-orders",
            "transactions",
            "guardian",
            "ai-insights",
            "notifications",
            "settings",
        ):
            with self.subTest(page=page):
                response = self.client.get(reverse("home"), {"page": page})
                self.assertEqual(response.status_code, 200)

    def test_ai_insights_explains_when_recent_sales_are_insufficient(self):
        response = self.client.get(reverse("home"), {"page": "ai-insights"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "7-day sales forecast")
        self.assertContains(response, "Not enough recent sales data")

    def test_settings_page_explains_mqtt_is_off_and_demo_simulator_is_ready(self):
        response = self.client.get(reverse("home"), {"page": "settings"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "MQTT broker")
        self.assertContains(response, "Not configured")
        self.assertContains(response, "Demo device simulator")
        self.assertContains(response, "Simulate device scan")

    def test_demo_device_simulator_adds_a_weight_verified_cart_item(self):
        response = self.client.post(
            reverse("device-simulator-scan"),
            {
                "trolley": str(self.trolley.pk),
                "product": str(self.product.pk),
                "quantity": "1",
                "actual_weight": "0.500",
            },
        )

        self.assertRedirects(response, "/?page=settings")
        cart_item = CartItem.objects.get()
        self.assertTrue(cart_item.verified)
        self.assertEqual(cart_item.expected_weight, Decimal("0.500"))
        self.trolley.refresh_from_db()
        self.assertEqual(self.trolley.status, Trolley.Status.SHOPPING)

    def test_demo_device_simulator_creates_guardian_alert_for_bad_weight(self):
        response = self.client.post(
            reverse("device-simulator-scan"),
            {
                "trolley": str(self.trolley.pk),
                "product": str(self.product.pk),
                "quantity": "1",
                "actual_weight": "0.600",
            },
        )

        self.assertRedirects(response, "/?page=settings")
        self.assertFalse(CartItem.objects.exists())
        self.assertEqual(Alert.objects.get().type, "weight_mismatch")
        self.trolley.refresh_from_db()
        self.assertEqual(self.trolley.status, Trolley.Status.ALERT)

    def test_ai_sales_dashboard_shows_payment_method_counts_in_all_periods(self):
        RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("120.00"),
            payment_method=RetailTransaction.PaymentMethod.UPI,
        )
        RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("30.00"),
            payment_method=RetailTransaction.PaymentMethod.CASH,
        )
        RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("60.00"),
            payment_method=RetailTransaction.PaymentMethod.CARD,
        )

        for period in ("week", "month", "year"):
            with self.subTest(period=period):
                response = self.client.get(
                    reverse("home"),
                    {"page": "ai-insights", "period": period},
                )

                self.assertEqual(response.status_code, 200)
                analytics = response.context["sales_analytics"]
                self.assertEqual(analytics["revenue"], Decimal("210.00"))
                self.assertEqual(analytics["transaction_count"], 3)
                self.assertEqual(
                    [method["transaction_count"] for method in analytics["payment_methods"]],
                    [1, 1, 1, 0, 0],
                )
                self.assertContains(response, "Transactions by payment type")
                self.assertContains(response, "UPI")
                self.assertContains(response, "Cash")
                self.assertContains(response, "Card")
                self.assertIn("conic-gradient", response.context["sales_analytics"]["payment_pie_style"])

    def test_ai_sales_dashboard_aggregates_top_products_and_categories(self):
        tea_sale = RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("40.00"),
        )
        bread_sale = RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("45.00"),
        )
        TransactionItem.objects.create(
            transaction=tea_sale,
            product=self.product,
            quantity=4,
            unit_price=Decimal("10.00"),
            total_price=Decimal("40.00"),
        )
        bread = Product.objects.create(
            name="Sample bread",
            category="Bakery",
            price=Decimal("15.00"),
            current_stock=10,
        )
        TransactionItem.objects.create(
            transaction=bread_sale,
            product=bread,
            quantity=3,
            unit_price=Decimal("15.00"),
            total_price=Decimal("45.00"),
        )

        response = self.client.get(
            reverse("home"),
            {"page": "ai-insights", "period": "year"},
        )
        analytics = response.context["sales_analytics"]

        self.assertEqual(analytics["top_products"][0]["name"], "Sample tea")
        self.assertEqual(analytics["top_products"][0]["units"], 4)
        self.assertEqual(analytics["category_sales"][0]["name"], "Bakery")
        self.assertEqual(analytics["category_sales"][0]["revenue"], Decimal("45.00"))

    def test_product_can_be_added_from_dashboard_form(self):
        response = self.client.post(
            reverse("product-create"),
            {
                "name": "Orange juice",
                "category": "Drinks",
                "rfid_tag": "JUICE-001",
                "price": "30.00",
                "purchase_price": "20.00",
                "unit_weight": "0.250",
                "current_stock": "7",
                "minimum_stock": "2",
                "supplier": "Fresh Foods",
            },
        )

        self.assertRedirects(response, "/?page=products#product-form")
        self.assertTrue(Product.objects.filter(rfid_tag="JUICE-001").exists())

    def test_products_api_returns_django_orm_records(self):
        response = self.client.get(reverse("api-products"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["products"][0]["name"], "Sample tea")

    def test_transactions_api_includes_payment_method(self):
        RetailTransaction.objects.create(
            trolley=self.trolley,
            total_amount=Decimal("25.00"),
            payment_method=RetailTransaction.PaymentMethod.CASH,
        )

        response = self.client.get(reverse("api-transactions"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()[0]["payment_method"], "cash")

    def test_stock_order_creation_does_not_change_stock_until_received(self):
        response = self.client.post(
            reverse("stock-order-create"),
            {
                "supplier": "Tea supplier",
                "product": str(self.product.pk),
                "quantity": "6",
                "expected_date": "",
                "purchase_price": "7.00",
            },
        )

        self.assertRedirects(response, "/?page=stock-orders")
        order = StockOrder.objects.get(supplier="Tea supplier")
        self.assertEqual(order.items.get().quantity_ordered, 6)
        self.product.refresh_from_db()
        self.assertEqual(self.product.current_stock, 12)

    def test_receiving_order_updates_inventory_and_movement(self):
        order = StockOrder.objects.create(supplier="Tea supplier")
        item = StockOrderItem.objects.create(
            order=order,
            product=self.product,
            quantity_ordered=8,
            quantity_received=2,
        )

        response = self.client.post(
            reverse("receive-stock", args=[order.pk]),
            {"quantity_received": 3},
        )

        self.assertRedirects(response, "/?page=stock-orders")
        self.product.refresh_from_db()
        item.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual(self.product.current_stock, 15)
        self.assertEqual(item.quantity_received, 5)
        self.assertEqual(order.status, StockOrder.Status.PARTIALLY_RECEIVED)
        self.assertEqual(InventoryMovement.objects.get().quantity, 3)

    def test_receiving_more_than_remaining_does_not_change_stock(self):
        order = StockOrder.objects.create(supplier="Tea supplier")
        StockOrderItem.objects.create(
            order=order,
            product=self.product,
            quantity_ordered=4,
            quantity_received=3,
        )

        self.client.post(
            reverse("receive-stock", args=[order.pk]),
            {"quantity_received": 2},
        )

        self.product.refresh_from_db()
        self.assertEqual(self.product.current_stock, 12)
        self.assertFalse(InventoryMovement.objects.exists())

    def test_checkout_creates_sale_and_deducts_stock(self):
        CartItem.objects.create(trolley=self.trolley, product=self.product, quantity=2)

        response = self.client.post(
            reverse("checkout", args=[self.trolley.pk]),
            {"payment_method": RetailTransaction.PaymentMethod.UPI},
        )

        self.assertRedirects(response, "/?page=transactions")
        self.product.refresh_from_db()
        self.trolley.refresh_from_db()
        sale = RetailTransaction.objects.get()
        self.assertEqual(sale.total_amount, Decimal("20.00"))
        self.assertEqual(sale.payment_method, RetailTransaction.PaymentMethod.UPI)
        self.assertEqual(TransactionItem.objects.get(transaction=sale).quantity, 2)
        self.assertEqual(self.product.current_stock, 10)
        self.assertEqual(self.trolley.status, Trolley.Status.AVAILABLE)
        self.assertFalse(CartItem.objects.filter(trolley=self.trolley).exists())
        self.assertEqual(InventoryMovement.objects.get(type="SALE").quantity, 2)

    def test_checkout_rejects_unsupported_payment_method(self):
        CartItem.objects.create(trolley=self.trolley, product=self.product, quantity=2)

        response = self.client.post(
            reverse("checkout", args=[self.trolley.pk]),
            {"payment_method": "crypto"},
        )

        self.assertRedirects(
            response,
            "/?page=live-store&trolley={}".format(self.trolley.pk),
        )
        self.assertFalse(RetailTransaction.objects.exists())

    def test_weight_mismatch_creates_guardian_alert(self):
        response = self.client.post(
            reverse("api-verify-cart-item"),
            data=json.dumps(
                {
                    "trolley_id": str(self.trolley.pk),
                    "product_id": str(self.product.pk),
                    "quantity": 1,
                    "actual_weight": "0.600",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["status"], "mismatch")
        self.assertEqual(Alert.objects.get().type, "weight_mismatch")
        self.trolley.refresh_from_db()
        self.assertEqual(self.trolley.status, Trolley.Status.ALERT)

    def test_weight_verification_accepts_exact_five_percent_tolerance(self):
        response = self.client.post(
            reverse("api-verify-cart-item"),
            data=json.dumps(
                {
                    "trolley_id": str(self.trolley.pk),
                    "product_id": str(self.product.pk),
                    "quantity": 1,
                    "actual_weight": "0.525",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["verified"])
        self.assertEqual(CartItem.objects.get().expected_weight, Decimal("0.500"))
