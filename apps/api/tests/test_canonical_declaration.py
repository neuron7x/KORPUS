"""Ім'я канонічної гілки читається з ОДНОГО місця, і мовчазного дефолту там немає.

01.09.2026 воно жило в чотирьох: `canonical-state.json`, `branch-integration.json`,
аргумент у Makefile, константа в тесті. Після переїзду канону на `main` три лишились
на `work/converge-semantic`, і кожне тихо виносило вирок про інший предмет — сторож
зведення звітував ACCEPTED про дзеркало, застигле на комітах тому.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
from canonical_declaration import (  # noqa: E402
    EPHEMERAL_CHECKOUT,
    REGISTRY,
    CanonicalDeclarationMissing,
    canonical_branch,
    workspace_kind,
)

#: Причина пропуску пишеться словами й ОДИН раз: пропуск без причини читається як успіх.
NO_SUBJECT = (
    "чекаут конвеєра: відчеплена голова без локальних гілок. Оголошення про канонічне "
    "робоче дерево тут не хибне — його ПРЕДМЕТА в цьому чекауті немає, і перевірка "
    "виконується там, де предмет є"
)


def test_the_declaration_comes_from_the_state_registry() -> None:
    declared = json.loads((ROOT / REGISTRY).read_text(encoding="utf-8"))["canonical_branch"]
    assert canonical_branch(ROOT) == declared


def test_the_named_branch_actually_exists_in_this_repository() -> None:
    """Оголошення, яке нічого не називає в реальності, гірше за відсутнє."""
    if workspace_kind(ROOT) == EPHEMERAL_CHECKOUT:
        pytest.skip(NO_SUBJECT)
    branches = subprocess.run(
        ["git", "-C", str(ROOT), "branch", "--format=%(refname:short)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert canonical_branch(ROOT) in branches


@pytest.mark.parametrize(
    "content",
    ["{}", '{"canonical_branch": ""}', '{"canonical_branch": "   "}', "not json at all"],
)
def test_a_registry_that_names_nothing_refuses_instead_of_guessing(
    tmp_path: Path, content: str
) -> None:
    """Дефолт `"main"` виглядав би нешкідливо й був би найгіршим із можливих.

    Реєстр, який перестав називати канон, читався б тоді як реєстр, що назвав
    правильно, — і саме в той момент, коли канон переїхав.
    """
    (tmp_path / REGISTRY.parent).mkdir(parents=True, exist_ok=True)
    (tmp_path / REGISTRY).write_text(content, encoding="utf-8")

    with pytest.raises(CanonicalDeclarationMissing):
        canonical_branch(tmp_path)


def test_a_registry_that_names_a_branch_is_accepted(tmp_path: Path) -> None:
    """Дуал: читач, який відмовляє завжди, — не читач."""
    (tmp_path / REGISTRY.parent).mkdir(parents=True, exist_ok=True)
    (tmp_path / REGISTRY).write_text('{"canonical_branch": "release/x"}', encoding="utf-8")

    assert canonical_branch(tmp_path) == "release/x"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=Clean Clone Fixture",
            "-c",
            "user.email=clean-clone@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


@pytest.mark.parametrize(
    "source_ref", ["local", "tracked", "missing", "invalid", "newline", "blob"]
)
def test_topic_clean_clone_preserves_the_declared_subject(tmp_path: Path, source_ref: str) -> None:
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init", "-q", "-b", "topic")
    (source / "scripts").mkdir()
    for file in ("verify_clean_clone.sh", "canonical_declaration.py"):
        shutil.copyfile(ROOT / "scripts" / file, source / "scripts" / file)
    (source / REGISTRY.parent).mkdir(parents=True)
    branch = "release/canonical"
    declared = {"invalid": "../invalid", "newline": branch + "\n"}.get(source_ref, branch)
    (source / REGISTRY).write_text(json.dumps({"canonical_branch": declared}), encoding="utf-8")
    (source / "apps/api").mkdir(parents=True)
    (source / "apps/api/payload").write_text("canonical\n", encoding="utf-8")
    (source / "Makefile").write_text(
        "probe:\n"
        '\ttest "$$(git rev-parse HEAD)" = "$$EXPECTED_SUBJECT"\n'
        f'\ttest "$$(git show-ref --verify --hash refs/heads/{branch})" = "$$EXPECTED_CANONICAL"\n'
        '\ttest "$$(cat apps/api/payload)" = topic\n'
        "\ttouch exercised\n",
        encoding="utf-8",
    )
    _git(source, "add", ".")
    _git(source, "commit", "-qm", "common subject")
    common = _git(source, "rev-parse", "HEAD")
    _git(source, "commit", "--allow-empty", "-qm", "canonical subject")
    canonical = _git(source, "rev-parse", "HEAD")
    if source_ref in {"local", "tracked", "newline"}:
        prefix = "refs/remotes/origin" if source_ref == "tracked" else "refs/heads"
        _git(source, "update-ref", f"{prefix}/{branch}", canonical)
    elif source_ref == "missing":
        _git(source, "update-ref", f"refs/tags/{branch}", canonical)
    elif source_ref == "blob":
        blob = _git(source, "hash-object", "-w", "apps/api/payload")
        _git(source, "update-ref", f"refs/remotes/origin/{branch}", blob)
    _git(source, "reset", "--hard", common)
    (source / "apps/api/payload").write_text("topic\n", encoding="utf-8")
    _git(source, "commit", "-qam", "topic subject")
    candidate = _git(source, "rev-parse", "HEAD")
    assert canonical != candidate
    if source_ref == "local":
        _git(source, "update-ref", f"refs/remotes/origin/{branch}", candidate)
    (source / REGISTRY).write_text('{"canonical_branch":"uncommitted"}', encoding="utf-8")
    (source / "canonical_declaration.py").write_text(
        'NOTE = "untracked caller module"\n', encoding="utf-8"
    )

    target = tmp_path / "clone"
    report = tmp_path / "clean-clone.json"
    completed = subprocess.run(
        ["bash", str(source / "scripts/verify_clean_clone.sh"), str(target)],
        cwd=source,
        env={
            **os.environ,
            "GATES": "probe",
            "CLEAN_CLONE_REPORT": str(report),
            "EXPECTED_SUBJECT": candidate,
            "EXPECTED_CANONICAL": canonical,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    receipt = json.loads(report.read_text(encoding="utf-8"))
    assert receipt["commit"] == _git(target, "rev-parse", "HEAD") == candidate
    if source_ref in {"local", "tracked"}:
        assert completed.returncode == receipt["exit_code"] == 0, completed.stderr
        assert receipt["status"] == "PASS"
        assert _git(target, "show-ref", "--verify", "--hash", f"refs/heads/{branch}") == canonical
        assert (target / "exercised").is_file()
    else:
        assert completed.returncode == receipt["exit_code"] == 1, completed.stderr
        assert receipt["status"] == "FAIL"
        assert "canonical branch" in completed.stderr
        assert not (target / "exercised").exists()
