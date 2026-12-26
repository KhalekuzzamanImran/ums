"""Vendor administration console.

Session-authenticated, CSRF-protected Django views. Each view requires the model
permission for its operation; signing additionally requires ``sign_license`` and the
mounted signer. Private signing material is never read into a page, form or log.
"""

import json
import secrets
from datetime import timedelta
from uuid import UUID, uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Max, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import forms
from .issuance import response
from .models import (
    ActivationRecord,
    ApiCredential,
    AuditEvent,
    Customer,
    EntitlementPlan,
    Installation,
    InstallationCredential,
    Issuance,
    LicenseTrustSnapshot,
    OnlineActivationRequest,
    ProductFeature,
    ProductModule,
    SigningKey,
)
from .signing import SignerUnavailable
from .trust import publish_trust
from .workflows import (
    audit,
    configured_key_metadata,
    create_installation_credential,
    license_state,
    process_activation,
    register_signing_key,
    review_online_request,
    token_digest,
    verification_keys_document,
)

PAGE = 50


def perm(codename):
    """Login, then the named permission; a signed-in user without it gets 403, not a login loop."""

    def wrap(view):
        return login_required(permission_required(f"licensing.{codename}", raise_exception=True)(view))

    return wrap


def _page(request, queryset):
    return Paginator(queryset, PAGE).get_page(request.GET.get("page"))


def _latest_sequences(installation_ids):
    rows = (
        Issuance.objects.filter(installation_id__in=installation_ids)
        .values("installation_id")
        .annotate(latest=Max("sequence"))
    )
    return {row["installation_id"]: row["latest"] for row in rows}


def _annotate(issuances):
    issuances = list(issuances)
    latest = _latest_sequences({i.installation_id for i in issuances})
    for issuance in issuances:
        document = issuance.document
        issuance.state = license_state(issuance, latest_sequence=latest.get(issuance.installation_id))
        issuance.expires = forms.utc(document["expires_at"])
        issuance.modules = document["modules"]
        issuance.features = document["features"]
    return issuances


@login_required
def home(request):
    now = int(timezone.now().timestamp())
    soon = []
    if request.user.has_perm("licensing.view_issuance"):
        current = _annotate(
            Issuance.objects.select_related("installation__customer").order_by("-created_at")[:500]
        )
        soon = [
            i for i in current if i.state == "CURRENT" and i.document["expires_at"] - now < 30 * 86400
        ]
    return render(
        request,
        "console/home.html",
        {
            "counts": {
                "customers": Customer.objects.filter(active=True).count(),
                "installations": Installation.objects.filter(active=True).count(),
                "plans": EntitlementPlan.objects.filter(active=True).count(),
                "issued": Issuance.objects.count(),
                "pending": OnlineActivationRequest.objects.filter(status="PENDING").count(),
            },
            "expiring": soon,
            "signer": configured_key_metadata()
            if request.user.has_perm("licensing.view_signingkey")
            else None,
        },
    )


# Customers and installations -------------------------------------------------------------


@perm("view_customer")
def customers(request):
    query = request.GET.get("q", "").strip()[:100]
    rows = Customer.objects.order_by("name")
    if query:
        rows = rows.filter(Q(name__icontains=query) | Q(contact_email__icontains=query))
    return render(request, "console/customers.html", {"page": _page(request, rows), "q": query})


@perm("add_customer")
@require_http_methods(["GET", "POST"])
def customer_create(request):
    form = forms.CustomerForm(request.POST or None)
    if form.is_valid():
        customer = form.save()
        audit(request.user, "customer.created", customer.pk, name=customer.name)
        return redirect("console:customer", pk=customer.pk)
    return render(request, "console/form.html", {"form": form, "title": "New customer"})


@perm("view_customer")
def customer(request, pk):
    record = get_object_or_404(Customer, pk=pk)
    installations = record.installation_set.order_by("label", "pk")
    return render(request, "console/customer.html", {"customer": record, "installations": installations})


@perm("change_customer")
@require_http_methods(["GET", "POST"])
def customer_edit(request, pk):
    record = get_object_or_404(Customer, pk=pk)
    form = forms.CustomerForm(request.POST or None, instance=record)
    if form.is_valid():
        form.save()
        audit(request.user, "customer.changed", record.pk, fields=form.changed_data)
        return redirect("console:customer", pk=record.pk)
    return render(request, "console/form.html", {"form": form, "title": f"Edit {record.name}"})


@perm("add_installation")
@require_http_methods(["GET", "POST"])
def installation_create(request, customer_pk):
    owner = get_object_or_404(Customer, pk=customer_pk)
    form = forms.InstallationForm(request.POST or None, customer=owner)
    if form.is_valid():
        installation = form.save(commit=False)
        installation.customer = owner
        installation.save()
        audit(
            request.user,
            "installation.created",
            installation.installation_id,
            customer=owner.pk,
            tenant_id=str(installation.tenant_id),
        )
        return redirect("console:installation", pk=installation.pk)
    return render(request, "console/form.html", {"form": form, "title": f"New installation for {owner.name}"})


@perm("view_installation")
def installation(request, pk):
    record = get_object_or_404(Installation.objects.select_related("customer"), pk=pk)
    issuances = (
        _annotate(record.issuance_set.select_related("plan", "operator").order_by("-sequence"))
        if request.user.has_perm("licensing.view_issuance")
        else None
    )
    return render(
        request,
        "console/installation.html",
        {
            "installation": record,
            "issuances": issuances,
            "activations": record.activationrecord_set.select_related("operator").order_by("-created_at")[:50],
            "online": record.online_requests.order_by("-created_at")[:20],
            "credentials": record.credentials.order_by("-created_at"),
        },
    )


@perm("change_installation")
@require_http_methods(["GET", "POST"])
def installation_edit(request, pk):
    record = get_object_or_404(Installation, pk=pk)
    form = forms.InstallationForm(request.POST or None, instance=record, customer=record.customer)
    if form.is_valid():
        form.save()
        audit(request.user, "installation.changed", record.installation_id, fields=form.changed_data)
        return redirect("console:installation", pk=record.pk)
    return render(request, "console/form.html", {"form": form, "title": "Edit installation"})


@perm("add_installationcredential")
@require_POST
def installation_credential_create(request, pk):
    record = get_object_or_404(Installation, pk=pk)
    token = create_installation_credential(actor=request.user, installation=record)
    return render(
        request,
        "console/token.html",
        {"token": token, "scheme": "Installation", "back": ("console:installation", record.pk)},
    )


@perm("change_installationcredential")
@require_POST
def installation_credential_revoke(request, pk):
    credential = get_object_or_404(InstallationCredential, pk=pk)
    InstallationCredential.objects.filter(pk=pk).update(active=False)
    audit(request.user, "installation_credential.revoked", credential.installation.installation_id, credential=pk)
    return redirect("console:installation", pk=credential.installation_id)


# Product catalog and plans -----------------------------------------------------------------


@perm("view_productmodule")
@require_http_methods(["GET", "POST"])
def catalog(request):
    module_form = forms.ModuleForm(prefix="module")
    feature_form = forms.FeatureForm(prefix="feature")
    if request.method == "POST":
        kind = request.POST.get("kind")
        if kind not in ("module", "feature") or not request.user.has_perm(f"licensing.add_product{kind}"):
            raise PermissionDenied
        form = (forms.ModuleForm if kind == "module" else forms.FeatureForm)(request.POST, prefix=kind)
        if form.is_valid():
            item = form.save()
            audit(request.user, f"catalog.{kind}_added", item.code)
            return redirect("console:catalog")
        module_form, feature_form = (form, feature_form) if kind == "module" else (module_form, form)
    return render(
        request,
        "console/catalog.html",
        {
            "modules": ProductModule.objects.prefetch_related("features").order_by("code"),
            "module_form": module_form,
            "feature_form": feature_form,
        },
    )


@require_POST
@login_required
def catalog_toggle(request, kind, pk):
    model = {"module": ProductModule, "feature": ProductFeature}.get(kind)
    if model is None or not request.user.has_perm(f"licensing.change_product{kind}"):
        raise PermissionDenied
    item = get_object_or_404(model, pk=pk)
    item.active = not item.active
    item.save(update_fields=["active"])
    audit(request.user, f"catalog.{kind}_{'activated' if item.active else 'deactivated'}", item.code)
    return redirect("console:catalog")


@perm("view_entitlementplan")
def plans(request):
    return render(request, "console/plans.html", {"plans": EntitlementPlan.objects.order_by("-active", "name")})


@require_http_methods(["GET", "POST"])
@login_required
def plan_edit(request, pk=None):
    record = get_object_or_404(EntitlementPlan, pk=pk) if pk else None
    if not request.user.has_perm("licensing.change_entitlementplan" if record else "licensing.add_entitlementplan"):
        raise PermissionDenied
    form = forms.PlanForm(request.POST or None, instance=record)
    if form.is_valid():
        plan = form.save()
        audit(
            request.user,
            "plan.changed" if record else "plan.created",
            plan.pk,
            name=plan.name,
            modules=plan.modules,
            features=plan.features,
            device_capacity=plan.device_capacity,
            collector_capacity=plan.collector_capacity,
        )
        return redirect("console:plans")
    title = f"Edit plan {record.name}" if record else "New entitlement plan"
    note = "Changes apply to future issuances only; signed documents are immutable."
    return render(request, "console/form.html", {"form": form, "title": title, "note": note})


# License inventory, issuance and export ------------------------------------------------------


STATES = ("CURRENT", "EXPIRED", "SUPERSEDED", "NOT_YET_VALID")


@perm("view_issuance")
def licenses(request):
    rows = Issuance.objects.select_related("installation__customer", "plan", "operator").order_by("-created_at")
    customer_pk = request.GET.get("customer", "")
    if customer_pk.isdigit():
        rows = rows.filter(installation__customer_id=int(customer_pk))
    state = request.GET.get("state", "")
    expiring = request.GET.get("expiring", "")
    annotated = _annotate(rows[:2000])
    if state in STATES:
        annotated = [i for i in annotated if i.state == state]
    if expiring.isdigit():
        limit = timezone.now() + timedelta(days=min(int(expiring), 3650))
        annotated = [i for i in annotated if i.state == "CURRENT" and i.expires <= limit]
    return render(
        request,
        "console/licenses.html",
        {
            "page": _page(request, annotated),
            "customers": Customer.objects.order_by("name"),
            "filters": {"customer": customer_pk, "state": state, "expiring": expiring},
            "states": STATES,
        },
    )


def _trust_state(record):
    """This license's state in the installation's latest signed trust snapshot, if any."""
    latest = LicenseTrustSnapshot.objects.filter(installation=record.installation).first()
    if latest is None:
        return None
    statuses = json.loads(bytes(latest.payload)).get("license_status", {})
    entry = statuses.get(record.document["license_id"])
    return {"state": entry["state"], "reason": entry["reason"], "snapshot": latest.sequence} if entry else None


@perm("view_issuance")
def license_detail(request, pk):
    record = get_object_or_404(Issuance.objects.select_related("installation__customer", "plan", "operator"), pk=pk)
    (annotated,) = _annotate([record])
    trust = _trust_state(record)
    return render(
        request,
        "console/license.html",
        {
            "issuance": annotated,
            "document": json.dumps(record.document, indent=2, sort_keys=True),
            "activations": record.activationrecord_set.select_related("operator").order_by("created_at"),
            "trust": trust,
            "trust_action": "reinstate" if trust and trust["state"] == "REVOKED" else "revoke",
        },
    )


@perm("publish_license_trust")
@require_POST
def license_trust(request, pk):
    """Revoke or reinstate one issued license through a newly signed trust snapshot."""
    record = get_object_or_404(Issuance.objects.select_related("installation"), pk=pk)
    action = request.POST.get("action")
    if action not in ("revoke", "reinstate"):
        raise PermissionDenied
    try:
        snapshot = publish_trust(
            actor=request.user,
            installation_pk=record.installation.pk,
            license_id=UUID(record.document["license_id"]),
            license_state="REVOKED" if action == "revoke" else "REINSTATED",
            reason=request.POST.get("reason", ""),
        )
    except SignerUnavailable:
        messages.error(request, "The vendor trust signer is unavailable; nothing was published.")
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Trust snapshot {snapshot.sequence} published: license {action}d.")
    return redirect("console:license", pk=record.pk)


@perm("export_license")
def license_export(request, pk):
    """Download the signed activation response the customer imports. Public material only."""
    record = get_object_or_404(Issuance.objects.select_related("installation"), pk=pk)
    audit(request.user, "license.exported", record.installation.installation_id, sequence=record.sequence)
    body = json.dumps(response(record), indent=2) + "\n"
    reply = HttpResponse(body, content_type="application/json")
    name = f"license-{record.installation.installation_id}-{record.sequence}.json"
    reply["Content-Disposition"] = f'attachment; filename="{name}"'
    reply["Cache-Control"] = "no-store"
    return reply


@perm("sign_license")
@require_http_methods(["GET", "POST"])
def activate(request):
    """Offline activation and renewal: paste the customer's request, receive the signed response."""
    form = forms.ActivationForm(request.POST or None, initial={"request_id": uuid4()})
    outcome = None
    if form.is_valid():
        data = form.cleaned_data
        outcome = process_activation(
            actor=request.user,
            raw=data["activation_request"].encode("utf-8"),
            request_id=data["request_id"],
            plan_pk=data["plan"].pk,
            expires_at=data["expires_at"],
            channel="console",
        )
        if outcome.ok:
            if outcome.replayed:
                messages.info(request, "This request was already issued; the original document is shown.")
            return redirect("console:license", pk=outcome.issuance.pk)
        form.add_error(None, outcome.message)
    return render(request, "console/activate.html", {"form": form, "outcome": outcome})


@perm("view_activationrecord")
def activations(request):
    rows = ActivationRecord.objects.select_related("installation__customer", "operator").order_by("-created_at")
    outcome = request.GET.get("outcome", "")
    if outcome:
        rows = rows.filter(outcome=outcome[:32])
    outcomes = ActivationRecord.objects.order_by().values_list("outcome", flat=True).distinct()
    return render(
        request,
        "console/activations.html",
        {"page": _page(request, rows), "outcome": outcome, "outcomes": sorted(outcomes)},
    )


# Online activation queue -----------------------------------------------------------------


@perm("view_onlineactivationrequest")
def online_requests(request):
    status = request.GET.get("status", "PENDING")
    rows = OnlineActivationRequest.objects.select_related("installation__customer").order_by("-created_at")
    if status in ("PENDING", "ISSUED", "REJECTED"):
        rows = rows.filter(status=status)
    return render(request, "console/online.html", {"page": _page(request, rows), "status": status})


@perm("review_onlineactivationrequest")
@require_http_methods(["GET", "POST"])
def online_review(request, pk):
    queued = get_object_or_404(OnlineActivationRequest.objects.select_related("installation__customer"), pk=pk)
    form = forms.ReviewForm(request.POST or None)
    if form.is_valid():
        data = form.cleaned_data
        try:
            outcome = review_online_request(
                actor=request.user,
                pk=pk,
                approve=data["decision"] == "approve",
                plan_pk=data["plan"].pk if data["plan"] else None,
                expires_at=data["expires_at"],
                reason=data["reason"],
            )
        except ValueError as exc:
            form.add_error(None, str(exc))
        else:
            if outcome.ok:
                return redirect("console:online")
            form.add_error(None, outcome.message)
    return render(request, "console/review.html", {"queued": queued, "form": form})


# Signing keys, operator credentials and audit -----------------------------------------------


@perm("view_signingkey")
@require_http_methods(["GET", "POST"])
def signing_keys(request):
    form = forms.SigningKeyForm(request.POST or None)
    if request.method == "POST":
        if not request.user.has_perm("licensing.add_signingkey"):
            raise PermissionDenied
        if form.is_valid():
            try:
                register_signing_key(actor=request.user, **form.cleaned_data)
            except ValueError as exc:
                form.add_error(None, str(exc))
            else:
                return redirect("console:keys")
    signer = configured_key_metadata()
    registered = {key.key_id: key for key in SigningKey.objects.order_by("key_id")}
    return render(
        request,
        "console/keys.html",
        {
            "keys": registered.values(),
            "signer": signer,
            "signer_registered": bool(
                signer and signer["key_id"] in registered
                and registered[signer["key_id"]].fingerprint == signer["fingerprint"]
            ),
            "verification": json.dumps(verification_keys_document(), indent=2),
            "form": form,
        },
    )


@perm("view_apicredential")
def credentials(request):
    return render(
        request,
        "console/credentials.html",
        {"credentials": ApiCredential.objects.select_related("operator").order_by("-created_at")},
    )


@perm("add_apicredential")
@require_POST
def credential_create(request):
    form = forms.CredentialForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Name the credential.")
        return redirect("console:credentials")
    # A credential acts for the signed-in operator; nobody can mint tokens for someone else.
    token = secrets.token_urlsafe(32)
    credential = ApiCredential.objects.create(
        operator=request.user, name=form.cleaned_data["name"], digest=token_digest(token)
    )
    audit(request.user, "api_credential.created", credential.pk, name=credential.name)
    return render(request, "console/token.html", {"token": token, "scheme": "Vendor", "back": ("console:credentials",)})


@perm("change_apicredential")
@require_POST
def credential_revoke(request, pk):
    credential = get_object_or_404(ApiCredential, pk=pk)
    ApiCredential.objects.filter(pk=pk).update(active=False)
    audit(request.user, "api_credential.revoked", pk, name=credential.name)
    return redirect("console:credentials")


@perm("view_auditevent")
def audit_log(request):
    rows = AuditEvent.objects.select_related("actor").order_by("-created_at", "-pk")
    action = request.GET.get("action", "").strip()[:64]
    target = request.GET.get("target", "").strip()[:200]
    if action:
        rows = rows.filter(action__startswith=action)
    if target:
        rows = rows.filter(target=target)
    return render(
        request, "console/audit.html", {"page": _page(request, rows), "action": action, "target": target}
    )
