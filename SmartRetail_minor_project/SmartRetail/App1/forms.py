from django import forms

from .models import Product, StoreSettings, Trolley


class StyledFormMixin:
    def apply_input_classes(self):
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.RadioSelect)):
                widget.attrs.setdefault("class", "check-input")
            else:
                widget.attrs.setdefault("class", "form-control")


class ProductForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Product
        fields = [
            "name",
            "category",
            "rfid_tag",
            "price",
            "purchase_price",
            "unit_weight",
            "current_stock",
            "minimum_stock",
            "supplier",
        ]
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": "e.g. Amul Milk"}),
            "category": forms.TextInput(attrs={"placeholder": "e.g. Dairy"}),
            "rfid_tag": forms.TextInput(attrs={"placeholder": "Optional RFID tag"}),
            "unit_weight": forms.NumberInput(attrs={"step": "0.001"}),
            "price": forms.NumberInput(attrs={"step": "0.01"}),
            "purchase_price": forms.NumberInput(attrs={"step": "0.01"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rfid_tag"].required = False
        self.fields["unit_weight"].required = False
        self.fields["supplier"].required = False
        self.fields["minimum_stock"].label = "Minimum stock"
        self.apply_input_classes()


class StockOrderForm(StyledFormMixin, forms.Form):
    supplier = forms.CharField(max_length=180)
    product = forms.ModelChoiceField(queryset=Product.objects.none())
    quantity = forms.IntegerField(min_value=1)
    expected_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    purchase_price = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["product"].queryset = Product.objects.order_by("name")
        self.fields["purchase_price"].required = False
        self.apply_input_classes()


class CartItemForm(StyledFormMixin, forms.Form):
    trolley = forms.ModelChoiceField(queryset=Trolley.objects.none())
    product = forms.ModelChoiceField(queryset=Product.objects.none())
    quantity = forms.IntegerField(min_value=1, initial=1)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trolley"].queryset = Trolley.objects.order_by("trolley_number")
        self.fields["product"].queryset = Product.objects.order_by("name")
        self.apply_input_classes()


class DeviceScanSimulationForm(StyledFormMixin, forms.Form):
    trolley = forms.ModelChoiceField(queryset=Trolley.objects.none())
    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        label="Product to scan",
    )
    quantity = forms.IntegerField(min_value=1, initial=1)
    actual_weight = forms.DecimalField(
        max_digits=10,
        decimal_places=3,
        min_value=0,
        help_text="For a verified scan, keep within 5% of expected weight.",
        widget=forms.NumberInput(attrs={"step": "0.001"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["trolley"].queryset = Trolley.objects.order_by("trolley_number")
        self.fields["product"].queryset = Product.objects.order_by("name")
        self.fields["product"].help_text = "Product must have unit weight configured."
        self.apply_input_classes()


class StoreSettingsForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = StoreSettings
        fields = [
            "store_name",
            "store_id",
            "currency",
            "low_stock_alerts",
            "default_minimum_stock",
            "opening_time",
            "closing_time",
            "require_verification",
            "auto_reset_trolley",
        ]
        widgets = {
            "currency": forms.Select(choices=[("INR", "INR — Indian Rupee"), ("USD", "USD — US Dollar"), ("EUR", "EUR — Euro")]),
            "opening_time": forms.TimeInput(attrs={"type": "time"}),
            "closing_time": forms.TimeInput(attrs={"type": "time"}),
            "low_stock_alerts": forms.CheckboxInput(),
            "require_verification": forms.CheckboxInput(),
            "auto_reset_trolley": forms.CheckboxInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.apply_input_classes()
