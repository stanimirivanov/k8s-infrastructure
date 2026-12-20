from scripts.local_kind import NODE_IMAGE

CONFIGURATION_REPLAY = f"""
import sys, unittest
from unittest.mock import patch

def offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.system")):
        raise AssertionError(event)
sys.addaudithook(offline)
from k8s_infrastructure_provider import configuration as installed
from pathlib import Path
from importlib.util import find_spec
assert all(find_spec(name) is None for name in ("scripts", "harness", "src"))
summary = installed.validate(Path(sys.argv[1]), node_image={NODE_IMAGE!r})
sys.path.insert(0,sys.argv.pop(1))
from tests import test_configuration as cases
assert summary == cases.SUCCESS
assert cases.configuration_check.validate is cases.configuration.validate is not installed.validate
with patch.object(cases, "configuration", installed):
    suite = unittest.defaultTestLoader.loadTestsFromModule(cases)
    assert unittest.TextTestRunner().run(suite).wasSuccessful()
"""

PROGRAMS = (CONFIGURATION_REPLAY,)
