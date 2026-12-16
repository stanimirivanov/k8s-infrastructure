"""Supply credential-free upstream streams in asset worker subprocesses."""

import hashlib
import os
import time
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]


class FixtureResponse(BytesIO):
    status = 200

    def getheader(self, name, default=None):
        return default


class SlowResponse(FixtureResponse):
    def read(self, size=-1):
        time.sleep(0.05)
        return super().read(min(1, size))


def _open(self, fullurl, data=None, timeout=None):
    root = Path(os.environ["ASSET_HTTP_FIXTURE"])
    if timeout != 30:
        raise AssertionError("Unexpected socket timeout")
    mode = os.environ.get("ASSET_HTTP_MODE")
    if mode:
        (root / f"started-{os.getpid()}").touch()
    if mode == "blocked":
        time.sleep(60)
    data = (root / hashlib.sha256(fullurl.encode()).hexdigest()).read_bytes()
    return SlowResponse(data) if mode == "slow" else FixtureResponse(data)


def install():
    from urllib.request import OpenerDirector

    OpenerDirector.open = _open


def environment(directory, mode=""):
    (directory / "sitecustomize.py").write_text(
        "from tests.fixtures.asset_http import install\ninstall()\n", encoding="utf-8"
    )
    return patch.dict(
        os.environ,
        {
            "PATH": str(directory / "no-provider-tools"),
            "PYTHONPATH": os.pathsep.join((str(directory), str(ROOT))),
            "PYTHONDONTWRITEBYTECODE": "1",
            "ASSET_HTTP_FIXTURE": str(directory),
            "ASSET_HTTP_MODE": mode,
        },
    )


def stage(directory, asset, content):
    asset["sha256"] = hashlib.sha256(content).hexdigest()
    path = directory / hashlib.sha256(asset["url"].encode()).hexdigest()
    path.write_bytes(content)
    return path
