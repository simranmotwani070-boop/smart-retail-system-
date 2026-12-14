from datetime import date, timedelta
from decimal import Decimal
from typing import Sequence


def forecast_daily_sales(
    daily_revenue: Sequence[Decimal],
    forecast_start: date,
    horizon: int = 7,
) -> dict | None:
    if len(daily_revenue) < 14:
        return None
    if sum(value > 0 for value in daily_revenue) < 5:
        return None
    if not any(value > 0 for value in daily_revenue[-7:]):
        return None

    values = [float(value) for value in daily_revenue]
    count = len(values)
    mean_x = (count - 1) / 2
    mean_y = sum(values) / count
    variance_x = sum((index - mean_x) ** 2 for index in range(count))
    covariance = sum(
        (index - mean_x) * (value - mean_y)
        for index, value in enumerate(values)
    )
    slope = covariance / variance_x
    intercept = mean_y - slope * mean_x

    predictions = []
    for offset in range(horizon):
        prediction = max(0, intercept + slope * (count + offset))
        predictions.append(
            {
                "date": forecast_start + timedelta(days=offset),
                "revenue": Decimal(str(round(prediction, 2))),
            }
        )

    return {
        "days": predictions,
        "total": sum((item["revenue"] for item in predictions), Decimal("0.00")),
        "training_days": count,
        "sale_days": sum(value > 0 for value in daily_revenue),
    }
