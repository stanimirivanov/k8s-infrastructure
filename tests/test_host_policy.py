"""Exercise the admission contract with synthetic observations only."""

import unittest

from scripts import host_admission as admission
from tests.fixtures.host_admission import observation, request


class PolicyTests(unittest.TestCase):
    api = admission

    def test_exact_integer_version_and_bounded_account_fields(self):
        for version in (True, 1.0):
            with self.subTest(version=version):
                value = request()
                observed = observation(value)
                with self.assertRaises(self.api.Refusal):
                    self.api.validate(dict(value, version=version))
                with self.assertRaises(self.api.Refusal):
                    self.api.evaluate(
                        value, dict(observed, version=version), host_id=observed["hostId"], now=1001
                    )
        for field in ("limitBytes", "cpuMillicores"):
            for number in (True, 1.0, -1, 2**63):
                with self.subTest(field=field, number=number):
                    value = request()
                    value["memory"][2][field] = number
                    with self.assertRaises(self.api.Refusal):
                        self.api.validate(value)

    def test_request_shape_and_canonical_identity(self):
        for field, replacement in (
            ("target", "upper\n"),
            ("artifactDigest", "sha256:" + "a" * 64 + "\n"),
            ("memory", request()["memory"] * 22),
        ):
            with self.subTest(field=field), self.assertRaises(self.api.Refusal):
                self.api.validate({**request(), field: replacement})
        for field, key in (("disk", "path"), ("memory", "cpuMillicores"), ("disk", "limitBytes")):
            value = request()
            del value[field][2][key]
            with self.subTest(key=key), self.assertRaises(self.api.Refusal):
                self.api.validate(value)
        for key, replacement in (("id", "browser"), ("cgroup", []), ("kind", False)):
            value = request()
            value["memory"][0][key] = replacement
            with self.subTest(key=key), self.assertRaises(self.api.Refusal):
                self.api.validate(value)

    def test_shared_device_and_boot_freshness(self):
        value = request()
        sample = observation(value)
        boot = sample["hostId"]
        result = self.api.evaluate(value, sample, host_id=boot, now=1060)
        self.assertTrue(result["admitted"])
        self.assertEqual(len(result["filesystems"]), 1)
        self.assertEqual(result["filesystems"][0]["remainingBytes"], 10 * 1024**3)
        sample["memAvailableBytes"] -= 1
        result = self.api.evaluate(value, sample, host_id=boot, now=1000)
        self.assertEqual(result["reasons"], ["insufficient-memory"])
        for identity, now, reason in (
            ("new-boot", 1001, "identity-mismatch"),
            (boot, 999, "stale-observation"),
            (boot, 1061, "stale-observation"),
        ):
            with self.subTest(reason=reason), self.assertRaises(self.api.Refusal) as error:
                self.api.evaluate(value, sample, host_id=identity, now=now)
            self.assertEqual(error.exception.code, reason)

    def test_ambiguous_disk_evidence_is_never_credited(self):
        value = request()
        for change in (
            {"filesystemId": ""},
            {"physicalId": None},
            {"physicalId": "images"},
            {"availableBytes": 1},
            {"residentBytes": False},
        ):
            sample = observation(value)
            sample["disk"]["retained"].update(change)
            with self.subTest(change=change), self.assertRaises(self.api.Refusal) as error:
                self.api.evaluate(value, sample, host_id=sample["hostId"], now=1001)
            self.assertEqual(error.exception.code, "invalid-observation")

    def test_absent_boot_identity_cannot_match_an_empty_sample(self):
        value = request()
        with self.assertRaises(self.api.Refusal) as error:
            self.api.evaluate(value, dict(observation(value), hostId=""), host_id="", now=1001)
        self.assertEqual(error.exception.code, "identity-mismatch")
