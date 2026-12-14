# SmartRetail — Smart Retail Dashboard

The React/Vite dashboard and FastAPI/Supabase backend have been replaced with a Django application. Pages, forms, database access and the device-facing JSON endpoints run through Django; SQLite is managed with Django migrations.

## Run locally

```powershell
python -m pip install -r requirements.txt
python manage.py migrate
python manage.py loaddata smart_retail
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. The sample fixture imports the retail records from the supplied project database. For an empty store, skip `loaddata`.

Use `python manage.py createsuperuser` to manage catalog data, trolleys and records at `/admin/`.

## Included dashboard areas

Dashboard, Live Store, Products, Inventory, Stock Orders, Transactions, Retail Guardian, AI Insights, Notifications and Settings. Product edits, order receiving, stock movements, trolley carts, checkout, alert resolution and store preferences are persisted in SQLite.

## Device JSON endpoints

- `GET /api/health/`, `GET /api/system-status/`
- `GET /api/products/`, `GET /api/products/rfid/<rfid-tag>/`
- `GET /api/trolleys/`, `POST /api/trolleys/<id>/status/`
- `GET/POST /api/cart-items/`, `DELETE /api/cart-items/<id>/`
- `POST /api/verify-cart-item/`
- `GET /api/transactions/`, `GET /api/stock-orders/`
- `POST /api/alerts/<id>/resolve/`

Legacy root paths such as `/health/`, `/products/`, `/trolleys/`, `/cart-items/` and `/verify-cart-item/` are also available for existing device clients.

The original MQTT broker listener is not started by this Django application. A device or broker bridge must send JSON to the Django endpoints; configure the bridge separately if hardware still publishes MQTT messages.

The Settings page includes a local demo device simulator. It submits a selected trolley, product and measured weight through the same verification logic used by `POST /api/verify-cart-item/`; it does not start an MQTT broker or require hardware.

## Tests

```powershell
python manage.py test App1
```
