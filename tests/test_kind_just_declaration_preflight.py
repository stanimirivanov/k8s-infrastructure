"""Exercise checkout selection before the declaration can identify a provider pin."""

from tests import test_kind_just as fixture


class DeclarationPreflightTests(fixture.RegisteredKindFixture):
    def test_registration_requires_both_launcher_inputs_before_docker(self):
        target, directory, candidate = self.prepare_target("stargazer", "stargazer-sandbox")
        self.write_tool("docker", '#!/bin/bash\ntouch "${0%/*}/unexpected-docker-call"\nexit 99\n')
        for path, code, diagnostic in (
            ("src/__init__.py", 1, "Restore the reviewed provider package"),
            ("src/k8s_infrastructure_provider/registered/_registry.py", 1, "registered._registry"),
            (
                "src/k8s_infrastructure_provider/declarations/_validation.py",
                1,
                "declarations._validation",
            ),
            (
                fixture.REGISTERED_LIFECYCLE / "declaration-v1.schema.json",
                1,
                "schema is unavailable",
            ),
        ):
            with self.subTest(path=path):
                selected = self.provider / path
                withheld = selected.rename(self.root / selected.name)
                try:
                    result = self.register("native", target, directory, candidate)
                finally:
                    withheld.rename(selected)
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse((self.bin / "unexpected-docker-call").exists())
                self.assertEqual(list(self.registrations.iterdir()), [])
