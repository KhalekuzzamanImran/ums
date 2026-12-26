import json
from datetime import UTC, datetime

from django import forms
from django.utils import timezone

from .models import CODE_PATTERN, Customer, EntitlementPlan, Installation, ProductFeature, ProductModule
from .workflows import validate_plan_codes


class CustomerForm(forms.ModelForm):
    class Meta:
        model = Customer
        fields = ["name", "contact_email", "notes", "active"]


class InstallationForm(forms.ModelForm):
    class Meta:
        model = Installation
        fields = ["label", "installation_id", "tenant_id", "active"]
        help_texts = {
            "installation_id": "From the customer's offline activation request.",
            "tenant_id": "The Common UMS tenant this installation licenses.",
        }

    def __init__(self, *args, customer=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.customer = customer
        if self.instance.pk and self.instance.issuance_set.exists():
            # Issued documents are bound to these identifiers; they cannot change afterwards.
            for name in ("installation_id", "tenant_id"):
                self.fields[name].disabled = True

    def clean(self):
        data = super().clean()
        clash = Installation.objects.filter(
            installation_id=data.get("installation_id"), tenant_id=data.get("tenant_id")
        ).exclude(pk=self.instance.pk)
        if clash.exists():
            raise forms.ValidationError("This installation and tenant binding is already registered.")
        return data


class ModuleForm(forms.ModelForm):
    code = forms.RegexField(CODE_PATTERN, max_length=80)

    class Meta:
        model = ProductModule
        fields = ["code", "label"]


class FeatureForm(forms.ModelForm):
    code = forms.RegexField(CODE_PATTERN, max_length=120)

    class Meta:
        model = ProductFeature
        fields = ["code", "label", "module"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["module"].queryset = ProductModule.objects.filter(active=True).order_by("code")


class PlanForm(forms.ModelForm):
    modules = forms.MultipleChoiceField(widget=forms.CheckboxSelectMultiple, required=False)
    features = forms.MultipleChoiceField(widget=forms.CheckboxSelectMultiple, required=False)

    class Meta:
        model = EntitlementPlan
        fields = ["name", "description", "modules", "features", "device_capacity", "collector_capacity", "active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["modules"].choices = [
            (m.code, f"{m.code} — {m.label}") for m in ProductModule.objects.filter(active=True).order_by("code")
        ]
        self.fields["features"].choices = [
            (f.code, f"{f.code} — {f.label}")
            for f in ProductFeature.objects.filter(active=True).select_related("module").order_by("code")
        ]

    def clean(self):
        data = super().clean()
        errors = validate_plan_codes(data.get("modules", []), data.get("features", []))
        if errors:
            raise forms.ValidationError(errors)
        data["modules"], data["features"] = sorted(data.get("modules", [])), sorted(data.get("features", []))
        return data


class ExpiryField(forms.DateTimeField):
    """An explicit UTC expiry chosen by the operator; no default term is assumed."""

    widget = forms.DateTimeInput(attrs={"type": "datetime-local"})

    def clean(self, value):
        moment = super().clean(value)
        if moment is None:
            return None
        if timezone.is_naive(moment):
            moment = moment.replace(tzinfo=UTC)
        stamp = int(moment.timestamp())
        if stamp <= int(timezone.now().timestamp()):
            raise forms.ValidationError("Choose a future expiry.")
        return stamp


def plan_choices():
    return EntitlementPlan.objects.filter(active=True).order_by("name")


class ActivationForm(forms.Form):
    activation_request = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 6, "spellcheck": "false"}),
        max_length=4096,
        help_text="Paste the customer's offline activation or renewal request JSON.",
    )
    plan = forms.ModelChoiceField(queryset=EntitlementPlan.objects.none())
    expires_at = ExpiryField(label="Expires at (UTC)")
    request_id = forms.UUIDField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = plan_choices()

    def clean_activation_request(self):
        value = self.cleaned_data["activation_request"].strip()
        try:
            json.loads(value)
        except ValueError as exc:
            raise forms.ValidationError("The request must be JSON.") from exc
        return value


class ReviewForm(forms.Form):
    decision = forms.ChoiceField(choices=[("approve", "Approve and issue"), ("reject", "Reject")])
    plan = forms.ModelChoiceField(queryset=EntitlementPlan.objects.none(), required=False)
    expires_at = ExpiryField(label="Expires at (UTC)", required=False)
    reason = forms.CharField(max_length=200, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["plan"].queryset = plan_choices()

    def clean(self):
        data = super().clean()
        if data.get("decision") == "approve" and (not data.get("plan") or not data.get("expires_at")):
            raise forms.ValidationError("Approval needs a plan and an expiry.")
        if data.get("decision") == "reject" and not data.get("reason"):
            raise forms.ValidationError("Give a reason for the rejection.")
        return data


class SigningKeyForm(forms.Form):
    key_id = forms.CharField(max_length=80)
    public_key = forms.CharField(max_length=64, help_text="Base64 of the raw 32-byte Ed25519 public key.")
    notes = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False)


class CredentialForm(forms.Form):
    name = forms.CharField(max_length=120)


def utc(stamp):
    return datetime.fromtimestamp(stamp, UTC)
