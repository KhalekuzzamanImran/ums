SENSITIVE_MARKERS = ("password", "community", "token", "secret", "auth_key", "privacy_key")


def sanitize_error_message(message):
    value = str(message)
    if any(marker in value.lower() for marker in SENSITIVE_MARKERS):
        return "Collector operation failed with sensitive details removed."
    return value[:4000]
