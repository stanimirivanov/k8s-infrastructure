"""Verify the reviewed CNPG release's detached signature without key discovery."""

from base64 import b64decode
from collections.abc import Mapping
from importlib.resources import files

# Exact release key authenticated at review with Cosign. Never take a key from
# the payload or from a caller. See dependency-policy.md for the rotation proof.
_CNPG = "https://raw.githubusercontent.com/cloudnative-pg/cloudnative-pg/v1.30.1/releases/cnpg-1.30.1.yaml"
_PUBLIC_KEY = b"""-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEOgW4HSxN0dhty2Ki0f/2A0vehySe
ZpdGm+74k84aMRKlBFnT61/8Ttf2AWo/dPx9v16ghacXcIzaZCBVvP7H0w==
-----END PUBLIC KEY-----"""


def verify_pin(asset: Mapping[str, str]) -> str | None:
    """Authenticate a reviewed SHA-256 pin. The caller must also check payload bytes."""
    if set(asset) - {"url", "sha256", "version"}:
        raise ValueError("Invalid publisher signature")
    if asset.get("url") != _CNPG:
        return None
    if asset.get("version") != "1.30.1":
        raise ValueError("Invalid publisher signature")
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils

    try:
        with files(__package__).joinpath("cnpg-1.30.1.sig").open("rb") as stream:
            proof = stream.read(257)
        key = serialization.load_pem_public_key(_PUBLIC_KEY)
        if len(proof) > 256 or not isinstance(key, ec.EllipticCurvePublicKey):
            raise ValueError("Invalid publisher signature")
        key.verify(
            b64decode(proof.strip(), validate=True),
            bytes.fromhex(asset["sha256"]),
            ec.ECDSA(utils.Prehashed(hashes.SHA256())),
        )
    except (InvalidSignature, ValueError, OSError, KeyError, TypeError):
        raise ValueError("Invalid publisher signature") from None
    return "cloudnative-pg/cloudnative-pg"
