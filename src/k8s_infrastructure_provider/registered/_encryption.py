"""Supply native OpenTofu encryption by reference and qualify only the outer envelope."""

import base64
import json
import re
import secrets
from pathlib import Path

from ._files import Refusal, occupied, private, write_receipt
from ._plan_policy import require
from ._plans import Selection


def encryption(selection: Selection, *, create: bool = False) -> str:
    """Only planning may create a key. Never send its bytes through argv or the environment."""
    key = (
        selection.registration.parent.parent / ".destroy-keys" / (selection.row["target"] + ".key")
    )
    for directory in (key.parent.parent, key.parent):
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        private(directory, directory=True)
    if create and not occupied(key):
        write_receipt(key, (secrets.token_hex(32) + "\n").encode())
    require(
        private(key).st_size == 65 and re.fullmatch(rb"[0-9a-f]{64}\n", key.read_bytes()),
        "The per-target destroy plan key has an invalid format.",
    )
    locator = base64.b64encode(bytes(key)).decode("ascii")
    return (
        'key_provider "pbkdf2" "destroy" { passphrase = trimspace(file(base64decode("'
        + locator
        + '"))) }\n'
        'method "aes_gcm" "destroy" { keys = key_provider.pbkdf2.destroy }\n'
        "plan {\n  method = method.aes_gcm.destroy\n  enforced = true\n}\n"
    )


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def envelope(file: Path) -> None:
    """Reject plaintext and unqualified v0 fields before native decryption."""
    private(file)
    try:
        data = json.loads(file.read_bytes(), object_pairs_hook=_unique)
        key = "key_provider.pbkdf2.destroy"
        if (
            isinstance(data, dict)
            and data.keys() == {"encrypted_data", "encryption_version", "meta"}
            and data["encryption_version"] == "v0"
            and isinstance(data["meta"], dict)
            and data["meta"].keys() == {key}
            and all(
                isinstance(value, str) and base64.b64decode(value, validate=True)
                for value in (data["encrypted_data"], data["meta"][key])
            )
        ):
            return
    except (ValueError, TypeError):
        pass
    raise Refusal("The saved destroy plan must be an encrypted OpenTofu plan.")
