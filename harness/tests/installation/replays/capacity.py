CAPACITY_REPLAY = """
import sys, unittest
from unittest.mock import patch
from k8s_infrastructure_provider import capacity as installed
from k8s_infrastructure_qualification import capacity as probes
sys.path.insert(0, sys.argv.pop(1))
from src.k8s_infrastructure_provider import capacity as selected
from src.k8s_infrastructure_qualification import capacity as evidence
from scripts import consumer_capacity as legacy, capacity_qualification as scheduler, node_capacity
from tests import test_node_capacity as repair, test_capacity_qualification as proof
assert type(legacy.operations) is selected.Repair is not installed.Repair
assert type(scheduler.operations) is evidence.Qualification is not probes.Qualification
assert node_capacity.envelope is selected.policy.envelope is not installed.policy.envelope

def exercise():
    loader=unittest.defaultTestLoader
    suite=unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (
        repair.CapacityPolicyTests, repair.CapacityExecutionTests, repair.CapacityShellTests,
        proof.CapacityQualificationTests))
    assert unittest.TextTestRunner().run(suite).wasSuccessful()

exercise()
operations=installed.Repair(legacy.lifecycle)
qualification=probes.Qualification(operations,scheduler.selection,scheduler.LABEL)
command=installed.Command(operations, qualification.preview, qualification.qualify)
with patch.multiple(repair,capacity=operations,main=command.main,
        **{key:getattr(installed.policy,key) for key in ("quantity","envelope","verify_allocatable","pod_requests","kubelet_configuration")}), patch.multiple(
        proof,capacity=command,qualification=qualification):
    exercise()
"""

PROGRAMS = (CAPACITY_REPLAY,)
