"""Falsification controls for the source and runtime identity of the hosted smoke."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import compose_pilot_provenance as evidence  # noqa: E402
import compose_pilot_source as source  # noqa: E402
from compose_pilot_environment import SERVICES, SmokeFailure  # noqa: E402
from run_compose_pilot_smoke import ComposeSmoke  # noqa: E402


def commit(root: Path, *options: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Synthetic",
            "-c",
            "user.email=synthetic@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "synthetic source",
            *options,
        ],
        cwd=root,
        check=True,
    )


@pytest.fixture
def tiny_checkout(tmp_path: Path) -> Path:
    root = tmp_path / "checkout"
    root.mkdir()
    source.git(root, "init", "--quiet")
    (root / "service.py").write_text("print('known synthetic source')\n")
    (root / ".gitignore").write_text("ignored.env\n")
    source.git(root, "add", "--", "service.py", ".gitignore")
    commit(root)
    return root


def test_git_tree_produces_exact_build_context_without_ignored_files(
    tiny_checkout: Path,
    tmp_path: Path,
) -> None:
    (tiny_checkout / "ignored.env").write_text("synthetic excluded input\n")
    snapshot = source.FrozenSource.capture(tiny_checkout, tmp_path / "context")
    snapshot.verify()
    assert snapshot.commit == source.git(tiny_checkout, "rev-parse", "HEAD").decode().strip()
    assert snapshot.tree == source.git(tiny_checkout, "rev-parse", "HEAD^{tree}").decode().strip()
    assert {path.name for path in snapshot.directory.iterdir()} == {".gitignore", "service.py"}
    assert (snapshot.directory / "service.py").read_bytes() == (
        tiny_checkout / "service.py"
    ).read_bytes()


@pytest.mark.parametrize("change", ["tracked", "untracked", "hidden_tracked"])
def test_dirty_checkout_cannot_supply_a_context(
    tiny_checkout: Path,
    tmp_path: Path,
    change: str,
) -> None:
    if change == "hidden_tracked":
        source.git(tiny_checkout, "update-index", "--skip-worktree", "service.py")
    path = tiny_checkout / ("extra.py" if change == "untracked" else "service.py")
    path.write_text("different synthetic source\n")
    with pytest.raises(SmokeFailure, match=r"source is dirty|context bytes differ"):
        source.FrozenSource.capture(tiny_checkout, tmp_path / "context")


@pytest.mark.parametrize("change", ["modified", "added", "mode", "moved_head"])
def test_context_or_source_drift_withholds_qualification(
    tiny_checkout: Path,
    tmp_path: Path,
    change: str,
) -> None:
    snapshot = source.FrozenSource.capture(tiny_checkout, tmp_path / "context")
    path = snapshot.directory / "service.py"
    if change == "moved_head":
        commit(tiny_checkout, "--allow-empty")
    elif change == "added":
        (snapshot.directory / "extra.py").touch()
    elif change == "mode":
        path.chmod(0o755)
    else:
        path.write_text("changed after build started\n")
    with pytest.raises(SmokeFailure, match=r"HEAD moved|context"):
        snapshot.verify()


def config(source: Path) -> dict[str, Any]:
    return {
        "services": {
            name: {
                "build": {"context": str(source), "dockerfile": evidence.BUILD_DOCKERFILES[name]}
            }
            if name in evidence.BUILD_DOCKERFILES
            else {"image": f"example/{name}@sha256:{'f' * 64}"}
            for name in sorted(SERVICES)
        }
    }


def test_build_plan_is_exact_and_requires_pinned_external_refs(tmp_path: Path) -> None:
    candidate = config(tmp_path)
    plan = evidence.image_references(candidate, "private", tmp_path)
    assert set(plan) == SERVICES
    assert plan["api"] == "private-api" and plan["migrate"] == "private-migrate"
    assert plan["postgres"].endswith("sha256:" + "f" * 64)
    candidate["services"]["postgres"]["image"] = "example/postgres:mutable"
    with pytest.raises(SmokeFailure, match="immutable pin"):
        evidence.image_references(candidate, "private", tmp_path)


def test_build_context_cannot_be_redirected(tmp_path: Path) -> None:
    candidate = config(tmp_path)
    candidate["services"]["worker"]["build"]["context"] = str(tmp_path / "different")
    with pytest.raises(SmokeFailure, match="frozen build plan"):
        evidence.image_references(candidate, "private", tmp_path)


def docker_rows() -> tuple[list[str], list[list[str]], dict[str, str]]:
    expected = {name: f"sha256:{index:064x}" for index, name in enumerate(sorted(SERVICES), 1)}
    owned = [f"{index:064x}" for index in range(11, 11 + len(expected))]
    rows = [
        [container, image, "owned", name]
        for container, (name, image) in zip(owned, expected.items(), strict=True)
    ]
    return owned, rows, expected


def test_image_inspection_uses_only_owned_container_identity_projection() -> None:
    owned, rows, expected = docker_rows()
    calls: list[list[str]] = []

    def inspect(command: list[str], timeout: int) -> str:
        calls.append(command)
        return "\n".join(json.dumps(row) for row in rows)

    cohort = evidence.inspect_owned_images("owned", owned, expected, ["docker"], inspect)
    assert calls == [
        [
            "docker",
            "inspect",
            "--type",
            "container",
            "--format",
            evidence.CONTAINER_PROJECTION,
            *owned,
        ]
    ]
    assert set(cohort) == SERVICES
    assert dict((service, value[1]) for service, value in cohort.items()) == expected


def test_invalid_container_identity_is_refused_before_docker_inspection() -> None:
    owned, _rows, expected = docker_rows()
    owned[0] = "not-a-container-id"

    def inspect(command: list[str], timeout: int) -> str:
        pytest.fail("unsafe or invalid ID reached Docker inspection")

    with pytest.raises(SmokeFailure, match="inventory is incomplete, malformed"):
        evidence.inspect_owned_images("owned", owned, expected, ["docker"], inspect)


@pytest.mark.parametrize("drift", ["missing", "duplicate", "foreign", "substituted", "image"])
def test_runtime_inventory_refuses_missing_duplicate_foreign_and_wrong_image(drift: str) -> None:
    owned, rows, expected = docker_rows()
    if drift == "missing":
        rows.pop()
    elif drift == "duplicate":
        rows[-1][3] = rows[0][3]
    elif drift == "foreign":
        rows[0][2] = "foreign-project"
    elif drift == "substituted":
        rows[0][0] = "f" * 64
    else:
        rows[0][1] = "sha256:" + "f" * 64
    with pytest.raises(SmokeFailure):
        evidence.runtime_images("owned", owned, rows, expected)


def test_same_image_container_recreation_invalidates_completed_http_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owned, rows, expected = docker_rows()
    initial = evidence.runtime_images("owned", owned, rows, expected)
    owned[0] = rows[0][0] = "e" * 64
    changed = evidence.runtime_images("owned", owned, rows, expected)
    smoke = ComposeSmoke(tmp_path, 600, 5)
    probes = iter((initial, changed))
    for method in ("preflight", "prepare", "start", "check_services", "inspect_runtime"):
        monkeypatch.setattr(smoke, method, lambda: None)
    monkeypatch.setattr(smoke, "freeze_source", lambda _directory: None)
    monkeypatch.setattr(smoke, "inspect_images", lambda: next(probes))
    monkeypatch.setattr(smoke, "acceptance", lambda: smoke.report.update(status="PASS"))
    result = smoke.qualify(tmp_path)
    assert result["status"] == "FAIL" and "cohort changed during acceptance" in result["failure"]


def test_actions_identity_refuses_source_sha_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    for name in source.RUN_FIELDS:
        monkeypatch.setenv(name, "synthetic")
    monkeypatch.setenv("GITHUB_SHA", "b" * 40)
    with pytest.raises(SmokeFailure, match="exact Compose source"):
        source.runner_identity("a" * 40)


def test_git_blob_protocol_preserves_empty_and_binary_data() -> None:
    first, second = "a" * 40, "b" * 40
    stream = io.BytesIO(f"{first} blob 0\n\n{second} blob 4\n".encode() + b"ab\n\0\n")
    assert source.read_blob(stream, first) == b""
    assert source.read_blob(stream, second) == b"ab\n\0"
    assert stream.read() == b""


@pytest.mark.parametrize(
    "result",
    [
        b"",
        b" blob 0\n\n",
        b" tree 0\n\n",
        b" blob 00\n\n",
        b" blob -1\n\n",
        b" blob 2\nA",
        b" blob 1\nA!",
    ],
)
def test_git_blob_protocol_rejects_missing_oid_or_incomplete_record(result: bytes) -> None:
    object_id = "a" * 40
    payload = b"b" * 40 + result
    if result not in {b"", b" blob 0\n\n"}:
        payload = object_id.encode() + result
    with pytest.raises(SmokeFailure, match="blob batch"):
        source.read_blob(io.BytesIO(payload), object_id)


def test_git_blob_snapshot_rejects_extra_batch_record(
    tiny_checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trusted = source.git

    def append_trailer(root: Path, *arguments: str, payload: bytes | None = None) -> bytes:
        observed = trusted(root, *arguments, payload=payload)
        return observed + b"unexpected\n" if arguments[0] == "cat-file" else observed

    monkeypatch.setattr(source, "git", append_trailer)
    with pytest.raises(SmokeFailure, match="unexpected trailer"):
        source.FrozenSource.capture(tiny_checkout, tmp_path / "context")


def test_snapshot_refuses_existing_files_without_changing_them(
    tiny_checkout: Path,
    tmp_path: Path,
) -> None:
    location = tmp_path / "existing-context"
    location.mkdir()
    existing = location / "service.py"
    existing.write_text("original synthetic file\n")
    with pytest.raises(SmokeFailure, match="not a fresh directory"):
        source.FrozenSource.capture(tiny_checkout, location)
    assert existing.read_text() == "original synthetic file\n"


@pytest.mark.parametrize("change", ["missing_delimiter", "empty_record"])
def test_git_tree_refuses_malformed_record_boundaries(
    tiny_checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    trusted = source.git

    def modify_inventory(root: Path, *arguments: str, payload: bytes | None = None) -> bytes:
        observed = trusted(root, *arguments, payload=payload)
        if arguments[0] != "ls-tree":
            return observed
        return observed[:-1] if change == "missing_delimiter" else observed + b"\0"

    monkeypatch.setattr(source, "git", modify_inventory)
    with pytest.raises(SmokeFailure, match="Git tree inventory"):
        source.FrozenSource.capture(tiny_checkout, tmp_path / "context")
