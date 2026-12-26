from apps.audit.services.writer import build_changes


def test_sensitive_changes_are_redacted():
    changes = build_changes({"password": "old", "name": "a"}, {"password": "new", "name": "b"})
    assert changes["password"] == {"before": "[REDACTED]", "after": "[REDACTED]"}
    assert changes["name"] == {"before": "a", "after": "b"}
