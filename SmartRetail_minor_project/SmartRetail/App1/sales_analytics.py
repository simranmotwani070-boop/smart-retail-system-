from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.db.models.functions import TruncDate, TruncMonth

from .models import RetailTransaction, TransactionItem


PERIOD_LABELS = {
    "week": "This week · last 7 days",
    "month": "This month",
    "year": "This year",
}

PAYMENT_METHOD_COLORS = {
    "upi": "#8b5cf6",
    "cash": "#22c55e",
    "card": "#3b82f6",
    "other": "#f59e0b",
    "unknown": "#64748b",
}


def build_sales_analytics(period: str, today: date) -> dict:
    if period not in PERIOD_LABELS:
        period = "week"

    if period == "week":
        start_date = today - timedelta(days=6)
        bucket_dates = [start_date + timedelta(days=offset) for offset in range(7)]
        bucket_expression = TruncDate("created_at")
    elif period == "month":
        start_date = today.replace(day=1)
        bucket_dates = [
            start_date + timedelta(days=offset)
            for offset in range((today - start_date).days + 1)
        ]
        bucket_expression = TruncDate("created_at")
    else:
        start_date = today.replace(month=1, day=1)
        bucket_dates = [date(today.year, month, 1) for month in range(1, 13)]
        bucket_expression = TruncMonth("created_at")

    transactions = RetailTransaction.objects.filter(
        created_at__date__gte=start_date,
        created_at__date__lte=today,
    )
    summary = transactions.aggregate(
        revenue=Sum("total_amount"),
        transaction_count=Count("id"),
    )
    grouped_sales = {}
    for row in (
        transactions.annotate(bucket=bucket_expression)
        .values("bucket")
        .annotate(revenue=Sum("total_amount"), transaction_count=Count("id"))
    ):
        bucket = row["bucket"]
        key = (bucket.year, bucket.month) if period == "year" else bucket
        grouped_sales[key] = row

    buckets = []
    for bucket_date in bucket_dates:
        key = (bucket_date.year, bucket_date.month) if period == "year" else bucket_date
        data = grouped_sales.get(key, {})
        if period == "week":
            label = bucket_date.strftime("%a")
        elif period == "month":
            label = str(bucket_date.day) if bucket_date.day == 1 or bucket_date.day % 5 == 0 else ""
        else:
            label = bucket_date.strftime("%b")
        buckets.append(
            {
                "label": label,
                "date_label": bucket_date.strftime("%d %b"),
                "revenue": data.get("revenue") or Decimal("0.00"),
                "transaction_count": data.get("transaction_count", 0),
            }
        )

    maximum_revenue = max((bucket["revenue"] for bucket in buckets), default=Decimal("0"))
    for bucket in buckets:
        bucket["bar_height"] = (
            round(bucket["revenue"] / maximum_revenue * 100)
            if maximum_revenue
            else 0
        )

    payment_method_rows = {
        row["payment_method"]: row
        for row in transactions.values("payment_method")
        .annotate(revenue=Sum("total_amount"), transaction_count=Count("id"))
    }
    payment_methods = []
    pie_slices = []
    current_angle = 0.0
    transaction_count = summary["transaction_count"]
    for method, label in RetailTransaction.PaymentMethod.choices:
        row = payment_method_rows.get(method, {})
        method_count = row.get("transaction_count", 0)
        share = method_count / transaction_count * 100 if transaction_count else 0
        payment_methods.append(
            {
                "value": method,
                "label": label,
                "color": PAYMENT_METHOD_COLORS[method],
                "transaction_count": method_count,
                "share": share,
                "revenue": row.get("revenue") or Decimal("0.00"),
            }
        )
        if method_count:
            next_angle = current_angle + share * 3.6
            if method_count == transaction_count - sum(
                item["transaction_count"] for item in payment_methods[:-1]
            ):
                next_angle = 360
            pie_slices.append(
                "{} {:.2f}deg {:.2f}deg".format(
                    PAYMENT_METHOD_COLORS[method],
                    current_angle,
                    next_angle,
                )
            )
            current_angle = next_angle

    payment_pie_style = (
        "conic-gradient({})".format(", ".join(pie_slices))
        if pie_slices
        else "conic-gradient(#1d3046 0deg 360deg)"
    )

    sales_items = TransactionItem.objects.filter(transaction__in=transactions)
    top_products = [
        {
            "name": row["product__name"],
            "units": row["units"],
            "revenue": row["revenue"] or Decimal("0.00"),
            "transaction_count": row["transaction_count"],
        }
        for row in sales_items.values("product__name")
        .annotate(
            units=Sum("quantity"),
            revenue=Sum("total_price"),
            transaction_count=Count("transaction_id", distinct=True),
        )
        .order_by("-units", "-revenue", "product__name")[:5]
    ]
    category_sales = [
        {
            "name": row["product__category"] or "Uncategorized",
            "units": row["units"],
            "revenue": row["revenue"] or Decimal("0.00"),
            "transaction_count": row["transaction_count"],
        }
        for row in sales_items.values("product__category")
        .annotate(
            units=Sum("quantity"),
            revenue=Sum("total_price"),
            transaction_count=Count("transaction_id", distinct=True),
        )
        .order_by("-revenue", "-units", "product__category")[:5]
    ]

    max_product_units = max((item["units"] for item in top_products), default=0)
    for item in top_products:
        item["bar_width"] = round(item["units"] / max_product_units * 100) if max_product_units else 0

    max_category_revenue = max((item["revenue"] for item in category_sales), default=Decimal("0"))
    for item in category_sales:
        item["bar_width"] = (
            round(item["revenue"] / max_category_revenue * 100)
            if max_category_revenue
            else 0
        )

    revenue = summary["revenue"] or Decimal("0.00")

    return {
        "period": period,
        "period_label": PERIOD_LABELS[period],
        "revenue": revenue,
        "transaction_count": transaction_count,
        "average_transaction": (
            (revenue / transaction_count).quantize(Decimal("0.01"))
            if transaction_count
            else Decimal("0.00")
        ),
        "buckets": buckets,
        "payment_methods": payment_methods,
        "payment_pie_style": payment_pie_style,
        "top_products": top_products,
        "category_sales": category_sales,
    }
