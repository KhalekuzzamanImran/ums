import base64
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from apps.business.services.counters import CounterSample, counter_period
from apps.licensing.exchange import activation_request, parse_activation_response
from apps.workspace.templates import environmental_workspace


def test_activation_exchange_does_not_accept_embedded_trust():
    installation, tenant = uuid4(), uuid4()
    assert activation_request(installation, tenant, None)["operation"] == "activate"
    assert activation_request(installation, tenant, 4)["last_sequence"] == 4
    assert activation_request(installation, tenant, 4)["operation"] == "renew"
    document = {
        "version": 1,
        "payload": base64.b64encode(b"signed bytes").decode(),
        "signature": base64.b64encode(bytes(64)).decode(),
    }
    assert parse_activation_response(json.dumps(document).encode()) == (b"signed bytes", bytes(64))
    with pytest.raises(ValueError, match="contract"):
        parse_activation_response(json.dumps({**document, "public_key": "untrusted"}).encode())
    with pytest.raises(ValueError, match="Duplicate"):
        parse_activation_response(b'{"version":1,"version":1}')
    with pytest.raises(ValueError, match="size"):
        parse_activation_response(b" " * 90001)


def test_environmental_template_only_builds_configured_widgets():
    device, temperature, fan = uuid4(), str(uuid4()), str(uuid4())
    definition = environmental_workspace(device, {"temperature": temperature, "fan": fan})
    widgets = definition["dashboards"][0]["widgets"]
    assert {widget["code"] for widget in widgets} == {"temperature", "temperature.trend", "fan"}
    assert {widget["device"] for widget in widgets} == {str(device)}
    assert {widget["metric"] for widget in widgets} == {temperature, fan}
    with pytest.raises(ValueError):
        environmental_workspace(device, {"unsupported": fan})


def test_counter_rollover_requires_explicit_limits_and_complete_good_data():
    start = datetime(2026, 11, 29, tzinfo=UTC)
    step = timedelta(minutes=5)
    end = start + 2 * step
    samples = [
        CounterSample(start, Decimal("96"), "GOOD"),
        CounterSample(start + step, Decimal(2), "GOOD"),
        CounterSample(end, Decimal(7), "GOOD"),
    ]
    kwargs = {"start": start, "end": end, "max_gap": step}
    assert counter_period(samples, **kwargs).reason == "RESET_OR_UNCERTAIN_ROLLOVER"
    result = counter_period(samples, **kwargs, modulus=100, wrap_band=5, multiplier=2)
    assert (result.quantity, result.rollovers, result.reason) == (Decimal(22), 1, "COMPLETE")
    assert counter_period(samples[1:], **kwargs).reason == "MISSING_BOUNDARY"
    assert counter_period([samples[0], samples[-1]], **kwargs).reason == "GAP_OR_ORDER"
    invalid = [samples[0], CounterSample(start + step, Decimal(2), "BAD"), samples[-1]]
    result = counter_period(invalid, **kwargs, modulus=100, wrap_band=5)
    assert (result.quantity, result.reason) == (None, "QUALITY")
