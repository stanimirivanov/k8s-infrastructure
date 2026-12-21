"""Exercise the actual Perfeng source reader and isolated archive launcher."""

import ast
import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from harness.tests.fixtures.perfeng.replay import (
    ROOT,
    consumer,
    extract,
    git,
    preview,
    selected_pin,
    snapshot,
    stage_reader,
)

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def reader(tmp_path_factory):
    with consumer(tmp_path_factory.mktemp("reader")) as modules:
        yield modules


@pytest.fixture(scope="module")
def archives(reader, tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("archives")
    release, runtime = reader
    lock = selected_pin(release, ROOT)
    original, candidate = tmp_path / "original", tmp_path / "candidate"
    extract(runtime, ROOT, lock.revision, original)
    repo = tmp_path / "repo"
    revision = snapshot(ROOT, repo, release.INFRASTRUCTURE_REPOSITORY)
    release.validate_source(
        replace(lock, revision=revision), release.revision_reader(repo, revision)
    )
    extract(runtime, repo, revision, candidate)
    return original, candidate


@pytest.mark.parametrize(
    ("component", "action"),
    [("cluster", action) for action in ("up", "ensure", "health", "down")]
    + [("argocd", action) for action in ("validate", "bootstrap", "health")],
)
def test_archive_preview_from_both_directories(reader, archives, tmp_path, component, action):
    _, runtime = reader
    original, candidate = archives
    outside = tmp_path / "outside"
    outside.mkdir()
    expected = preview(runtime, component, action, original, original, tmp_path)
    assert preview(runtime, component, action, original, outside, tmp_path) == expected
    if (component, action) == ("cluster", "ensure"):
        # #244 deliberately added health checks on fresh creation.
        status, stdout, stderr = expected
        before = b"Execution creates the missing named cluster or validates the existing one.\n"
        after = b"Execution creates the cluster if absent and always checks its health.\n"
        assert stdout.count(before) == 1
        expected = status, stdout.replace(before, after), stderr
    for cwd in (candidate, outside):
        assert preview(runtime, component, action, candidate, cwd, tmp_path) == expected


@pytest.mark.parametrize("bad_data", [None, b"tampered"])
def test_unavailable_reader_is_incomplete_before_import(tmp_path, bad_data):
    fixture = tmp_path / "reader.patch"
    if bad_data is not None:
        fixture.write_bytes(bad_data)
    with pytest.raises(RuntimeError, match="incomplete Perfeng replay"):
        stage_reader(tmp_path / "consumer", fixture)
    assert not (tmp_path / "consumer").exists()


def test_staged_consumer_passes_locked_fixture_checks(reader):
    release, _ = reader
    scripts = Path(release.__file__).parent
    for command in (["ruff", "check"], ["ruff", "format", "--check"], ["ty", "check"]):
        subprocess.run(
            [Path(sys.executable).with_name(command[0]), *command[1:], scripts],
            cwd=ROOT,
            timeout=30,
            check=True,
        )


@pytest.mark.parametrize("field", ["clusterLifecycle", "argoCDLifecycle"])
def test_changed_launcher_paths_are_refused(reader, tmp_path, field):
    release, _ = reader
    lock = json.loads(release.DEFAULT_LOCK.read_bytes())
    lock["profile"][field] = "scripts/substitute.py"
    path = tmp_path / "lock.json"
    path.write_text(json.dumps(lock))
    with pytest.raises(ValueError, match="source paths"):
        release.load_lock(path)


def test_missing_pin_is_incomplete_in_a_shallow_checkout(reader, tmp_path):
    release, _ = reader
    git(tmp_path, "init", "--quiet")
    with pytest.raises(
        RuntimeError, match="incomplete Perfeng replay.*" + release.load_lock().revision
    ):
        selected_pin(release, tmp_path)


@pytest.mark.parametrize(
    ("effect", "reason"),
    [
        ("import subprocess; subprocess.run(['kubectl'], check=False)", "native tool"),
        (
            "from pathlib import Path; import sys; (Path(sys.argv[-1]) / 'receipt').touch()",
            "receipts",
        ),
    ],
)
def test_preview_rejects_side_effects_even_on_success(reader, tmp_path, effect, reason):
    _, runtime = reader
    source = tmp_path / "source"
    scripts = source / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "__init__.py").touch()
    (scripts / "local_kind.py").write_text(effect)
    with pytest.raises(AssertionError, match=reason):
        preview(runtime, "cluster", "health", source, tmp_path, tmp_path)


def test_wrong_git_identity_is_refused(reader, tmp_path):
    release, _ = reader
    git(tmp_path, "init", "--quiet")
    git(tmp_path, "remote", "add", "origin", "https://example.invalid/other.git")
    with pytest.raises(ValueError, match="wrong Git origin"):
        release.revision_reader(tmp_path, release.load_lock().revision)


def refuse_source(release, candidate, path, source):
    def read(name):
        return source if name == path else (candidate / name).read_bytes()

    with pytest.raises(ValueError, match="lifecycle differs"):
        release.validate_source(release.load_lock(), read)


@pytest.mark.parametrize("path", ["scripts/local_kind.py", "scripts/argocd.py"])
def test_dormant_launcher_is_refused(reader, archives, path):
    release, _ = reader
    _, candidate = archives
    source = (candidate / path).read_bytes() + b'\nDORMANT_MESSAGE = "disabled"\n'
    refuse_source(release, candidate, path, source)


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("scripts/local_kind.py", name)
        for name in ("NAME", "NODE_IMAGE", "ACTIONS", "COMMAND_TIMEOUT")
    ]
    + [("scripts/argocd.py", name) for name in ("NAMESPACE", "OWNER", "ACTIONS")],
)
@pytest.mark.parametrize(
    "substitute", ["from elsewhere import {0}", "{0} = compute()", "{0} = 'wrong'"]
)
def test_nonliteral_or_wrong_identity_is_refused(reader, archives, path, name, substitute):
    release, _ = reader
    _, candidate = archives
    tree = ast.parse((candidate / path).read_bytes())
    for index, node in enumerate(tree.body):
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == name:
            tree.body[index] = ast.parse(substitute.format(name)).body[0]
            break
    else:
        pytest.fail(f"missing literal fixture {path}: {name}")
    refuse_source(release, candidate, path, ast.unparse(tree).encode())
