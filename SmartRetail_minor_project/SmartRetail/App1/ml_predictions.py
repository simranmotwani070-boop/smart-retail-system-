from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from django.db.models import Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from sklearn.feature_extraction import DictVectorizer
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

from .models import Product, RetailTransaction, TransactionItem
from .tree_models import fit_pruned_decision_tree


SPEND_SEGMENTS = (
    ("budget", "Budget"),
    ("regular", "Regular"),
    ("high_value", "High-value"),
)


def _transaction_rows(today: date, lookback_days: int = 180) -> list[dict]:
    rows = (
        RetailTransaction.objects.filter(
            created_at__date__gte=today - timedelta(days=lookback_days),
            created_at__date__lt=today + timedelta(days=1),
        )
        .annotate(item_count=Sum("items__quantity"))
        .values("created_at", "total_amount", "payment_method", "item_count")
    )
    transactions = []
    for row in rows:
        local_created_at = timezone.localtime(row["created_at"])
        transactions.append(
            {
                "weekday": local_created_at.weekday(),
                "hour": local_created_at.hour,
                "amount": Decimal(row["total_amount"]),
                "item_count": row["item_count"] or 0,
                "payment_method": row["payment_method"],
            }
        )
    return transactions


def predict_payment_method(today: date) -> dict | None:
    transactions = [
        row
        for row in _transaction_rows(today)
        if row["payment_method"] != RetailTransaction.PaymentMethod.UNKNOWN
    ]
    methods = {row["payment_method"] for row in transactions}
    if len(transactions) < 10 or len(methods) < 2:
        return None

    features = [
        [row["weekday"], row["hour"], float(row["amount"]), row["item_count"]]
        for row in transactions
    ]
    labels = [row["payment_method"] for row in transactions]
    model = fit_pruned_decision_tree(
        DecisionTreeClassifier(min_samples_leaf=2, random_state=42),
        features,
        labels,
        {
            "criterion": ["gini", "entropy"],
            "splitter": ["best", "random"],
            "max_depth": [3, 4, 5],
            "max_features": ["sqrt", "log2"],
        },
    )

    representative_features = [[
        today.weekday(),
        round(median(row["hour"] for row in transactions)),
        median(float(row["amount"]) for row in transactions),
        median(row["item_count"] for row in transactions),
    ]]
    probabilities = model.predict_proba(representative_features)[0]
    best_index = max(range(len(probabilities)), key=probabilities.__getitem__)
    labels_by_value = dict(RetailTransaction.PaymentMethod.choices)
    return {
        "method": model.classes_[best_index],
        "method_label": labels_by_value[model.classes_[best_index]],
        "confidence": round(float(probabilities[best_index]) * 100, 1),
        "training_transactions": len(transactions),
        "model_name": "Decision Tree Classifier",
    }


def _product_features(product: dict, sale_date: date, day_index: int, lag_units: float) -> dict:
    return {
        "product:" + str(product["id"]): 1,
        "category:" + (product["category"] or "Uncategorized"): 1,
        "price": float(product["price"]),
        "current_stock": product["current_stock"],
        "minimum_stock": product["minimum_stock"],
        "weekday": sale_date.weekday(),
        "week_index": day_index // 7,
        "lag_units": lag_units,
    }


def predict_product_demand(today: date, horizon: int = 7) -> dict | None:
    start_date = today - timedelta(days=28)
    products = list(Product.objects.values(
        "id",
        "name",
        "category",
        "price",
        "current_stock",
        "minimum_stock",
    ))
    if not products:
        return None

    sales_by_product = defaultdict(dict)
    for row in (
        TransactionItem.objects.filter(
            transaction__created_at__date__gte=start_date,
            transaction__created_at__date__lt=today,
        )
        .annotate(sale_date=TruncDate("transaction__created_at"))
        .values("product_id", "sale_date")
        .annotate(units=Sum("quantity"))
    ):
        sales_by_product[row["product_id"]][row["sale_date"]] = row["units"]

    sale_days = sum(
        units > 0
        for daily_sales in sales_by_product.values()
        for units in daily_sales.values()
    )
    if sale_days < 5:
        return None

    product_sales = {product["id"]: sales_by_product[product["id"]] for product in products}
    training_features = []
    training_units = []
    for product in products:
        daily_sales = product_sales[product["id"]]
        for day_index in range(28):
            sale_date = start_date + timedelta(days=day_index)
            preceding_days = range(max(0, day_index - 7), day_index)
            lag_units = sum(
                daily_sales.get(start_date + timedelta(days=index), 0)
                for index in preceding_days
            ) / max(1, min(7, day_index))
            training_features.append(
                _product_features(product, sale_date, day_index, lag_units)
            )
            training_units.append(daily_sales.get(sale_date, 0))

    vectorizer = DictVectorizer()
    encoded_features = vectorizer.fit_transform(training_features)
    model = fit_pruned_decision_tree(
        DecisionTreeRegressor(min_samples_leaf=3, random_state=42),
        encoded_features,
        training_units,
        {
            "criterion": ["squared_error", "absolute_error"],
            "splitter": ["best", "random"],
            "max_depth": [3, 5],
            "max_features": ["sqrt", "log2"],
        },
    )

    forecasts = []
    for product in products:
        daily_sales = product_sales[product["id"]].copy()
        predicted_units = 0.0
        for offset in range(horizon):
            day_index = 28 + offset
            forecast_date = today + timedelta(days=offset)
            preceding_days = range(max(0, day_index - 7), day_index)
            lag_units = sum(
                daily_sales.get(start_date + timedelta(days=index), 0)
                if index < 28
                else daily_sales.get(today + timedelta(days=index - 28), 0)
                for index in preceding_days
            ) / 7
            prediction = max(
                0.0,
                float(model.predict(
                    vectorizer.transform(
                        [_product_features(product, forecast_date, day_index, lag_units)]
                    )
                )[0]),
            )
            predicted_units += prediction
            daily_sales[forecast_date] = prediction

        recent_units = sum(product_sales[product["id"]].values())
        forecasts.append(
            {
                "name": product["name"],
                "predicted_units": round(predicted_units, 1),
                "recent_units": recent_units,
                "stock": product["current_stock"],
            }
        )

    forecasts.sort(
        key=lambda item: (-item["predicted_units"], -item["recent_units"], item["name"])
    )
    return {
        "products": forecasts[:5],
        "training_sale_days": sale_days,
        "model_name": "Decision Tree Regressor",
    }


def predict_anonymous_customer_spend(today: date) -> dict | None:
    transactions = _transaction_rows(today)
    if len(transactions) < 12:
        return None

    sorted_amounts = sorted(row["amount"] for row in transactions)
    lower_boundary = sorted_amounts[len(sorted_amounts) // 3]
    upper_boundary = sorted_amounts[(2 * len(sorted_amounts)) // 3]

    def spend_segment(amount: Decimal) -> str:
        if amount <= lower_boundary:
            return "budget"
        if amount <= upper_boundary:
            return "regular"
        return "high_value"

    labels = [spend_segment(row["amount"]) for row in transactions]
    if len(set(labels)) < 2:
        return None

    features = [
        [row["weekday"], row["hour"], row["item_count"]]
        for row in transactions
    ]
    model = fit_pruned_decision_tree(
        DecisionTreeClassifier(min_samples_leaf=2, random_state=42),
        features,
        labels,
        {
            "criterion": ["gini", "entropy"],
            "splitter": ["best", "random"],
            "max_depth": [3, 4, 5],
            "max_features": ["sqrt", "log2"],
        },
    )

    common_hour = Counter(row["hour"] for row in transactions).most_common(1)[0][0]
    typical_item_count = median(row["item_count"] for row in transactions)
    probabilities = model.predict_proba(
        [[today.weekday(), common_hour, typical_item_count]]
    )[0]
    best_index = max(range(len(probabilities)), key=probabilities.__getitem__)
    predicted_segment = model.classes_[best_index]

    segment_counts = Counter(labels)
    segment_average_amounts = {
        segment: (
            sum(
                (row["amount"] for row, label in zip(transactions, labels) if label == segment),
                Decimal("0.00"),
            )
            / segment_counts[segment]
        ).quantize(Decimal("0.01"))
        for segment in segment_counts
    }
    return {
        "predicted_segment": predicted_segment,
        "predicted_segment_label": dict(SPEND_SEGMENTS)[predicted_segment],
        "predicted_average_amount": segment_average_amounts[predicted_segment],
        "confidence": round(float(probabilities[best_index]) * 100, 1),
        "segments": [
            {
                "key": key,
                "label": label,
                "count": segment_counts[key],
                "average_amount": segment_average_amounts[key],
            }
            for key, label in SPEND_SEGMENTS
            if segment_counts[key]
        ],
        "training_visits": len(transactions),
        "model_name": "Decision Tree Classifier",
    }
