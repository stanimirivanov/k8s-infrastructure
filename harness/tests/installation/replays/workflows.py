WORKFLOWS_REPLAY = """
import sys, unittest
from pathlib import Path
from k8s_infrastructure_provider import argo_workflows, assets
root = Path(sys.argv.pop(1))
sys.path.insert(0, str(root))
from scripts import workflows
from tests import test_workflows_provider as suite, test_workflows as legacy

assert type(workflows.main.__self__) is suite.Workflows is not argo_workflows.Workflows
assert workflows.download_manifest is suite.assets.download_manifest is not assets.download_manifest

class Installed(suite.WorkflowsTests):
    api = argo_workflows.Workflows
    transport = assets

tests = unittest.defaultTestLoader.loadTestsFromTestCase(Installed)
assert tests.countTestCases() > 0
for module in (suite, legacy):
    tests.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result = unittest.TextTestRunner().run(tests)
assert result.wasSuccessful() and not result.skipped
"""

PROGRAMS = (WORKFLOWS_REPLAY,)
