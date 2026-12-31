
from decimal import Decimal

from django import forms

from . import codes
from .models import Brand, Category, Packaging, Product, ProductCode, ProductMeasure, Shelf, Supplier
from .services import can_see_cost


class ProductForm(forms.ModelForm):
    """Fields a person may not change are removed from the form, not just disabled."""

    online_brand = forms.CharField(max_length=80, required=False, widget=forms.HiddenInput)

    class Meta:
        model = Product
        fields = [
            "name", "brand", "category", "description", "sku", "base_unit",
            "buying_cost", "selling_price", "wholesale_price", "min_selling_price",
            "bottle_capacity_ml", "tax_class", "etims_item_class_code",
            "reorder_level", "measurement_precision", "supplier", "shelf",
            "image", "active"
        ]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)

        from core.models import ShopSettings

        hardware_mode = ShopSettings.load().business_type == ShopSettings.BUSINESS_HARDWARE

        if hardware_mode:
            self.fields.pop("bottle_capacity_ml", None)
            self.fields["base_unit"].label = "Selling unit"
            self.fields["base_unit"].help_text = (
                "Use the smallest whole unit you stock or measure. For weighed goods use g (grams); "
                "for cut lengths use cm. Set the price per base unit, then add pack sizes such as 1 kg, "
                "½ kg, ¼ kg, 1 m, or a 50 kg bag."
            )
            self.fields["selling_price"].help_text = (
                "Price for one base unit (for example, KES 0.20 per gram)."
            )

            self.fields["measurement_precision"].help_text = (
                "0 for whole pieces; 3 for kilograms sold by grams; 2 for metres sold by centimetres."
            )

            if self.instance.pk:
                self.fields["base_unit"].disabled = True
                self.fields["base_unit"].help_text = (
                    "This product already has stock history, so its base unit is fixed."
                )

            if self.instance.pk and self.instance.movements.exists():
                self.fields["measurement_precision"].disabled = True
                self.fields["measurement_precision"].help_text = (
                    "Precision is fixed after the first stock movement."
                )

            if not self.instance.pk and not self.initial.get("base_unit"):
                self.initial["base_unit"] = "piece"

        else:
            self.fields.pop("measurement_precision", None)

        if "tax_class" in self.fields:
            self.fields["tax_class"].required = False  # blank keeps the current class (new products: B)

        self.fields["sku"].required = False
        self.fields["sku"].help_text = "Leave blank to generate one. This code can be scanned at the till."

        for name in ("brand", "category", "supplier", "shelf"):
            self.fields[name].queryset = self.fields[name].queryset.filter(active=True)
            self.fields[name].required = False

        if self.instance.pk:
            self.fields["sku"].disabled = True  # The SKU is also a scannable code; it is never renamed

        if not user.can("products.change_price"):
            for name in ("selling_price", "wholesale_price", "min_selling_price"):
                self.fields.pop(name, None)

        if not user.can("products.change_price"):
            for name in ("tax_class", "etims_item_class_code"):
                self.fields.pop(name, None)

        if not user.can("products.change_cost"):
            self.fields.pop("buying_cost", None)

        if not user.can("products.manage"):
            self.fields.clear()

    def clean_tax_class(self):
        return self.cleaned_data.get("tax_class") or (
            self.instance.tax_class if self.instance.pk else "B"
        )

    def clean_sku(self):
        value = self.cleaned_data.get("sku") or ""

        if self.instance.pk or not value:
            return value

        try:
            return codes.validate_text(value)
        except codes.CodeError as exc:
            raise forms.ValidationError(str(exc))

    def clean(self):
        data = super().clean()

        selling = data.get("selling_price")
        minimum = data.get("min_selling_price")
        wholesale = data.get("wholesale_price")

        if selling is not None and minimum is not None and minimum > selling:
            self.add_error(
                "min_selling_price",
                "The minimum price cannot be above the selling price."
            )

        if selling is not None and wholesale is not None and wholesale > selling:
            self.add_error(
                "wholesale_price",
                "The wholesale price cannot be above the selling price."
            )

        capacity = data.get("bottle_capacity_ml")

        if self.instance.pk:
            active_units = self.instance.selling_units.filter(active=True)

            if capacity is None and active_units.exists():
                from inventory.models import Bottle

                if not Bottle.objects.filter(product_id=self.instance.pk).exists():
                    self.add_error(
                        "bottle_capacity_ml",
                        "Set a bottle capacity while selling units are active."
                    )

            elif capacity is not None and active_units.filter(volume_ml__gt=capacity).exists():
                self.add_error(
                    "bottle_capacity_ml",
                    "Capacity cannot be smaller than an active selling unit."
                )

        return data


class PackagingForm(forms.ModelForm):
    class Meta:
        model = Packaging
        fields = ["name", "units_per_pack", "selling_price"]

    def __init__(self, *args, product, **kwargs):
        super().__init__(*args, **kwargs)
        self.product = product
        self.instance.product = product

        self.fields["units_per_pack"].label = f"{product.base_unit} in this pack"
        self.fields["units_per_pack"].help_text = (
            f"How many {product.base_unit} this pack removes from stock. Example: 1 kg = 1,000 g; "
            "a 50 kg bag = 50,000 g."
        )

        self.fields["name"].help_text = (
            "This is the option the cashier sees, for example 1 kg or 50 kg bag."
        )

    def clean_name(self):
        name = self.cleaned_data["name"].strip()

        if Packaging.objects.filter(product=self.product, name__iexact=name).exists():
            raise forms.ValidationError(
                "This product already has a pack size with that name."
            )

        return name


class ProductMeasureForm(forms.ModelForm):
    class Meta:
        model = ProductMeasure
        fields = ["name", "base_quantity", "selling_price"]
        widgets = {
            "base_quantity": forms.NumberInput(
                attrs={"step": "0.000001", "min": "0.000001"}
            )
        }

    def __init__(self, *args, product, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.product = product

        self.fields["base_quantity"].label = f"Inventory {product.base_unit} in one"
        self.fields["base_quantity"].help_text = (
            f"Example: 1 g = 0.001 {product.base_unit}; 1 sheet = 2.4 {product.base_unit}. "
            f"This product allows {product.measurement_precision} decimal places in {product.base_unit}."
        )

        self.fields["selling_price"].required = False

        if not user.can("products.change_price"):
            self.fields.pop("selling_price")

    def clean_name(self):
        name = self.cleaned_data["name"].strip()

        if ProductMeasure.objects.filter(
            product=self.product, name__iexact=name
        ).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(
                "This product already has a selling unit with that name."
            )

        return name

    def clean_base_quantity(self):
        quantity = self.cleaned_data["base_quantity"]
        precision = self.product.measurement_precision
        quantum = Decimal("1").scaleb(-precision)

        if quantity.quantize(quantum) != quantity:
            raise forms.ValidationError(
                f"This conversion is finer than the product's {precision}-decimal stock precision."
            )

        return quantity


class SellingUnitForm(forms.Form):
    """Add or edit a measure. The price field is removed (not just disabled) for people who may not set prices."""

    name = forms.CharField(
        max_length=40,
        label="Name",
        help_text="For example Tot, Double Tot, Half Bottle."
    )
    volume_ml = forms.DecimalField(
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label="Volume (ml)"
    )
    selling_price = forms.DecimalField(
        max_digits=12,
        decimal_places=2,
        min_value=Decimal("0.01"),
        label="Selling price"
    )
    active = forms.BooleanField(
        required=False,
        initial=True,
        label="Available for sale"
    )

    def __init__(self, *args, user, unit=None, **kwargs):
        self.unit = unit

        if unit is not None and not args and "initial" not in kwargs:
            kwargs["initial"] = {
                "name": unit.name,
                "volume_ml": unit.volume_ml,
                "selling_price": unit.selling_price,
                "active": unit.active
            }

        super().__init__(*args, **kwargs)

        if unit is not None:
            self.fields.pop("active")

        if not user.can("products.change_price"):
            self.fields.pop("selling_price")


class CodeForm(forms.Form):
    code = forms.CharField(
        max_length=40,
        label="Barcode or code",
        help_text="Scan the barcode here, or type a code.",
        widget=forms.TextInput(attrs={"data-camera-scan": ""})
    )

    kind = forms.ChoiceField(
        choices=[
            (ProductCode.KIND_BARCODE, "Manufacturer barcode"),
            (ProductCode.KIND_MANUAL, "Manual code")
        ],
        initial=ProductCode.KIND_BARCODE
    )

    packaging = forms.ModelChoiceField(
        queryset=Packaging.objects.none(),
        required=False,
        label="Applies to pack",
        help_text="Leave blank if this code is for a single unit."
    )

    def __init__(self, *args, product, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["packaging"].queryset = product.packagings.filter(active=True)


class NamedForm(forms.ModelForm):
    class Meta:
        fields = ["name"]


class CategoryForm(NamedForm):
    class Meta(NamedForm.Meta):
        model = Category


class BrandForm(NamedForm):
    class Meta(NamedForm.Meta):
        model = Brand


class SupplierForm(forms.ModelForm):
    class Meta:
        model = Supplier
        fields = [
            "name", "contact_person", "phone", "email",
            "address", "kra_pin", "notes", "active"
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 2})}


class ShelfForm(forms.ModelForm):
    class Meta:
        model = Shelf
        fields = ["code", "name", "notes", "active"]

    def clean_code(self):
        code = codes.normalize(self.cleaned_data["code"])
        clash = Shelf.objects.filter(code=code).exclude(pk=self.instance.pk)

        if clash.exists():
            raise forms.ValidationError("A shelf with this code already exists.")

        return code
