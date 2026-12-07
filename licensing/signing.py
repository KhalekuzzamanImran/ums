"""Load the vendor signer from material mounted outside the repository."""

import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key


class SignerUnavailable(Exception):
    """No valid signing key is configured for this process."""


def configured_signer():
    """Return (key_id, Ed25519 private key) from VENDOR_SIGNING_KEY_FILE and _ID."""
    try:
        key_file = Path(os.environ["VENDOR_SIGNING_KEY_FILE"])
        key_id = os.environ["VENDOR_SIGNING_KEY_ID"]
        with key_file.open("rb") as stream:
            key = load_pem_private_key(stream.read(16384), password=None)
    except (KeyError, OSError, ValueError, TypeError) as exc:
        raise SignerUnavailable from exc
    if not isinstance(key, Ed25519PrivateKey) or not 1 <= len(key_id) <= 80:
        raise SignerUnavailable
    return key_id, key
