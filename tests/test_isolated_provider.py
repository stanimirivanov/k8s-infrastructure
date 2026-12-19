"""Public provider behavior against the selected declarative checkout."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import local_kind
from scripts.providers.local_kind.capacity import policy
from scripts.providers.local_kind.minimal_demo import foundation
from src.k8s_infrastructure_provider import isolated


class ProviderTests(unittest.TestCase):
    def test_selected_profile_is_offline_and_pinned(self):
        run = Mock(side_effect=AssertionError("unexpected command"))
        profiles = isolated.Profiles(
            local_kind.ROOT, local_kind.NODE_IMAGE, policy, foundation.kubeadm_configuration
        )
        runtime = isolated.Runtime(
            profiles, run, local_kind.CommandFailure, local_kind.COMMAND_TIMEOUT
        )
        provider = isolated.Provider(
            isolated.Lifecycle(profiles, runtime, isolated.State(profiles, run), run, run, run)
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            for consumer in ("first", "second"):
                target = isolated.Target(consumer, "local-engine", root)
                self.assertEqual(
                    profiles.identity(target)["profileDigest"],
                    "sha256:6fbed03f2057aac02c6450d30827b792db63bdd20630c61d32d279e3027e9e8e",
                )
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(
                        provider.main(
                            [
                                "ensure",
                                "--profile",
                                target.profile,
                                "--consumer",
                                consumer,
                                "--docker-context",
                                target.docker_context,
                                "--state-root",
                                directory,
                            ]
                        ),
                        0,
                    )
                data = json.loads(output.getvalue())
                self.assertEqual(data["cluster"], consumer + "-local")
                self.assertEqual(data["execution"], "not-performed")
            self.assertEqual(list(root.iterdir()), [])
        run.assert_not_called()

    def test_inconsistent_profile_sources_are_rejected_before_io(self):
        run = Mock(side_effect=AssertionError("unexpected command"))
        profiles = isolated.Profiles(
            local_kind.ROOT, local_kind.NODE_IMAGE, policy, foundation.kubeadm_configuration
        )
        other = isolated.Profiles(Path("/foreign"), profiles.image, policy, profiles.kubeadm)
        runtime = isolated.Runtime(
            profiles, run, local_kind.CommandFailure, local_kind.COMMAND_TIMEOUT
        )
        with self.assertRaisesRegex(ValueError, "profile source"):
            isolated.Lifecycle(profiles, runtime, isolated.State(other, run), run, run, run)
        run.assert_not_called()

    def test_private_reader_enforces_byte_limit_even_if_file_grows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owner"
            for size in (3, 4):
                path.write_bytes(b"a" * size)
                self.assertEqual(isolated.compat.read_bounded(path, 4), "a" * size)
            with patch.object(Path, "open", return_value=io.BytesIO(b"abcde")):
                with self.assertRaisesRegex(ValueError, "bounded ordinary"):
                    isolated.compat.read_bounded(path, 4)
            path.write_bytes(b"abcde")
            with self.assertRaisesRegex(ValueError, "bounded ordinary"):
                isolated.compat.read_bounded(path, 4)
