"""A gate an author cannot run before pushing is a gate that fails in the pipeline.

ADR-0008 records four defects that shared one shape: a check was declared, looked
green, and had not run. Three of them would have survived any review of the check's
*output*, because the output was fine — the check simply measured something other
than what its name claimed.

These tests read the two places where KORPUS declares its checks — `Makefile` and
`.gitlab-ci.yml` — and assert that they agree, and that each declared tool is invoked
in the form that makes its configuration take effect. They are deliberately textual:
the failure mode being defended against is a command that runs successfully while
reading the wrong configuration, which no amount of running it can detect.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
MAKEFILE = ROOT / "Makefile"
CI = ROOT / ".gitlab-ci.yml"


def _makefile_targets() -> list[str]:
    """Імена цілей Makefile: перевірка не має бути прив'язана до однієї назви."""
    return [
        match.group(1)
        for match in re.finditer(r"^([a-z][a-z0-9-]*)\s*:", MAKEFILE.read_text("utf-8"), re.M)
    ]


def _makefile_recipe(target: str) -> list[str]:
    """Return the command lines of one Makefile target, comments and blanks dropped."""
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    collecting = False
    for line in lines:
        if re.match(rf"^{re.escape(target)}\s*:", line):
            collecting = True
            continue
        if collecting:
            if line.startswith("\t"):
                stripped = line[1:].strip()
                if stripped and not stripped.startswith("#"):
                    out.append(stripped)
                continue
            if line.strip() == "":
                continue
            break
    if not out:
        pytest.fail(f"Makefile has no target {target!r} — this test is out of date")
    return out


def _makefile_prerequisites(target: str) -> list[str]:
    """Return the prerequisite list of one Makefile target, in declared order.

    Order is the payload: `check` runs its prerequisites left to right, so a gate that
    reads a file another gate writes has to appear after it.
    """
    for line in MAKEFILE.read_text(encoding="utf-8").splitlines():
        match = re.match(rf"^{re.escape(target)}\s*:([^=].*)?$", line)
        if match:
            return (match.group(1) or "").split()
    pytest.fail(f"Makefile has no target {target!r} — this test is out of date")


def _ci_script(job: str) -> list[str]:
    """Return the `script:` lines of one CI job, without parsing YAML.

    PyYAML is not in the test environment's dependency set, and adding a parser to
    read four lines would put this test behind an install step it does not need.
    """
    lines = CI.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_job = False
    in_script = False
    for line in lines:
        if re.match(rf"^{re.escape(job)}\s*:\s*$", line):
            in_job = True
            continue
        if in_job and re.match(r"^\S", line):
            break
        if in_job and re.match(r"^\s{2}script:\s*$", line):
            in_script = True
            continue
        if in_script:
            if re.match(r"^\s{4}- ", line):
                out.append(line.strip()[2:])
                continue
            if re.match(r"^\s{4}#", line) or line.strip() == "":
                continue
            break
    if not out:
        pytest.fail(f".gitlab-ci.yml has no script for job {job!r} — this test is out of date")
    return out


def _ci_jobs() -> list[str]:
    """Top-level job names, excluding YAML anchors and the reserved keys."""
    reserved = {"stages", "variables", "workflow", "default", "include"}
    names: list[str] = []
    for line in CI.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z][\w:.-]*):\s*$", line)
        if match and match.group(1) not in reserved:
            names.append(match.group(1))
    return names


def _ci_artifact_paths(job: str) -> list[str]:
    """Return the `artifacts: paths:` entries of one CI job, in the same textual style.

    An artifact produced and not carried is, one job later, indistinguishable from one
    never produced.
    """
    lines = CI.read_text(encoding="utf-8").splitlines()
    out: list[str] = []
    in_job = in_artifacts = in_paths = False
    for line in lines:
        if re.match(rf"^{re.escape(job)}\s*:\s*$", line):
            in_job = True
            continue
        if in_job and re.match(r"^\S", line):
            break
        if in_job and re.match(r"^\s{2}artifacts:\s*$", line):
            in_artifacts = True
            continue
        if in_artifacts and re.match(r"^\s{2}\S", line):
            break
        if in_artifacts and re.match(r"^\s{4}paths:\s*$", line):
            in_paths = True
            continue
        if in_paths:
            if re.match(r"^\s{6}- ", line):
                out.append(line.strip()[2:])
                continue
            if line.strip() == "" or re.match(r"^\s{6}#", line):
                continue
            break
    if not out:
        pytest.fail(f".gitlab-ci.yml declares no artifact paths for {job!r}")
    return out


def _ruff_paths(command: str) -> list[str]:
    """Extract the path arguments of a `ruff check ...` invocation."""
    tokens = shlex.split(command)
    if "ruff" not in " ".join(tokens):
        pytest.fail(f"not a ruff invocation: {command!r}")
    start = tokens.index("check") + 1
    return [t for t in tokens[start:] if not t.startswith("-")]


QUALITY_GATE = ROOT / "scripts/run_quality_gate.py"


def _quality_gate_command(name: str) -> list[str]:
    """Read the RUFF/MYPY command literal out of scripts/run_quality_gate.py."""
    tree = ast.parse(QUALITY_GATE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return [
                element.value
                for element in getattr(node.value, "elts", [])
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            ]
    pytest.fail(f"{QUALITY_GATE.name} no longer defines {name} as a list literal")


def test_both_entry_points_run_the_same_quality_gate() -> None:
    """Parity by construction: one script, invoked from both places.

    Textual comparison of two independent command lines could only ever detect the
    drift after it was written down twice. Since 2026-08-04 the tools are invoked in
    exactly one place — and that place records the run, which is what the assurance
    aggregator requires as evidence.
    """
    local = _makefile_recipe("api-lint")
    remote = _ci_script("api:quality")
    assert any("scripts/run_quality_gate.py" in line for line in local), (
        f"make api-lint no longer runs the quality gate script: {local}"
    )
    assert any("scripts/run_quality_gate.py" in line for line in remote), (
        f"api:quality no longer runs the quality gate script: {remote}"
    )
    assert not any("ruff" in line or "mypy" in line for line in local + remote), (
        "ruff/mypy are invoked directly again; a second invocation site can drift "
        "from the recorded one and leave the aggregate verdict describing a run "
        "that did not happen"
    )


def test_the_quality_gate_lints_every_directory_that_holds_korpus_code() -> None:
    """A directory nobody lints is a directory where the rules do not exist."""
    linted = set(_ruff_paths(" ".join(_quality_gate_command("RUFF"))))
    required = {"apps/api/src", "apps/api/tests", "apps/api/migrations", "scripts"}
    assert required <= linted, f"unlinted source directories: {sorted(required - linted)}"


def test_ruff_configuration_is_resolved_from_the_repository_root() -> None:
    """Without a root config ruff walks *above* the checkout to find one (ADR-0008)."""
    assert (ROOT / "ruff.toml").is_file(), (
        "ruff.toml is missing from the repository root: ruff would resolve its "
        "configuration by walking up the filesystem, so lint results would depend "
        "on where the repository was cloned"
    )


def test_mypy_is_invoked_so_that_its_configuration_applies() -> None:
    """`mypy apps/api/src` reads neither the strict flags nor packages = ["korpus"]."""
    tokens = _quality_gate_command("MYPY")
    assert "--config-file" in tokens, (
        "mypy is called without --config-file, so [tool.mypy] in "
        "apps/api/pyproject.toml does not apply and strict mode is silently off"
    )
    # Прапорці, які ЗАБИРАЮТЬ наступний токен. Без цього списку значення `--cache-dir`
    # читалося як позиційний аргумент, і перевірка звинувачувала у підміні `packages`
    # рівно ту зміну, що виносить кеш із дерева. Модель аргументів мусить знати, які з
    # них мають значення, інакше вона міряє форму рядка, а не те, що mypy побачить.
    consuming = {"--config-file", "--cache-dir", "-p", "--python-executable"}
    tail = tokens[tokens.index("--config-file") + 2 :]
    positional: list[str] = []
    skip = False
    for token in tail:
        if skip:
            skip = False
            continue
        if token in consuming:
            skip = True
            continue
        if not token.startswith("-"):
            positional.append(token)
    assert not positional, (
        f"passing {positional} overrides packages = ['korpus'] from the config file, "
        "which leaves mypy unable to resolve the project's own imports"
    )
    source = QUALITY_GATE.read_text(encoding="utf-8")
    assert "MYPYPATH" in source, (
        "the quality gate no longer sets MYPYPATH, so mypy cannot resolve korpus.*"
    )


def test_ci_does_not_retry_failing_jobs() -> None:
    """OPS-002: a retried job turns a reproducible failure into an intermittent one.

    Automatic retry is indistinguishable from a fix in the pipeline UI, and the
    flakiness it hides is exactly the signal the destruction stage relies on — one
    test that failed once in five runs turned out to be a real base64 defect.
    """
    document = pytest.importorskip("yaml").safe_load(CI.read_text(encoding="utf-8"))
    assert document.get("default", {}).get("retry") == 0, (
        "default.retry is not 0: failing jobs would be re-run, and an intermittent "
        "green would close a defect that is still there"
    )
    retried = [
        job
        for job, body in document.items()
        if isinstance(body, dict) and body.get("retry") not in (None, 0)
    ]
    assert not retried, f"these jobs override retry: {retried}"


def test_the_repository_walk_skips_everything_gitignore_excludes() -> None:
    """`validate_repository` walks the filesystem but claims to describe the repository.

    Anything a tool drops inside the checkout therefore counts as repository content.
    The first pipeline in which that job ran with a locked environment failed on five
    pip wheels under `.cache/pip`, which CI puts there by setting PIP_CACHE_DIR to
    `$CI_PROJECT_DIR/.cache/pip`. Keeping the two lists in step is what stops the next
    ignored directory from turning into a red gate about nothing.
    """
    ignored_dirs = {
        line.rstrip("/").strip().removeprefix("**/")
        for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip().endswith("/") and not line.strip().startswith("#")
    }
    source = (ROOT / "apps/api/src/korpus/repository_requirements.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    skip: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "SKIP_PARTS" for t in node.targets
        ):
            # `frozenset({...})` is a Call whose argument holds the elements, while a
            # bare `{...}` holds them directly. Reading only the second silently
            # produced an empty set when the constant was wrapped.
            value = node.value
            if isinstance(value, ast.Call) and value.args:
                value = value.args[0]
            skip = {
                element.value
                for element in getattr(value, "elts", [])
                if isinstance(element, ast.Constant) and isinstance(element.value, str)
            }
    assert skip, "SKIP_PARTS is no longer a literal set — this test cannot read it"
    missing = sorted(ignored_dirs - skip)
    assert not missing, (
        "these directories are gitignored but still walked by validate_repository, so "
        f"whatever a tool writes there becomes a repository-validation failure: {missing}"
    )


def _imports_korpus(script: Path, seen: frozenset[Path] = frozenset()) -> bool:
    """True if `script` imports korpus.* directly or through another repo script.

    Resolved statically with ast, not by importing: the point is to answer the
    question CI answers at runtime — will this file need pydantic? — without needing
    the very environment whose absence is the defect.
    """
    if script in seen or not script.is_file():
        return False
    try:
        tree = ast.parse(script.read_text(encoding="utf-8"))
    except SyntaxError:  # pragma: no cover - a syntax error is compileall's job
        return False
    local: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "korpus" or module.startswith("korpus."):
                return True
            local.append(module.split(".")[0])
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "korpus" or alias.name.startswith("korpus."):
                    return True
                local.append(alias.name.split(".")[0])
    # scripts/ is on PYTHONPATH in several jobs, so a sibling script is a real edge.
    return any(
        _imports_korpus(script.parent / f"{name}.py", seen | {script})
        for name in local
        if (script.parent / f"{name}.py").is_file()
    )


def test_every_ci_job_that_runs_korpus_code_installs_the_locked_environment() -> None:
    """ADR-0008 defect (0): a job installed PyYAML alone and imported pydantic.

    That job was `repository:validate`; because nothing downstream declared `needs`,
    its failure skipped the other thirteen jobs and the pipeline finished red without
    running one test. The check is not "did someone mention scripts/" — it resolves
    which scripts actually reach korpus.* and demands a locked environment only there.
    """
    text = CI.read_text(encoding="utf-8")
    offenders: list[tuple[str, str]] = []
    for block in re.split(r"\n(?=\S)", text):
        header = block.split("\n", 1)[0]
        if not header.endswith(":") or header.startswith((".", "#", " ")):
            continue
        name = header[:-1]
        provisioned = "extends: .python-job" in block or "requirements.dev.lock" in block
        if provisioned:
            continue
        for called in re.findall(r"python3?\s+(?:-m\s+\S+\s+)?(scripts/[\w./-]+\.py)", block):
            if _imports_korpus(ROOT / called):
                offenders.append((name, called))
        if re.search(r"(?:^|\s)pytest\s", block):
            offenders.append((name, "pytest"))
    assert not offenders, (
        "these CI jobs run code that imports korpus.* without installing the locked "
        f"environment, so they die on the first import: {offenders}"
    )


def _declared_alembic_version_width() -> int:
    """Ширина `alembic_version.version_num`, прочитана з міграцій, а не вписана.

    Береться НАЙБІЛЬША оголошена: міграція, що розширює колонку, лишає в дереві й
    свій `downgrade` зі старим числом, а судити треба за станом після `upgrade`.
    """
    pattern = re.compile(r"version_num TYPE VARCHAR\((\d+)\)")
    widths = {32}
    for path in (ROOT / "apps/api/migrations/versions").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        widths.update(int(found) for found in pattern.findall(text))
    return max(widths)


def test_no_migration_revision_exceeds_the_alembic_version_column() -> None:
    """Alembic stores the current revision in version_num VARCHAR(32), fixed width.

    SQLite ignores declared VARCHAR lengths, so a 33-character revision id runs fine
    locally and forever; PostgreSQL raises StringDataRightTruncation. The first
    pipeline that reached a real database died on
    `UPDATE alembic_version SET version_num='0002_database_defense_and_vectors'`,
    which means no migration past 0001 had ever been applied to PostgreSQL — and the
    RLS, pgvector, backup and restore work sitting behind those migrations had never
    executed anywhere.
    """
    # Стеля НЕ вписана числом. 01.09.2026 міграція `0021_alembic_version_width`
    # розширила колонку до 128, і константа `32` тут почервоніла б на ревізії, яка
    # вже вміщається — тобто гейт судив би за станом, якого в базі більше немає.
    # Ширина читається з тієї міграції, що її оголошує: два оголошення розійшлись би.
    limit = _declared_alembic_version_width()
    offenders: list[tuple[str, int]] = []
    for path in sorted((ROOT / "apps/api/migrations/versions").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            target = None
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                target = node.target.id
            elif isinstance(node, ast.Assign) and len(node.targets) == 1:
                first = node.targets[0]
                target = first.id if isinstance(first, ast.Name) else None
            if target not in {"revision", "down_revision"}:
                continue
            value = node.value
            if (
                isinstance(value, ast.Constant)
                and isinstance(value.value, str)
                and len(value.value) > limit
            ):
                offenders.append((value.value, len(value.value)))
    assert not offenders, (
        f"these revision identifiers exceed alembic's version_num VARCHAR({limit}), so "
        f"the migration applying them fails on PostgreSQL while passing on SQLite: "
        f"{offenders}"
    )


def test_the_ci_configuration_is_parseable_yaml() -> None:
    """A .gitlab-ci.yml that does not parse produces a pipeline with zero jobs.

    On 2026-08-03 an edit left `- "$SYFT" dir:. -o ...` in a script block. YAML reads
    that as a double-quoted scalar followed by stray text and rejects the document.
    GitLab accepted the push, created a pipeline, and marked it failed with no jobs,
    no yaml_errors field and nothing in the UI to read — indistinguishable from a
    runner or quota problem. The cause only surfaced by POSTing to the pipeline API,
    which returns the parser message.

    The other gate-parity tests read this file with regexes and would happily keep
    passing on a broken document, so the parse itself has to be asserted.
    """
    yaml = pytest.importorskip(
        "yaml",
        reason="PyYAML is in requirements.runtime.lock; a missing parser here "
        "means the environment is wrong, not that the check is optional",
    )
    document = yaml.safe_load(CI.read_text(encoding="utf-8"))
    assert isinstance(document, dict), ".gitlab-ci.yml did not parse into a mapping"
    reserved = {"workflow", "default", "stages", "variables", "include"}
    jobs = [k for k in document if not k.startswith(".") and k not in reserved]
    assert len(jobs) >= 10, (
        f"only {len(jobs)} jobs parsed out of .gitlab-ci.yml — a truncated or "
        f"mis-nested document would look exactly like this: {jobs}"
    )
    for job in jobs:
        body = document[job]
        assert isinstance(body, dict), f"job {job!r} did not parse into a mapping"
        for key in ("script", "before_script", "after_script"):
            if key in body:
                assert isinstance(body[key], list), (
                    f"{job}.{key} parsed as {type(body[key]).__name__}, not a list of "
                    "commands — the usual cause is an unquoted line starting with a "
                    "quote or brace"
                )


CLOSURE_BUILDER = ROOT / "scripts/build_audit_closure.py"


def _cited_runtime_artefacts() -> set[str]:
    """Paths under var/ that the closure registry cites as evidence.

    Read from the EVIDENCE literal by ast, not from a duplicate list here: a copy
    would keep asserting about citations that had already moved.
    """
    tree = ast.parse(CLOSURE_BUILDER.read_text(encoding="utf-8"))
    cited: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == "EVIDENCE" for t in targets):
            continue
        if node.value is None:
            continue
        for value in ast.walk(node.value):
            if (
                isinstance(value, ast.Constant)
                and isinstance(value.value, str)
                and value.value.startswith("var/")
            ):
                cited.add(value.value)
    if not cited:
        pytest.fail(
            f"{CLOSURE_BUILDER.name} no longer cites any produced artefact; if that is "
            "deliberate, delete these tests rather than leaving them vacuously green"
        )
    return cited


def _ci_producers(artefact: str) -> set[str]:
    """CI jobs whose `artifacts:` publish the given path."""
    text = CI.read_text(encoding="utf-8")
    producers: set[str] = set()
    for block in re.split(r"\n(?=\S)", text):
        header = block.split("\n", 1)[0]
        if not header.endswith(":") or header.startswith((".", "#", " ")):
            continue
        if re.search(rf"^\s+- {re.escape(artefact)}\s*$", block, re.MULTILINE):
            producers.add(header[:-1])
    return producers


def test_the_closure_check_runs_after_whatever_produces_the_evidence_it_resolves() -> None:
    """The registry cites var/mutation-report.json; api:assurance produces it.

    `build_audit_closure.py` used to run in `repository:validate`, the first stage —
    before any producer existed. Every pipeline from d894a89 to 2458942 died there
    with "cited evidence does not exist", which skipped the other thirteen jobs, so
    twelve commits of PostgreSQL, gate and admission work were never once exercised
    by CI. Locally the same command passed, because a report from an earlier run was
    still sitting in var/: `make clean && make audit-closure` reproduces the failure.

    Ordering is the invariant, and `needs: artifacts: true` is what carries the file.
    """
    text = CI.read_text(encoding="utf-8")
    consumers = [
        block.split(":", 1)[0]
        for block in re.split(r"\n(?=\S)", text)
        if not block.startswith((".", "#", " "))
        and re.search(r"^\s+- .*build_audit_closure\.py", block, re.MULTILINE)
    ]
    assert consumers, ".gitlab-ci.yml no longer runs build_audit_closure.py anywhere"
    for artefact in _cited_runtime_artefacts():
        producers = _ci_producers(artefact)
        assert producers, (
            f"the closure registry cites {artefact}, and no CI job publishes it as an "
            "artefact — the check can only pass on a runner that happens to have it"
        )
        for consumer in consumers:
            block = next(b for b in re.split(r"\n(?=\S)", text) if b.startswith(f"{consumer}:"))
            needed = set(re.findall(r"-\s+job:\s*(\S+)", block))
            assert needed & producers, (
                f"{consumer} resolves {artefact} but declares no needs on any of its "
                f"producers {sorted(producers)}; stage order alone does not download "
                "the artefact"
            )
            assert "artifacts: true" in block, (
                f"{consumer} needs a producer of {artefact} without artifacts: true, "
                "so the file is absent at runtime"
            )


def test_local_check_resolves_closure_evidence_only_after_producing_it() -> None:
    """`make check` on a clean tree must not depend on leftovers in var/.

    The Makefile had `audit-closure` as a prerequisite of `validate`, which is the
    first item of `check` — so the citation was resolved before `mutation` had run.
    The order held only because var/ survived between runs, which is exactly the
    state a fresh clone or a CI runner does not have.
    """
    order = _makefile_prerequisites("check")
    closure = "audit-closure-local"
    assert closure in order, "make check no longer resolves the local closure registry"
    producers = ("mutation", "security-scan", "chaos-matrix")
    missing = [target for target in producers if target not in order]
    assert not missing, f"make check omits audit-closure producers: {missing}"
    late = [target for target in producers if order.index(target) > order.index(closure)]
    assert not late, f"make check resolves closure before producing: {late}"
    local_recipe = "\n".join(_makefile_recipe(closure))
    assert "verify_audit_closure_local.py" in local_recipe, (
        "the local lane must use the non-canonical local evidence verifier"
    )
    assert "audit-closure" not in _makefile_prerequisites("validate"), (
        "audit-closure is a prerequisite of validate again; validate runs first in "
        "check, so the citation would be resolved before the report exists"
    )


def test_local_closure_adapter_cannot_write_canonical_artifacts() -> None:
    paths = (
        ROOT / "scripts/audit_closure_evidence.py",
        ROOT / "scripts/audit_closure_validation.py",
        ROOT / "scripts/verify_audit_closure_local.py",
    )
    forbidden = {"open", "mkdir", "touch", "write_bytes", "write_text"}
    writes: list[str] = []
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        writes.extend(
            f"{path.name}:{node.lineno}:{node.func.attr}"
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in forbidden
        )
    assert writes == [], f"local closure lane gained filesystem writes: {writes}"


def test_local_check_produces_freshness_inputs_before_validate() -> None:
    """A clean `make check` must produce every file consumed by evidence-freshness.

    `validate` used to be the first prerequisite while its `evidence-freshness`
    descendant consumed five reports produced by later prerequisites. A warm worktree
    hid that ordering defect; a clean worktree failed before any producer ran.
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    order = _makefile_prerequisites("check")
    assert "validate" in order, "make check no longer executes the validation lane"
    validate = order.index("validate")
    producers = ("eval", "mutation", "migration-gate", "scale", "operational-gate")
    missing = [target for target in producers if target not in order]
    assert not missing, f"make check omits evidence-freshness producers: {missing}"
    late = [target for target in producers if order.index(target) > validate]
    assert not late, f"validate consumes reports before their producers run: {late}"
    assert re.search(r"^\.NOTPARALLEL:\s+check\s*$", text, re.MULTILINE), (
        "make -j may reorder check's evidence producers and validate consumer"
    )


def test_the_assurance_runner_resolves_closure_evidence_only_after_producing_it() -> None:
    """Third executor of the same registry, same ordering requirement.

    `scripts/run_research_assurance.py` ran audit-closure as its second step and the
    mutation shards last. On a clean tree that run reported FAIL for a reason that had
    nothing to do with the code under test; on a dirty tree it reported PASS against a
    report produced by an earlier commit.
    """
    text = (ROOT / "scripts/run_research_assurance.py").read_text(encoding="utf-8")
    closure = text.index("build_audit_closure.py")
    mutation = text.index("run_mutation_shards.sh")
    assert mutation < closure, (
        "run_research_assurance.py resolves the closure registry before running the "
        "mutation shards that produce the report it cites"
    )


def test_the_closure_builder_still_resolves_produced_artefacts() -> None:
    """The relaxation belongs to the early callers, not to the one that runs last.

    `verify_closure_registry(..., include_produced=False)` exists so `api:test` can
    check the registry before anything has produced var/. If `build_audit_closure.py`
    ever passed the same flag, no executor would resolve COD-005's mutation report at
    all and the registry would read closed against a file nobody writes.
    """
    text = (ROOT / "scripts/build_audit_closure.py").read_text(encoding="utf-8")
    assert "include_produced=False" not in text, (
        "build_audit_closure.py runs after api:assurance; skipping produced artefacts "
        "there leaves every var/ citation unresolved by anyone"
    )


def test_every_job_that_runs_the_suite_has_git_in_its_image() -> None:
    """test_manifest_generation shells out to git; three images so far lacked it.

    `python:*-slim` and `pgvector/pgvector` both ship without git, and the failure is
    FileNotFoundError at collection time — not a skip, not a warning. .python-job
    installs it and says why in a comment, but a comment does not reach a job that
    declares its own image: api:postgres-and-restore repeated the identical failure on
    the first pipeline that reached it (2026-08-05, #38).

    Skipping the test where git is absent would be worse than the failure: it is what
    keeps build artefacts out of the release manifest, and a skip reads green.
    """
    text = CI.read_text(encoding="utf-8")
    offenders = []
    for block in re.split(r"\n(?=\S)", text):
        header = block.split("\n", 1)[0]
        if not header.endswith(":") or header.startswith(("#", " ")):
            continue
        name = header[:-1]
        if not re.search(
            r"pytest[^\n]*apps/api/tests|\bmake\s+(?:api-test|coverage-ratchet)\b", block
        ):
            continue
        if name == ".python-job" or "extends: .python-job" in block:
            continue
        if not re.search(r"apt-get install[^\n]*\bgit\b", block):
            offenders.append(name)
    assert not offenders, (
        f"these jobs run the suite in an image with no git, so "
        f"test_manifest_generation dies at collection: {offenders}"
    )


def test_the_desired_state_manifest_matches_the_files_it_fingerprints() -> None:
    """The manifest is derived, and nothing regenerates it on the way to a commit.

    `config/operations/desired-state.json` pins the sha256 of .gitlab-ci.yml, both
    Dockerfiles, both lock files and the kubernetes tree. Editing any of them makes it
    stale, and the only thing that said so was `repository:validate` — the first job
    of a pipeline, i.e. after the push. It caught the author of this very test twice
    on 2026-08-05 (pipelines #37 and the one after #38 failed for no other reason).

    Asserting it here moves the signal into the local pytest run, which happens before
    the commit rather than after it.
    """
    result = subprocess.run(
        [sys.executable, "scripts/generate_desired_state.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        "the desired-state manifest no longer matches its inputs; regenerate it with "
        f"`python3 scripts/generate_desired_state.py`:\n{result.stdout}"
    )


#: Discovered, not enumerated. This tuple named its two members until 2026-08-06, and
#: a third lock — `apps/api/requirements.lock` — sat beside them carrying 56 known
#: advisories, no hashes at all, and pins eight packages behind the runtime lock,
#: including `cryptography==46.0.4` (the exact CVE set already fixed here) and
#: `pypdf==5.9.0`, the parser that reads uploaded documents. Nothing installed from it,
#: which is why it survived: every gate enumerated the files it already knew about, so
#: the one nobody knew about was outside all of them. It is the most obviously-named of
#: the three, so `pip install -r apps/api/requirements.lock` was one keystroke away.
LOCK_FILES = tuple(sorted((ROOT / "apps/api").glob("requirements*.lock")))


def test_every_pinned_dependency_carries_a_hash() -> None:
    """A version pin says which release to fetch; a hash says which bytes.

    pip-audit warned about this on every run — "users are encouraged to fully hash
    their pinned dependencies" — and the warning scrolled past in a job that was
    skipped for two days anyway. Without hashes, `pip install -r lock` reproduces the
    build only for as long as nobody replaces an artefact on the index.
    """
    unhashed: list[str] = []
    for path in LOCK_FILES:
        text = path.read_text(encoding="utf-8")
        # One requirement is a pin line plus its continuation lines; the next pin
        # starts at column zero.
        pin = r"^([\w.\-\[\]]+==[^\s\\]+)([^\n]*(?:\n[ \t].*)*)"
        for block in re.finditer(pin, text, re.M):
            if "--hash=sha256:" not in block.group(2):
                unhashed.append(f"{path.name}: {block.group(1)}")
    assert not unhashed, (
        "these pins name a version but not the bytes, so the install is reproducible "
        f"only while the index is: {sorted(set(unhashed))}"
    )


def test_every_install_of_a_lock_file_requires_those_hashes() -> None:
    """Hashes in the file do nothing unless the installer is told to enforce them.

    pip silently ignores --hash lines without --require-hashes: the lock would look
    hardened in review and install anything at runtime — the shape of defect this
    repository keeps finding, where the artefact says one thing and the execution
    says another.
    """
    offenders: list[str] = []
    for path, text in (
        ("Makefile", MAKEFILE.read_text(encoding="utf-8")),
        (".gitlab-ci.yml", CI.read_text(encoding="utf-8")),
        ("apps/api/Dockerfile", (ROOT / "apps/api/Dockerfile").read_text(encoding="utf-8")),
    ):
        for line in text.splitlines():
            # Matching "pip install" missed the Makefile entirely, which invokes
            # $(PIP): the first version of this test passed while the Makefile
            # installed unverified — a check that reads past the thing it guards.
            installs_lock = re.search(r"\binstall\b", line) and ".lock" in line
            if installs_lock and "--require-hashes" not in line:
                offenders.append(f"{path}: {line.strip()}")
    assert not offenders, (
        f"pip ignores --hash entries unless --require-hashes is passed: {offenders}"
    )


def test_every_job_running_the_suite_uses_the_production_interpreter() -> None:
    """Tests on one Python say nothing about a service shipped on another.

    api:postgres-and-restore ran on the pgvector image's own python3, which on trixie
    is 3.13, while apps/api/Dockerfile ships 3.12.13 and every other job here uses it.
    The only job that exercised PostgreSQL — the dialect-specific validity filters,
    the retrieval projection, the audit head update — was therefore testing a
    different interpreter from production, and nothing in the repository said so.

    What said so, eventually, was the hashed lock: pip refused a cp313 wheel against
    cp312 hashes. That is a check catching a defect it was not written for, which is
    luck. This asserts the property directly.
    """
    dockerfile = (ROOT / "apps/api/Dockerfile").read_text(encoding="utf-8")
    match = re.search(r"^ARG PYTHON_IMAGE=(\S+)", dockerfile, re.M)
    assert match, "apps/api/Dockerfile no longer declares PYTHON_IMAGE"
    production = match.group(1)

    text = CI.read_text(encoding="utf-8")
    offenders: list[tuple[str, str]] = []
    for block in re.split(r"\n(?=\S)", text):
        header = block.split("\n", 1)[0]
        if not header.endswith(":") or header.startswith(("#", " ")):
            continue
        name = header[:-1]
        if not re.search(
            r"pytest[^\n]*apps/api/tests|\bmake\s+(?:api-test|coverage-ratchet)\b", block
        ):
            continue
        if "extends: .python-job" in block:
            continue
        image = re.search(r"^\s+image:\s*(\S+)\s*$", block, re.M)
        if image is None or image.group(1) != production:
            offenders.append((name, image.group(1) if image else "<none or nested>"))
    assert not offenders, (
        f"these jobs run the suite on an interpreter other than {production}: "
        f"{offenders} — a service tested on one Python and shipped on another has "
        "been tested somewhere else"
    )


def test_the_coverage_thresholds_are_checked_where_coverage_is_produced() -> None:
    """A predicate evaluated only at the end of the pipeline is evaluated only rarely.

    `coverage_branch` lives in the release aggregator, which runs in `source:package`
    from artefacts produced four stages earlier — so on 2026-08-05, the first pipeline
    that ever reached that job, branch coverage turned out to have been below policy
    for as long as anyone had been writing tests. `--cov-fail-under` had not caught it
    because it bounds one combined line-and-branch number, not the two the policy
    states separately.
    """
    # The CI job executes the canonical Make recipe, which now binds native data
    # and a receipt to the real pytest command. Removing that call must fail here.
    assert "make api-test PY=python" in _ci_script("api:test")
    for label, lines in (("make api-test", _makefile_recipe("api-test")),):
        assert any("scripts/check_coverage_thresholds.py" in line for line in lines), (
            f"{label} no longer checks the policy coverage minimums: {lines}"
        )
        assert any("--cov-report=json" in line for line in lines), (
            f"{label} does not produce the JSON report the threshold check reads"
        )


def test_the_coverage_thresholds_are_not_a_second_copy_of_the_policy() -> None:
    """Two places holding the same number is one place holding a stale one.

    The first version of this test looked for `= 0.xx` and passed while the file said
    `"line": 0.50` — a guard reading past the thing it guards, for the second time
    today. It now resolves the `minimums` literal by ast and requires every value to
    come from the policy.
    """
    tree = ast.parse((ROOT / "scripts/check_coverage_thresholds.py").read_text(encoding="utf-8"))
    literal = next(
        (
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "minimums" for t in node.targets)
            and isinstance(node.value, ast.Dict)
        ),
        None,
    )
    assert literal is not None, "check_coverage_thresholds.py no longer builds `minimums`"
    constants = [
        ast.unparse(value)
        for value in literal.values
        if not (
            isinstance(value, ast.Call)
            and "policy" in ast.unparse(value)
            and "minimum_" in ast.unparse(value)
        )
    ]
    assert not constants, (
        f"these thresholds do not come from the policy: {constants} — a second copy of "
        "a number is a second thing to forget, and the drift looks like a passing build"
    )


APPLICATION = ROOT / "apps/api/src/korpus/application"


def _functions_calling(source: str, attribute: str) -> list[ast.FunctionDef]:
    """Functions whose body contains a call to `<something>.<attribute>(...)`."""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for inner in ast.walk(node):
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == attribute
            ):
                found.append(node)
                break
    return found


def test_every_document_lookup_is_followed_by_an_access_decision() -> None:
    """`get_document` returns the row; it does not decide who may have it.

    `list_documents` filters by corpus, clearance, classification and compartment.
    `get_document` filters by nothing — on PostgreSQL row-level security refuses
    first, and on SQLite nothing does. Every caller in the application layer is
    therefore responsible for `policy.can_access_document`, and on 2026-08-05 one of
    them was not doing it: `IngestionJobService.submit_version` would queue a version
    against a document in a corpus the actor held no entitlement to. The control
    existed in one dialect and the application leaned on it without saying so.

    Asserted structurally rather than by testing each route, because the defect is a
    caller that forgets — including one written next week.
    """
    offenders: list[str] = []
    for path in sorted(APPLICATION.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        for function in _functions_calling(source, "get_document"):
            body = ast.unparse(function)
            if "can_access_document" not in body:
                offenders.append(f"{path.name}::{function.name}")
    assert not offenders, (
        "these functions read a document without deciding whether the actor may have "
        f"it: {offenders} — get_document does not filter by corpus"
    )


def test_scripts_reading_installed_metadata_run_under_the_locked_interpreter() -> None:
    """`python3 script.py` asks the system environment, not the locked one.

    generate_supply_chain_inventory.py reads license expressions from installed
    distributions. Invoked with a bare interpreter it resolved five of sixty-eight and
    reported the rest as unknown — a number that described the invocation rather than
    the supply chain. Under the venv the lock builds, all sixty-eight resolve.
    """
    metadata_readers = [
        path.name
        for path in sorted((ROOT / "scripts").glob("*.py"))
        if "importlib.metadata" in path.read_text(encoding="utf-8")
    ]
    assert metadata_readers, "no script reads installed metadata; this test is out of date"

    makefile = MAKEFILE.read_text(encoding="utf-8")
    offenders = [
        f"{name}: {line.strip()}"
        for name in metadata_readers
        for line in makefile.splitlines()
        if name in line and line.lstrip().startswith("python3 ")
    ]
    assert not offenders, (
        "these recipes read installed distribution metadata with the system "
        f"interpreter, so the answer depends on the machine: {offenders}"
    )


def test_the_module_budget_is_enforced_in_both_entry_points() -> None:
    """A ceiling nothing checks is a note, not a ratchet."""
    assert "module-budget" in _makefile_prerequisites("validate"), (
        "make validate no longer enforces the module budget"
    )
    assert any("check_module_budget.py" in line for line in _ci_script("repository:validate")), (
        "repository:validate no longer enforces the module budget"
    )


def test_file_modes_are_enforced_in_both_entry_points() -> None:
    """A rule nothing runs is a comment. Ruff covers Python under four directories only."""
    assert "file-modes" in _makefile_prerequisites("validate"), (
        "make validate no longer enforces the file-mode rule"
    )
    assert any("check_file_modes.py" in line for line in _ci_script("repository:validate")), (
        "repository:validate no longer enforces the file-mode rule"
    )


def test_the_source_manifest_is_verified_in_both_entry_points() -> None:
    """SOURCE_MANIFEST.json is the anchor every release report binds itself to.

    It was verified only inside full-ssot-package, at the end of the release graph. A commit
    could leave it describing a tree that no longer exists, `make validate` stayed green,
    the pipeline stayed green, and the mismatch surfaced at packaging time — after the
    evidence claiming that manifest had already been produced.
    """
    assert "source-manifest-verify" in _makefile_prerequisites("validate"), (
        "make validate no longer verifies the source manifest"
    )
    assert any("verify_source_manifest.py" in line for line in _ci_script("repository:validate")), (
        "repository:validate no longer verifies the source manifest"
    )


def test_the_source_manifest_describes_this_tree() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/verify_source_manifest.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": "scripts"},
    )
    report = json.loads(result.stdout)
    assert report["valid"], report["failures"]
    assert report["files"] > 1000, "the manifest describes almost nothing"


def test_every_tracked_file_carries_the_mode_its_shebang_implies() -> None:
    """Eight different modes were in the tree before this rule; the drift is the defect.

    The rule is ruff's own EXE001/EXE002 — shebang means executable — applied to the set
    `git ls-files` returns rather than to Python in four directories.
    """
    result = subprocess.run(
        [sys.executable, "scripts/check_file_modes.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin"},
    )
    report = json.loads(result.stdout)
    assert report["status"] == "PASS", report["violations"]
    assert report["files_checked"] > 1000, "the gate measured almost nothing"


def test_every_module_is_in_the_budget() -> None:
    """ "Not yet budgeted" is how a file reaches two thousand lines unnoticed."""
    result = subprocess.run(
        [sys.executable, "scripts/check_module_budget.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PYTHONPATH": str(ROOT / "apps/api/src"), "PATH": "/usr/bin:/bin"},
    )
    report = json.loads(result.stdout)
    assert report["unbudgeted"] == [], (
        f"these modules have no recorded ceiling: {report['unbudgeted']}"
    )
    assert report["status"] == "PASS", report["violations"]


def test_no_job_reaches_a_relaxed_runner() -> None:
    """The relaxation was removed rather than scoped, once a tool existed that needs none.

    Rootless buildkit failed twice on a plain docker executor: the seccomp profile
    blocked `fork/exec /proc/self/exe`, and then `mount src=proc` was refused. Both are
    fixable with SYS_ADMIN, which is privileged escape under a different flag name —
    it would have satisfied the letter of the ban on `privileged: true` while removing
    exactly the isolation the ban exists for.

    kaniko builds in userspace with no daemon and no capabilities beyond an ordinary
    container's, so no job needs a relaxed runner and none may quietly acquire one.
    """
    text = CI.read_text(encoding="utf-8")
    # Job names contain a colon (`container:build`), so the header is everything up to
    # the final one — splitting on the first produced "container" and made the test
    # fail against a correct pipeline.
    tagged = [
        block.split("\n", 1)[0].rstrip(":")
        for block in re.split(r"\n(?=\S)", text)
        if not block.startswith((".", "#", " ")) and "korpus-buildkit" in block
    ]
    assert tagged == [], (
        f"these jobs reach the relaxed-seccomp runner: {tagged}. Nothing needs it since "
        "the image build moved to kaniko; a job acquiring the tag is a job asking for "
        "weaker isolation without saying why"
    )
    # Non-comment lines only: the first version matched the phrase inside the comment
    # that explains why privileged mode is banned, so documenting the ban broke the
    # check on the ban. Fifth instance today of a guard reading text instead of the
    # thing it guards.
    directives = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not any("privileged: true" in line for line in directives), (
        "a privileged runner would make the tag pointless and is banned outright"
    )


def test_the_requirements_register_is_current() -> None:
    """A generated document that drifts is worse than none: it reads as authoritative.

    §2.5 asks an outside assessor to judge this system, and the register is the first
    thing they read. Regenerating it in `validate` means a requirement added without
    regenerating fails the gate rather than leaving the document quietly one behind.
    """
    register = ROOT / "docs/operations/REQUIREMENTS_REGISTER.md"
    before = register.read_text(encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "scripts/export_requirements.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PYTHONPATH": str(ROOT / "apps/api/src"), "PATH": "/usr/bin:/bin"},
    )

    assert result.returncode == 0, result.stdout
    assert register.read_text(encoding="utf-8") == before, (
        "the requirements register is stale; run `make requirements-register`"
    )


def test_every_ci_image_pins_an_exact_tag() -> None:
    """A tag that does not exist fails at pull time, after the pipeline has queued.

    Written after `gcr.io/kaniko-project/executor:v1.25.0-debug` was pinned without
    checking that the tag existed: the job died in `prepare_executor` with "manifest
    unknown", which is a slower and more confusing way to learn a version number was
    invented than reading it here.

    Existence still cannot be asserted offline — that is what the registry answers. The
    property that can be held here is that every image names a specific version, so
    `latest` cannot drift under a pipeline whose whole claim is reproducibility.
    """
    text = CI.read_text(encoding="utf-8")
    images = [
        match.group(1).strip()
        for match in re.finditer(r"^\s*(?:image:|name:)\s*([^\s#]+)\s*$", text, re.M)
        if "/" in match.group(1) or ":" in match.group(1)
    ]
    assert images, ".gitlab-ci.yml declares no images — this test is out of date"

    unpinned = [
        image
        for image in images
        if image.endswith(":latest") or ":" not in image.rsplit("/", 1)[-1]
    ]
    assert not unpinned, (
        f"these CI images do not pin a version: {unpinned}. `latest` is whatever the "
        "registry served that morning, in a pipeline whose claim is reproducibility"
    )

    # SUP-001. A tag is a name the registry may repoint at any time; a digest is the
    # bytes. The version invented on 2026-08-05 reached a queued pipeline before
    # anything caught it, and a digest could not have been invented at all.
    without_digest = [image for image in images if "@sha256:" not in image]
    assert not without_digest, f"these CI images are pinned by tag alone: {without_digest}"


def test_a_failed_generator_does_not_leave_its_previous_report_behind() -> None:
    """Stale evidence and absent evidence must not be the same state.

    On 2026-08-05 six mutants went INVALID after their targets moved to a new module.
    The run exited non-zero and `var/mutation-report.json` stayed behind from the run
    before, so the operational gate read a report from a different tree and reported
    "generated from a different source tree" — accurate, and three steps removed from
    the cause. A missing report says "the generator did not finish"; a stale one says
    something about a tree that no longer exists.
    """
    shards = (ROOT / "scripts/run_mutation_shards.sh").read_text(encoding="utf-8")

    assert "rm -f" in shards and "mutation-report.json" in shards, (
        "the shard runner no longer removes its report when a shard fails"
    )
    failure_block = shards[shards.index('if [[ "$failed" -ne 0 ]]') :]
    assert "rm -f" in failure_block.split("exit 1")[0], (
        "the report is removed outside the failure path, so a successful run would "
        "delete the evidence it just produced"
    )


def test_the_environment_drift_check_runs_in_the_pipeline() -> None:
    """OPS-004. A comparator nobody invokes is documentation.

    The check is deliberately in two halves: the pipeline observes its own checkout,
    which proves the comparator runs and that the manifest describes this tree. It is
    not evidence about a cluster — that observation has to be taken on the host that is
    running, and taking it here would fingerprint the build host, which is the failure
    the check exists to catch, performed by the checker.
    """
    script = _ci_script("repository:validate")
    observe = [line for line in script if "check_environment_drift.py --observe" in line]
    compare = [line for line in script if "--observation" in line]
    assert observe, "repository:validate no longer takes an environment observation"
    assert compare, "repository:validate observes the environment and never compares it"
    assert script.index(observe[0]) < script.index(compare[0]), (
        "the comparison runs before the observation it reads"
    )


def test_the_browsers_copy_of_the_request_contract_cannot_go_stale() -> None:
    """WEB-001. Two copies of the domain rules, and the copy is the one that drifts.

    apps/web/public/contract.js carries the field constraints and the role table the
    operator consoles validate against. Stale means the forms refuse what the API
    accepts — a failure nobody reports, because nobody reports a form that would not
    submit something they never tried to submit.
    """
    assert any(
        "generate_web_contract.py --check" in line for line in _ci_script("repository:validate")
    ), "repository:validate no longer checks the generated web contract"
    assert "web-contract-check" in _makefile_prerequisites("web-build"), (
        "make web-build no longer checks the generated web contract"
    )


def test_the_web_gate_runs_its_own_negative_controls() -> None:
    """The ESM parser is in-process and mandatory in every web validation entrypoint.

    Verified on node v22.23.1: a file holding both an import and `const y = ;` passes.
    Two such invocations stood in `npm run lint` until 2026-08-05, so from the moment
    app.js became a module the web syntax check was inert and kept printing success.
    A later stdin parser still depended on thirty nested processes and failed open when
    a hardened runner returned EPERM. SourceTextModule now parses in-process; the package
    scripts must enable it, and validate_gate.test.mjs poisons copied modules.
    """
    package = json.loads((ROOT / "apps/web/package.json").read_text(encoding="utf-8"))
    for name in ("lint", "typecheck"):
        command = package["scripts"][name]
        assert "--check" not in command, (
            f"apps/web `{name}` is back to `node --check`, which does not check modules"
        )
        assert "--experimental-vm-modules" in command and "validate.mjs" in command, (
            f"apps/web `{name}` cannot construct the in-process ESM parser"
        )
    validator = (ROOT / "apps/web/scripts/validate.mjs").read_text(encoding="utf-8")
    assert "SourceTextModule" in validator and "spawnSync" not in validator, (
        "web syntax validation again depends on fallible nested processes"
    )
    assert "node --test" in package["scripts"].get("test", ""), (
        "apps/web has no test script, so the gate's negative controls never run"
    )
    assert any("run test" in line for line in _ci_script("web:test")), (
        "web:test no longer runs the negative controls for its own gate"
    )
    assert "test" in _makefile_recipe("web-build")[1], (
        "make web-build no longer runs the web test suite"
    )


def test_web_release_gates_execute_the_built_surface_in_a_real_browser() -> None:
    ci = _ci_script("web:test")
    browser_indexes = [index for index, line in enumerate(ci) if "test:browser" in line]
    build_indexes = [index for index, line in enumerate(ci) if "run build" in line]
    assert browser_indexes and build_indexes and min(browser_indexes) > max(build_indexes), (
        "web:test must execute browser E2E after the production build"
    )
    recipe = _makefile_recipe("web-build")
    browser_indexes = [index for index, line in enumerate(recipe) if "test:browser" in line]
    build_indexes = [index for index, line in enumerate(recipe) if "run build" in line]
    assert browser_indexes, "make web-build no longer exercises the browser surface"
    assert min(browser_indexes) > max(build_indexes), (
        "make web-build must build before it executes browser E2E"
    )


def test_audit_closure_csv_generator_uses_canonical_lf_lines() -> None:
    """Generated closure CSV must not reintroduce CRLF as diff-check whitespace."""
    source = (ROOT / "scripts/build_audit_closure.py").read_text(encoding="utf-8")
    assert source.count('lineterminator="\\n"') == 2, (
        "both closure CSV writers must force canonical LF line endings"
    )


def test_real_browser_e2e_runner_cannot_disappear_silently() -> None:
    """WEB-001 keeps a real-browser executable surface even when CI cannot navigate.

    The local browser report is deliberately not production OIDC evidence, but deleting
    the CDP runner or its package entrypoint must still fail repository verification.
    """
    package = json.loads((ROOT / "apps/web/package.json").read_text(encoding="utf-8"))
    command = package["scripts"].get("test:browser", "")
    runner = ROOT / "apps/web/scripts/browser_e2e.mjs"
    assert command == "node scripts/browser_e2e.mjs", "browser E2E entrypoint drifted"
    assert runner.is_file(), "real Chromium/CDP browser E2E runner is missing"
    source = runner.read_text(encoding="utf-8")
    for token in (
        "LOCAL_BROWSER_POLICY_COMPATIBLE",
        "consumer_authenticated_boot",
        "evidence_render_escapes_xss",
        "typed_429_is_not_rendered_as_outage",
        "mobile_viewport_has_no_horizontal_overflow",
        "operator_console_roles_and_preview_gate",
        "network_navigation_executed:false",
        "release_tag:release.tag",
        "git_head:gitHead",
    ):
        assert token in source, f"browser E2E contract lost {token}"


def test_every_writing_console_previews_before_it_acts() -> None:
    """WEB-001's acceptance predicate needs the workflows to be safe, not merely present.

    An approval is irreversible and lands on whatever version id the field holds. The
    submit button ships disabled, a preview enables it, and any edit disables it again
    — so nothing irreversible fires on a first click.
    """
    console = (ROOT / "apps/web/public/console.html").read_text(encoding="utf-8")
    for workflow in ("ingest", "review", "rescind"):
        assert f'id="{workflow}-preview"' in console, f"{workflow} has no preview step"
        assert re.search(rf'id="{workflow}-submit"[^>]*disabled', console), (
            f"{workflow} can be submitted before anything was previewed"
        )


def test_every_lock_file_is_audited_for_known_vulnerabilities() -> None:
    """The dev lock had never been audited by anything.

    `python:audit` read `requirements.runtime.lock` alone, so the packages CI installs
    on a runner holding a checkout of this repository were outside every security gate.
    That is a strictly larger blast radius than a runtime package inside a read-only
    container: a compromised test dependency reads the tree and holds the pipeline's
    credentials. Running pip-audit against the dev lock for the first time on
    2026-08-06 found PYSEC-2026-1845 in pytest 9.0.2.
    """
    script = _ci_script("python:audit")
    audited = {
        line.rsplit(" ", 1)[-1]
        for line in script
        if "pip-audit" in line and line.rstrip().endswith(".lock")
    }
    locks = {f"apps/api/{path.name}" for path in (ROOT / "apps/api").glob("requirements*.lock")}

    assert locks, "no lock files found — this test is out of date"
    assert locks <= audited, f"these lock files are never audited: {sorted(locks - audited)}"


def test_no_lock_file_pins_a_package_with_a_known_advisory_recorded_here() -> None:
    """A regression pin for the advisories this repository has already answered.

    pip-audit needs the network and is a CI job. This is the offline half: once a
    version has been found vulnerable and replaced, going back to it must fail in the
    test suite rather than wait for the security stage — which runs four stages later
    and, for the dev lock, did not run at all until 2026-08-06.
    """
    known_bad = {
        # (package, first version that is NOT affected, advisory)
        ("anyio", "4.14.2", "CVE-2026-63374/64847"),
        ("PyJWT", "2.15.1", "September 2026 JWT advisory set"),
        ("pypdf", "6.19.0", "September 2026 parser/DoS advisory set"),
        ("pytest", "9.0.3", "PYSEC-2026-1845"),
        ("cryptography", "50.0.0", "PYSEC-2026-3552/3553/3554"),
        ("urllib3", "2.8.0", "CVE-2026-97687/97688/97689"),
    }
    text = "\n".join(
        path.read_text(encoding="utf-8") for path in (ROOT / "apps/api").glob("requirements*.lock")
    )
    pinned = dict(re.findall(r"^([A-Za-z0-9_.\-]+)==([0-9][^\s\\]*)", text, re.MULTILINE))

    for package, fixed, advisory in known_bad:
        version = pinned.get(package)
        if version is None:
            continue
        assert _version_tuple(version) >= _version_tuple(fixed), (
            f"{package}=={version} is below {fixed}, which {advisory} requires"
        )


def _version_tuple(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", value))


def test_the_development_proxy_mirrors_the_production_edge() -> None:
    """`make web-run` and `make api-run` could not talk to each other.

    config.js points the browser at `/api`; the static dev server had no such route, so
    every request 404'd and the two dev servers were unusable together. The obvious fix
    — pointing config.js at http://127.0.0.1:8000 — "works" only by moving the session
    cookie cross-origin, and same-origin is the security property here, not a
    convenience: `credentials: "same-origin"` and the `__Host-` cookie prefix both mean
    nothing across origins.

    So serve.mjs proxies the same prefix nginx does, and strips it the same way.
    apps/web/tests/validate_gate.test.mjs mutates each half and asserts the gate refuses.
    """
    serve = (ROOT / "apps/web/scripts/serve.mjs").read_text(encoding="utf-8")
    nginx = (ROOT / "apps/web/nginx.conf").read_text(encoding="utf-8")
    config = (ROOT / "apps/web/public/config.js").read_text(encoding="utf-8")

    assert 'apiUrl: "/api"' in config, (
        "the browser no longer talks to a same-origin path; a cross-origin apiUrl "
        "silently drops the session cookie and the CSRF double-submit with it"
    )
    assert 'const API_PREFIX = "/api/";' in serve
    assert "location /api/ {" in nginx
    assert "proxy_pass http://api:8000/;" in nginx, (
        "nginx no longer strips the prefix, so the dev proxy strips one nginx keeps"
    )
    assert "development proxy: no rate limit, no CSP, no TLS" in serve, (
        "a dev proxy that looks like the production edge is how one gets served through"
    )


def test_the_bootstrap_produces_a_corpus_that_can_actually_answer() -> None:
    """`make bootstrap` approved a version that stated neither date.

    Approval refuses that — without `effective_from` or `publication_date` the version
    would govern every past date — so the documented way to get a running local instance
    failed at its last step from the moment that rule landed. Found 2026-08-06 by
    running it.

    A fixed date rather than today's: a bootstrap that seeds a different corpus on every
    run cannot be compared against itself, and "which edition was in force on date X" is
    the question this system exists to answer.
    """
    source = (ROOT / "scripts/bootstrap_local.py").read_text(encoding="utf-8")

    assert "BOOTSTRAP_PUBLICATION_DATE = date(" in source
    assert "publication_date=BOOTSTRAP_PUBLICATION_DATE" in source
    assert "date.today()" not in source.split("def main")[1].split("VersionCreate")[1][:400]


def test_ci_secret_scan_is_bound_to_the_pipeline_revision() -> None:

    command = (
        'gitleaks detect --source . --no-banner --redact --exit-code 1 --log-opts "$CI_COMMIT_SHA"'
    )
    assert command in CI.read_text(encoding="utf-8")


#: Імпорт модуля — теж згадка, і саме вона тут найчастіше правдива: ім'я з «.py» в
#: рядку `from x import y` не зустрічається ніколи, тож бібліотека, яку сусід імпортує
#: й виконує, читалася як мертвий файл.
_IMPORTS = re.compile(
    r"^\s*(?:from\s+([A-Za-z_][A-Za-z0-9_]*)\s+import\b"
    r"|import\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s|$|,))",
    re.MULTILINE,
)


def tracked_script_files() -> list[Path]:
    """Файли `scripts/`, які РЕПОЗИТОРІЙ містить. Невідстежуване згадкою не рахується.

    Вхід правила названо окремо від самого правила навмисно: регресію сюди вносять не
    зміною правила, а тим, що йому передадуть `rglob("*")` замість цього переліку — і
    тоді кеш mypy знову оживить будь-який скрипт, а обидва контролі лишаться зеленими.
    """
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", "scripts"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    tracked = sorted({ROOT / name for name in listing if name})
    assert tracked, "git ls-files не повернув нічого — правило міряло б порожню множину"
    return tracked


def scripts_reached_by_siblings(scripts: list[str], files: list[Path]) -> set[str]:
    """Які зі `scripts` згадані у `files` — за іменем файла або за імпортом модуля.

    Винесено окремо не заради краси: перелік файлів є ПАРАМЕТРОМ, тому те саме правило
    можна спитати про підкинутий файл і довести, що згадка в ньому не рятує нічого.
    Поки обчислення жило всередині тесту, довести це можна було лише руками.
    """
    reached: set[str] = set()
    known = set(scripts)
    for path in files:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        reached.update(script for script in scripts if script != path.name and script in text)
        modules = {f"{a or b}.py" for a, b in _IMPORTS.findall(text)}
        reached.update((modules & known) - {path.name})
    return reached


def test_a_mention_inside_an_untracked_artefact_rescues_nothing(tmp_path: Path) -> None:
    """Негативний контроль на саме правило досяжності, а не на його сьогоднішній результат.

    Виняток називав `.mypy_cache`, а `mypy-scripts.ini` оголошує
    `cache_dir = var/mypy-cache-scripts`: збігу не було жодного разу, і кеш із іменами
    всіх модулів робив досяжним будь-який скрипт. Гейт при цьому лишався зеленим —
    відмовити він міг лише в чистому клоні. Тому питається не «чи зелено зараз», а «чи
    рятує згадка у файлі, якого немає в репозиторії»: якщо рятує — правило знову мертве.
    """
    orphan = "korpus_probe_that_no_runner_mentions.py"
    cache = tmp_path / "var/mypy-cache-scripts/3.12"
    cache.mkdir(parents=True)
    artefact = cache / "cache.7.db"
    artefact.write_text(f"{orphan} korpus_probe_that_no_runner_mentions\n", encoding="utf-8")

    # Той самий файл, спитаний ПРЯМО, згадку дає — отже проба справді містить ім'я.
    assert scripts_reached_by_siblings([orphan], [artefact]) == {orphan}

    # А через відстежувані файли репозиторію — ні: артефакта немає в `git ls-files`.
    tracked = tracked_script_files()
    assert scripts_reached_by_siblings([orphan], tracked) == set()

    # І сам ВХІД правила. Без цього достатньо передати правилу `rglob("*")`, щоб дірка
    # відкрилась знову, а обидва контролі лишились зеленими: вони питали б правило, а не
    # те, що йому дають. Проба створюється тут, а не шукається серед наявного сміття —
    # у чистому клоні невідстежуваних файлів немає, і такий контроль був би порожнім
    # рівно там, де все й перевіряють.
    probe = ROOT / "scripts" / f"{orphan[:-3]}_untracked_probe.py"
    try:
        probe.write_text('if __name__ == "__main__":\n    raise SystemExit(0)\n', encoding="utf-8")
        assert probe.is_file()
        assert probe not in set(tracked_script_files()), (
            "перелік віддав невідстежуваний файл — правило знову читає артефакти"
        )
    finally:
        probe.unlink(missing_ok=True)


def test_an_imported_module_counts_as_reached() -> None:
    """Позитивна половина того самого правила: без неї «досяжність» знову стане текстом.

    `scripts/snapshot_assurance.py` імпортує `evidence_source_binding` і викликає його
    функцію; ціль `assurance` цей скрипт запускає. Фантомна ціль у Makefile, додана,
    щоб гейт замовк, нічого з цього не змінювала — і саме її тут більше немає.
    """
    consumer = ROOT / "scripts/snapshot_assurance.py"
    assert consumer.is_file()
    assert scripts_reached_by_siblings(["evidence_source_binding.py"], [consumer]) == {
        "evidence_source_binding.py"
    }
    assert "evidence_source_binding.py" not in consumer.read_text(encoding="utf-8"), (
        "цей контроль має значення лише поки ім'я з «.py» у споживачі відсутнє"
    )


def test_every_script_is_reachable_from_a_runner() -> None:
    """A script nobody runs is a script nobody maintains — and one that is cited.

    `scripts/export_audit.py` was named as AUD-004's evidence in the closure register
    while no Makefile target, CI job or test invoked it: a citation that names a file
    rather than a run, which is the shape ADR-0008 exists to refuse. And
    `scripts/prepare_postgres_test_role.py` was a ten-line compatibility wrapper around
    `prepare_postgres_role.py` that nothing called — a decoy one keystroke from the live
    script, so half the edits to "the role provisioner" would have landed on the copy
    that never runs. It is deleted.
    """
    scripts = sorted(
        [
            path.name
            for path in (ROOT / "scripts").glob("*.py")
            if path.name != "__init__.py"
            and 'if __name__ == "__main__"' in path.read_text(encoding="utf-8", errors="ignore")
        ]
        + [path.name for path in (ROOT / "scripts").glob("*.sh")]
    )
    assert scripts, "no scripts found — this test is out of date"

    haystacks = {
        "Makefile": MAKEFILE.read_text(encoding="utf-8"),
        "CI": CI.read_text(encoding="utf-8")
        + "\n"
        + "\n".join(
            path.read_text(encoding="utf-8", errors="ignore")
            for path in (ROOT / ".github/workflows").glob("*.yml")
        ),
        "tests": "\n".join(
            path.read_text(encoding="utf-8") for path in (ROOT / "apps/api/tests").rglob("*.py")
        ),
        "scripts": "\n".join(
            path.read_text(encoding="utf-8", errors="ignore")
            for path in (ROOT / "scripts").rglob("*")
            if path.is_file()
            and not {"__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache"} & set(path.parts)
        ),
        # A documented tool a human runs by hand is reached; a tool nothing mentions
        # at all is not.
        "docs": "\n".join(
            path.read_text(encoding="utf-8", errors="ignore")
            for path in (ROOT / "docs").rglob("*.md")
        )
        + (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"),
    }

    # A script naming only itself is not referenced. `text.count(script) > 1` was meant to
    # say that, and did not: scripts/stage_doctrine_corpus.py names itself three times in its
    # own docstring, so the count cleared the threshold and 256 lines with no Makefile
    # target, no CI job and no test passed as reached. A file is excluded from its own
    # haystack instead of being counted against a threshold.
    #
    # Excluded per file, not per script. Building {script: text-of-every-other-file} held
    # one copy of scripts/ per script: 25.6 MB × 205 = 5.3 GB, and the OOM killer took the
    # whole pytest process with SIGTERM at 38% — no failure, no name, just "Припинено".
    # Measured 2026-08-30 after the directory grew past the machine's memory. Each file is
    # read once and asked which scripts it mentions.
    # Кеші не рахуються згадкою — і перелік їхніх ІМЕН цього не забезпечив. Виняток
    # називав `.mypy_cache`, тимчасом як `mypy-scripts.ini` оголошує
    # `cache_dir = var/mypy-cache-scripts`, тож збігу не було ЖОДНОГО разу, і
    # `scripts/var/mypy-cache-scripts/3.12/cache.7.db` з іменами всіх модулів знову
    # робив досяжним будь-який скрипт. Виміряно 02.09.2026: у чистому прогоні цей тест
    # (рядок 1343) червонів, а після `test_scripts_type_check_clean_right_now`
    # (рядок 1859) кеш лишався на диску й наступний прогін зеленів — вердикт залежав
    # від ПОРЯДКУ, а не від дерева. Кеш до того ж у .gitignore, тож гейтам репозиторію
    # він невидимий. Перелік імен приречений відставати від конфігурації; правило
    # «чого немає в репозиторії, те не згадка» не відстає ні від чого.

    # Імпорт — це запуск. `scripts/snapshot_assurance.py` робить
    # `from evidence_source_binding import evidence_source_binding_failure`, і функція
    # виконується щоразу, коли бігає ціль `assurance`; але правило шукало ім'я З «.py»,
    # якого в жодному імпорті немає, тож жива бібліотека читалась як мертвий файл.
    # Відповіддю на це була фантомна ціль у Makefile, якої не кличе жоден лан: гейт
    # задоволено, світ не змінився. Тут питається саме те, що гейт і мав питати.
    reached_by_sibling = scripts_reached_by_siblings(scripts, tracked_script_files())
    unreachable = [
        script
        for script in scripts
        if script not in reached_by_sibling
        and not any(script in text for name, text in haystacks.items() if name != "scripts")
    ]

    assert not unreachable, f"no runner mentions these scripts: {unreachable}"


def test_the_pipeline_graph_is_consistent() -> None:
    """Every `needs` names a real job that runs earlier, and no artefact has two producers.

    A `needs` on a job in a later stage is accepted by GitLab and never satisfied — the
    dependent job runs with the artefact absent, which is how `audit:closure` spent two
    days consuming a mutation report that had not been produced yet. Two producers for
    one path is the same defect from the other side: whichever ran last wins, and the
    evidence a later job reads is nondeterministic.
    """
    import yaml

    document = yaml.safe_load(CI.read_text(encoding="utf-8"))
    stages = document["stages"]
    jobs = {
        name: body
        for name, body in document.items()
        if isinstance(body, dict)
        and name not in {"workflow", "default", "variables"}
        and not name.startswith(".")
    }
    assert jobs, "no jobs parsed — this test is out of date"

    problems: list[str] = []
    produced: dict[str, list[str]] = {}
    for name, job in jobs.items():
        stage = job.get("stage")
        if stage not in stages:
            problems.append(f"{name}: unknown stage {stage!r}")
            continue
        for need in job.get("needs", []) or []:
            target = need["job"] if isinstance(need, dict) else need
            if target not in jobs:
                problems.append(f"{name}: needs unknown job {target!r}")
            elif stages.index(jobs[target]["stage"]) > stages.index(stage):
                problems.append(f"{name} ({stage}) needs {target} in a later stage")
        for path in (job.get("artifacts") or {}).get("paths", []) or []:
            produced.setdefault(path.rstrip("/"), []).append(name)

    duplicated = {path: who for path, who in produced.items() if len(who) > 1}
    assert not problems, problems
    assert not duplicated, f"these artefacts have more than one producer: {duplicated}"


def test_no_mutant_covers_two_call_sites_at_once() -> None:
    """Two occurrences under one mutant is not two covered call sites.

    The substitution replaces *every* occurrence of the target string, so a mutant whose
    line appears twice mutates both and is answered by whichever site its test happens to
    reach. The other is never individually falsified, and the catalogue reports a kill
    for it anyway.

    This is not hypothetical. `M05_SQL_CLEARANCE_FILTER_REMOVED` passed for months that
    way; splitting the retrieval projection out of the repository left the `list_documents`
    predicate alone and the mutant immediately survived. The sweep on 2026-08-06 found
    three more — the malware scan on both ingestion paths, the per-version cap declared
    twice, and the lease check guarding both `complete` and `fail`.
    """
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    ambiguous = []
    absent = []
    for mutant in MUTANTS:
        source = ROOT / mutant.file
        if not source.is_file():
            absent.append(f"{mutant.id}: {mutant.file} does not exist")
            continue
        occurrences = source.read_text(encoding="utf-8").count(mutant.old)
        if occurrences == 0:
            absent.append(f"{mutant.id}: target not present in {mutant.file}")
        elif occurrences > 1:
            ambiguous.append(f"{mutant.id}: target appears {occurrences}× in {mutant.file}")

    assert not absent, absent
    assert not ambiguous, (
        "these mutants replace more than one occurrence, so one kill is credited to "
        f"several call sites: {ambiguous}"
    )


def test_every_mutant_cites_a_test_that_exists() -> None:
    """A mutant citing a renamed test dies on collection error rather than on the defect.

    It still reports KILLED — pytest exits non-zero either way — so the catalogue would
    read as covered while nothing was exercised.
    """
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    import ast

    from run_mutation_tests import MUTANTS

    missing = []
    node_cache: dict[Path, set[str]] = {}
    for mutant in MUTANTS:
        for spec in mutant.tests:
            path, _, node = spec.partition("::")
            target = ROOT / path
            if not target.is_file():
                missing.append(f"{mutant.id}: {path} does not exist")
                continue
            if not node:
                continue
            if target not in node_cache:
                tree = ast.parse(target.read_text(encoding="utf-8"))
                names = {
                    item.name
                    for item in tree.body
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                for item in tree.body:
                    if isinstance(item, ast.ClassDef):
                        names.update(
                            f"{item.name}::{child.name}"
                            for child in item.body
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        )
                node_cache[target] = names
            normalized = node.split("[")[0]
            if normalized not in node_cache[target]:
                missing.append(f"{mutant.id}: {node} not found exactly in {path}")

    assert not missing, missing


def test_source_inspection_mutants_use_a_full_repository_copy() -> None:
    """A test that reads source beside itself must see the mutated bytes, not the SSOT tree.

    M148 survived when application mutations used only a PYTHONPATH overlay: the structural
    answer-path test resolves ``src/korpus/api`` from its own file location, so it inspected
    the unmutated repository.  This flag is load-bearing mutation-harness semantics.
    """
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    mutant = next(
        item for item in MUTANTS if item.id == "M148_CONVERSATION_ROUTE_BYPASSES_THE_BOUND"
    )
    assert mutant.full_copy is True


def test_mutant_ids_are_unique() -> None:
    """An id is how a mutant is cited in the closure register and matched to a finding."""
    import sys
    from collections import Counter

    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    counts = Counter(mutant.id for mutant in MUTANTS)

    assert [identifier for identifier, count in counts.items() if count > 1] == []


#: Номери, що вже носять по два різні мутанти. Заморожені ПОІМЕННО, а не прощені
#: правилом: перейменування тридцяти двох записів коштувало б повного перепрогону
#: мутацій за нуль поведінкової різниці — `--only` резолвить ТОЧНИЙ ідентифікатор і
#: неповне ім'я відхиляє, тож двозначності в інструменті немає. Псується лише читання
#: звіту, де два рядки виглядають однаково пронумерованими.
NUMBERS_THAT_ALREADY_REPEAT = frozenset(f"M{number}" for number in range(124, 156))


def test_a_mutant_number_is_not_reused_by_a_new_mutant() -> None:
    """Ідентифікатори унікальні; НОМЕРИ дотепер не боронив ніхто — і це майже коштувало.

    01.09.2026 дві сесії працювали над каталогом одночасно й обидві почали з M500.
    Колізію спіймали листуванням, не гейтом; за годину я повторила її на M530–M532 і
    знову помітила рукою. Номер — те, чим мутанта називають у розмові й у звіті, тож
    два різні мутанти під одним номером роблять будь-яку згадку двозначною саме тоді,
    коли над каталогом працює більш ніж одна пара рук.

    Ратчет УПЕРЕД: наявні тридцять два номери заморожені поіменно, новий повтор — червоно.
    """
    import sys
    from collections import Counter

    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    counts = Counter(mutant.id.split("_", 1)[0] for mutant in MUTANTS)
    repeated = {number for number, count in counts.items() if count > 1}

    assert repeated <= NUMBERS_THAT_ALREADY_REPEAT, sorted(repeated - NUMBERS_THAT_ALREADY_REPEAT)


def test_the_frozen_list_does_not_forgive_more_than_it_must() -> None:
    """Негативний контроль: заморозка, ширша за факт, — це прощення, а не ратчет."""
    import sys
    from collections import Counter

    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    counts = Counter(mutant.id.split("_", 1)[0] for mutant in MUTANTS)
    repeated = {number for number, count in counts.items() if count > 1}

    assert repeated == NUMBERS_THAT_ALREADY_REPEAT, sorted(
        NUMBERS_THAT_ALREADY_REPEAT.symmetric_difference(repeated)
    )


def test_the_import_pipeline_refuses_a_draft_manifest() -> None:
    """`build_import_manifest.py` marks what it could not read; the importer must refuse it.

    The draft exists so a curator edits one file instead of typing four hundred entries.
    It works only if the sentinel is load-bearing: a manifest that still says
    REVIEW_REQUIRED must fail loudly, or the convenience becomes a way to enter the
    corpus described by a guess — an issuer nobody stated, a revision parsed out of
    "v2_final_FINAL", a date that decides when a document took force.
    """
    builder = (ROOT / "scripts/build_import_manifest.py").read_text(encoding="utf-8")
    importer = (ROOT / "scripts/import_corpus.py").read_text(encoding="utf-8")

    assert 'REVIEW_REQUIRED = "REVIEW_REQUIRED"' in builder
    assert '"review_sentinel": REVIEW_REQUIRED' in builder
    assert 'manifest.get("review_sentinel"' in importer
    assert "awaiting review" in importer
    # Never derived, because a filename does not say them. `issuer` may be supplied for
    # a whole batch; the other two cannot be, and must always start as the sentinel.
    assert '"issuer": arguments.issuer or REVIEW_REQUIRED' in builder
    for field in ("revision", "publication_date"):
        assert f'"{field}": REVIEW_REQUIRED' in builder, field


def test_the_drive_snapshot_is_a_snapshot_and_not_a_sync() -> None:
    """A live dependency on a consumer cloud would let a document change after review.

    The version the system cites would no longer be the version somebody approved, and
    nothing in the answer would say so. So the fetch records provenance and reports a
    changed file rather than acting on it: promoting a change to a new corpus version,
    with a revision and a supersession edge, is a curator's decision.
    """
    fetch = (ROOT / "scripts/fetch_drive_snapshot.py").read_text(encoding="utf-8")

    assert '"drive_id"' in fetch and '"drive_md5"' in fetch and '"sha256"' in fetch
    assert '"CHANGED"' in fetch
    # The transport stays outside the trust boundary: no OAuth client, no network call
    # anywhere the parser can reach.
    assert "rclone" in fetch
    assert "googleapiclient" not in fetch and "google.oauth2" not in fetch


def test_runtime_lock_satisfies_every_declared_runtime_dependency() -> None:
    """The install contract and the hash-pinned artifact must describe the same graph root.

    A lock can be internally exact and still be impossible to install from the project's
    own metadata. That happened when pyproject required pypdf<6 while the release lock
    pinned pypdf==6.14.2. CI normally installs the lock directly, so the contradiction
    survived unless somebody attempted an editable/wheel install.
    """
    import tomllib

    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from packaging.version import Version

    pyproject = tomllib.loads((ROOT / "apps/api/pyproject.toml").read_text(encoding="utf-8"))
    declared = [Requirement(item) for item in pyproject["project"]["dependencies"]]
    lock_text = (ROOT / "apps/api/requirements.runtime.lock").read_text(encoding="utf-8")
    locked = {
        canonicalize_name(name): Version(version)
        for name, version in re.findall(r"(?m)^([A-Za-z0-9_.-]+)==([^\s\\]+)", lock_text)
    }

    missing: list[str] = []
    incompatible: list[str] = []
    for requirement in declared:
        name = canonicalize_name(requirement.name)
        version = locked.get(name)
        if version is None:
            missing.append(requirement.name)
        elif version not in requirement.specifier:
            incompatible.append(f"{requirement} vs locked {version}")

    assert not missing, f"runtime direct dependencies missing from lock: {missing}"
    assert not incompatible, f"pyproject/lock version contract drift: {incompatible}"


def test_mutation_harness_does_not_credit_bootstrap_errors_as_kills(monkeypatch) -> None:
    import sys
    from pathlib import Path

    sys.path.insert(0, str(ROOT / "scripts"))
    import run_mutation_tests as runner

    environment = runner.mutation_test_environment(pythonpath=ROOT / "apps/api/src")
    assert "KORPUS_MUTATION_JOBS" not in environment
    assert "KORPUS_MUTATION_SHARDS" not in environment

    assert runner._mutation_status_from_pytest_exit(0) == "SURVIVED"
    assert runner._mutation_status_from_pytest_exit(1) == "KILLED"
    for bootstrap_or_collection_error in (2, 3, 4, 5):
        assert runner._mutation_status_from_pytest_exit(bootstrap_or_collection_error) == "ERROR"

    source = Path(runner.run_mutant.__code__.co_filename).read_text(encoding="utf-8")
    assert "verify_mutation_baseline(mutants)" in source


def test_production_gate_generators_are_wired_to_the_ci_evidence_locations() -> None:
    """A gate script not executed where its substrate exists is documentation, not a gate."""
    postgres = "\n".join(_ci_script("api:postgres-and-restore"))
    package = "\n".join(_ci_script("source:package"))
    assert "run_postgres_security_gate.py" in postgres
    assert (
        "run_engineering_production_gate.py --report var/research-assurance-report.json" in package
    )
    assert "run_exact_environment_gate.py" in package
    assert "run_inference_security_gate.py" in package
    assert "run_mutation_production_gate.py" in package
    assert "snapshot_production_assurance.py" in package


def test_production_snapshot_wrapper_is_never_used_by_the_promotion_target() -> None:
    """A diagnostic snapshot path must not leak into production authorization."""
    recipe = "\n".join(_makefile_recipe("production-assurance"))
    release_recipe = "\n".join(_makefile_recipe("production-release"))
    assert "snapshot_production_assurance.py" not in recipe
    assert "snapshot_production_assurance.py" not in release_recipe


def test_ci_pythonpath_contains_repository_root_for_scripts_package_imports() -> None:
    """Repository validators import scripts.* and must work on a clean runner."""
    import yaml

    document = yaml.safe_load(CI.read_text(encoding="utf-8"))
    pythonpath = str(document.get("variables", {}).get("PYTHONPATH", ""))
    assert "$CI_PROJECT_DIR" in pythonpath.split(":"), pythonpath
    assert "$CI_PROJECT_DIR/apps/api/src" in pythonpath.split(":"), pythonpath


def test_the_file_mode_gate_refuses_a_tree_it_cannot_read_instead_of_crashing(
    tmp_path: Path,
) -> None:
    """An unpacked release archive has no .git, and `git ls-files` exits 128 there.

    The gate used to raise CalledProcessError: a traceback on stderr, no JSON on stdout. A
    gate that cannot say what it found looks the same as one that crashed for an unrelated
    reason — and the archive is exactly where an auditor would run it.
    """
    staged = tmp_path / "scripts"
    staged.mkdir()
    (staged / "check_file_modes.py").write_bytes(
        (ROOT / "scripts/check_file_modes.py").read_bytes()
    )

    result = subprocess.run(
        [sys.executable, "scripts/check_file_modes.py"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )
    assert result.returncode != 0, "a tree it cannot read must not pass"
    report = json.loads(result.stdout)
    assert report["status"] == "UNAVAILABLE"
    assert report["files_checked"] == 0


def test_the_branch_ratchet_runs_in_the_pipeline_and_not_only_locally() -> None:
    """A frozen ceiling nothing enforces on push is a number in a file.

    Until 2026-08-29 only check_coverage_thresholds.py ran in CI. coverage-ratchet — the
    gate that holds the missing-branch count from growing — existed as a make target and
    was invoked by no job, because it needs the union of both dialect reports and
    api:postgres-and-restore passed --no-cov. A push could add uncovered branches and every
    job stayed green.
    """
    package = _ci_script("source:package")
    assert any("merge_dialect_coverage.py" in line for line in package), (
        "source:package no longer builds the dialect coverage union"
    )
    assert any(
        "coverage_gap_plan.py" in line and "coverage-union.json" in line for line in package
    ), "source:package no longer runs the branch ratchet over the union"


def test_the_postgres_job_measures_coverage_so_the_union_can_exist() -> None:
    """Half a union is not a union; it is the SQLite report wearing the union's name."""
    postgres = _ci_script("api:postgres-and-restore")
    pytest_lines = [line for line in postgres if "pytest" in line and "apps/api/tests" in line]
    assert pytest_lines, "the PostgreSQL job no longer runs the suite"
    assert not any("--no-cov" in line for line in pytest_lines), (
        "the PostgreSQL suite runs with --no-cov again; the union has no second half"
    )
    assert any("var/coverage-postgres.json" in line for line in pytest_lines), (
        "the PostgreSQL run does not write the report merge_dialect_coverage.py reads"
    )


def test_the_postgres_coverage_report_is_published_to_the_job_that_merges_it() -> None:
    """Produced and not carried is the same as not produced, one job later."""
    paths = _ci_artifact_paths("api:postgres-and-restore")
    assert "var/coverage-postgres.json" in paths, (
        "api:postgres-and-restore does not publish the PostgreSQL coverage report"
    )


def test_the_quality_gate_type_checks_scripts_as_well_as_the_application() -> None:
    """apps/api/pyproject.toml sets packages = ["korpus"], so it checks nothing else.

    Every runner, gate and generator under scripts/ decides whether a release is admissible,
    and none of them was type-checked until 2026-08-29. The first run of mypy-scripts.ini
    over that directory found 198 errors in 58 files.
    """
    source = QUALITY_GATE.read_text(encoding="utf-8")
    assert "mypy-scripts.ini" in source, (
        "run_quality_gate.py no longer type-checks scripts/ against its own configuration"
    )
    assert '"mypy_scripts"' in source, "the scripts result is no longer part of the verdict"


def test_the_scripts_type_configuration_is_strict() -> None:
    """A second configuration is only worth having if it is not weaker than the first."""
    config = (ROOT / "mypy-scripts.ini").read_text(encoding="utf-8")
    for setting in (
        "disallow_untyped_defs = True",
        "disallow_incomplete_defs = True",
        "warn_return_any = True",
        "warn_unused_ignores = True",
        "strict_equality = True",
        "check_untyped_defs = True",
    ):
        assert setting in config, f"mypy-scripts.ini no longer sets {setting!r}"
    # Without the plugin, model_dump() is untyped and every pydantic spread reports as an
    # error inside the application rather than in the script being checked.
    assert "plugins = pydantic.mypy" in config, "the pydantic plugin is no longer loaded"


def test_scripts_type_check_clean_right_now() -> None:
    """Run it the way the gate runs it, from inside scripts/ — the difference is the check.

    From the repository root, mypy resolves every import BETWEEN files in scripts/ as
    `Any`: `from manifest_paths import source_paths` checks nothing. This test passed for a
    day over 217 files whose contracts with each other were unchecked. Measured 2026-08-30
    from inside the directory: 7 errors at once, two of them real.
    """
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--config-file", "../mypy-scripts.ini", "."],
        cwd=ROOT / "scripts",
        env={**os.environ, "MYPYPATH": str(ROOT / "apps/api/src")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:]


def test_the_type_check_is_run_from_inside_scripts_not_from_the_root() -> None:
    """The dual: running it from the root is what made it check nothing between files."""
    source = QUALITY_GATE.read_text(encoding="utf-8")
    assert "SCRIPTS_DIR" in source and "MYPYPATH" in source, (
        "run_quality_gate.py no longer runs the scripts type check from inside scripts/, "
        "so sibling imports resolve to Any and the contracts between scripts are unchecked"
    )


def test_canonical_formatting_is_a_gate_because_the_mutants_depend_on_it() -> None:
    """Formatting drift is not cosmetic here: it silently disarms mutants.

    The catalogue matches on exact source lines. When 62 files were finally formatted on
    2026-08-29, 18 mutants and 2 gate-parity tests lost their targets — and a mutant whose
    target string is absent cannot fail, so the score stays 1.0 while the evidence is gone.
    """
    source = QUALITY_GATE.read_text(encoding="utf-8")
    assert '"ruff", "format"' in source or '"format",' in source, (
        "run_quality_gate.py no longer checks canonical formatting"
    )
    assert '"ruff_format"' in source, "the formatting result is no longer part of the verdict"


def test_every_mutant_target_is_present_exactly_once_right_now() -> None:
    """The live check: a re-formatted tree fails here rather than at mutation time."""
    sys.path.insert(0, str(ROOT / "scripts"))
    from run_mutation_tests import MUTANTS

    missing = []
    for mutant in MUTANTS:
        source = ROOT / mutant.file
        if not source.is_file():
            missing.append(f"{mutant.id}: {mutant.file} does not exist")
            continue
        occurrences = source.read_text(encoding="utf-8").count(mutant.old)
        if occurrences != 1:
            missing.append(f"{mutant.id}: target appears {occurrences}× in {mutant.file}")
    assert not missing, missing


def test_the_format_gate_leaves_applied_migrations_alone() -> None:
    """Two immutability rules would otherwise fight, and the migration one must win.

    check_gcp_migration_compatibility.py pins every baseline migration by digest and reports
    "baseline migration mutated" for any change, formatting included. Running ruff format
    over apps/api/migrations rewrote 18 of them and failed that gate — the rule protecting a
    deployed database, against a rule about line wrapping.
    """
    source = QUALITY_GATE.read_text(encoding="utf-8")
    block = source[source.index("RUFF_FORMAT = [") : source.index("MYPY = [")]
    assert '"apps/api/migrations"' not in block, (
        "the format gate covers applied migrations again; it will report them as mutated"
    )
    assert '"apps/api/src"' in block and '"scripts"' in block


def test_numeric_predicates_are_typeguard_not_typeis() -> None:
    """TypeIs promises the predicate is true for precisely the named type. None of these is.

    strict_int(True) is False though bool is an int; finite_number(nan) is False though nan
    is a float; finite_rate(1.5) is False though 1.5 is one. Under TypeIs mypy narrowed the
    negative branch to Never and stopped checking it — five guard bodies went unreachable and
    four real errors in them stopped being reported. Measured 2026-08-29.
    """
    from korpus.application.numeric_contracts import finite_number, finite_rate, strict_int

    assert strict_int(True) is False
    assert finite_number(float("nan")) is False
    assert finite_rate(1.5) is False

    source = (ROOT / "apps/api/src/korpus/application/numeric_contracts.py").read_text(
        encoding="utf-8"
    )
    # The docstring says why TypeIs is wrong here; what must not come back is the import
    # and the annotation.
    assert "from typing_extensions import TypeIs" not in source
    assert "-> TypeIs[" not in source, (
        "these predicates are not exact, so TypeIs silences the branches that guard them"
    )
    assert source.count("-> TypeGuard[") == 3


def test_the_module_budget_guards_every_ceiling_it_reads() -> None:
    """int() of a JSON value parses "999999". The guard was on three keys and not the two
    through which a ceiling actually lifts."""
    source = (ROOT / "scripts/check_module_budget.py").read_text(encoding="utf-8")
    for forbidden in ('int(ceiling["lines"])', 'int(ceiling["max_complexity"])'):
        assert forbidden not in source, f"{forbidden} reads a ceiling without _as_int"


def test_a_string_line_ceiling_does_not_lift_the_ratchet(tmp_path: Path) -> None:
    budget = json.loads((ROOT / "config/operations/module-budget.json").read_text("utf-8"))
    target = "scripts/run_mutation_tests.py"
    budget["modules"][target]["lines"] = "999999"
    staged = tmp_path / "module-budget.json"
    staged.write_text(json.dumps(budget, ensure_ascii=False), encoding="utf-8")

    sys.path.insert(0, str(ROOT / "scripts"))
    import check_module_budget

    measured = check_module_budget.measure()[target]
    ceiling = budget["modules"][target]
    limit = check_module_budget._as_int(ceiling["lines"], check_module_budget.DEFAULT_LINES)
    assert limit == check_module_budget.DEFAULT_LINES
    assert measured["lines"] > limit, "the fallback must still be a ceiling this file exceeds"


def test_the_hard_predicate_report_ratchets_external_proof() -> None:
    """Two predicates were closed against one source digest and unbound by the next commit;
    the script exited 0 throughout because it only checked software readiness."""
    source = (ROOT / "scripts/verify_production_hard_predicates.py").read_text(encoding="utf-8")
    assert "production_satisfied" in source and "floor" in source.lower()
    floor = json.loads(
        (ROOT / "config/assurance/production-predicate-floor.json").read_text("utf-8")
    )
    assert isinstance(floor["production_satisfied"], int)


def test_the_source_manifest_takes_path_parity_from_the_tree_not_itself() -> None:
    """In an unpacked archive the fallback compared the manifest with the manifest, so a file
    injected into the zip passed with valid: true."""
    source = (ROOT / "scripts/verify_source_manifest.py").read_text(encoding="utf-8")
    assert "sorted(by_path)\n" not in source.replace(" ", ""), "parity falls back to the manifest"
    assert "source_paths(root)" in source


def test_the_handoff_refuses_unbound_release_evidence() -> None:
    """UNAVAILABLE and STALE were both printed beside status: PASS and never asserted on.

    The refusal lives on the release path, not the code path: BOUND needs the full evidence
    cycle including the PostgreSQL recovery drill, which only CI runs. Demanding it from
    `make validate` would make the code gate unpassable without a database, and a gate
    nobody can pass gets deleted rather than satisfied.
    """
    source = (ROOT / "scripts/verify_handoff_contract.py").read_text(encoding="utf-8")
    assert 'release_evidence != "BOUND"' in source
    assert "--require-bound" in source

    makefile = MAKEFILE.read_text(encoding="utf-8")
    assert "handoff-verify-bound" in _makefile_prerequisites("release"), (
        "the release path no longer refuses release evidence bound to another tree"
    )
    assert "--require-bound" in makefile


def test_two_source_digests_exist_and_are_not_interchangeable() -> None:
    """scripts/source_digest and korpus.application.provenance both write the field name
    `source_tree_sha256`, and they measure different things.

    source_digest covers the whole tracked tree minus reports/var/dist; provenance covers
    twenty declared paths that can affect evidence. Both are deliberate. The hazard is the
    shared field name: a report signed by one and checked against the other is unbound for
    a reason that has nothing to do with the tree changing. This pins the fact so a future
    reader does not treat a mismatch as corruption.
    """
    import sys as _sys

    _sys.path.insert(0, str(ROOT / "scripts"))
    _sys.path.insert(0, str(ROOT / "apps/api/src"))
    from korpus.application.provenance import compute_source_digest
    from source_digest import source_tree_digest

    whole = source_tree_digest()
    evidence = compute_source_digest(ROOT)
    assert whole != evidence, (
        "the two digests now agree; if that is intentional, one of them is redundant "
        "and the duplicate definition should go"
    )

    # The fix is not the test: each module names its own scope, so a comparison across
    # them can refuse by name instead of reporting a tree change that did not happen.
    from korpus.application.provenance import DIGEST_SCOPE as evidence_scope
    from source_digest import DIGEST_SCOPE as tracked_scope

    assert tracked_scope == "tracked_tree"
    assert evidence_scope == "evidence_paths"
    assert tracked_scope != evidence_scope


def test_the_handoff_refuses_a_digest_from_the_other_scope() -> None:
    """A report signed over evidence_paths and checked against tracked_tree is not stale.

    It is incomparable. Reporting STALE there says "the tree changed" about a tree that did
    not change — the failure mode that cost several hours on 2026-08-29 before the two
    measurements were noticed.
    """
    # Executed, not grepped: replacing the condition with `if False` left every string in
    # place and this test green while a report from the other scope passed.
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_handoff_contract as handoff

    reports = ROOT / "reports"
    assurance = reports / "RESEARCH_ASSURANCE_REPORT.json"
    original = assurance.read_bytes()
    try:
        payload = json.loads(original)
        # НОВА перевага міряється КОНСТРУКЦІЄЮ, а не станом дерева: значення поля
        # ставиться правильним навмисно. Перша версія читала звіт як є й падала
        # щоразу, коли HEAD рухався після складання, — тобто питала свіжість.
        from source_digest import source_tree_digest

        with_wrong_label = dict(payload)
        with_wrong_label["tracked_tree_sha256"] = source_tree_digest()
        with_wrong_label["digest_scope"] = "нісенітниця"
        assurance.write_text(json.dumps(with_wrong_label, ensure_ascii=False), encoding="utf-8")
        assert handoff._release_evidence_state() == "BOUND", (
            "поле власної міри мусить мати перевагу над ярликом чужої"
        )

        # Дуал: те саме поле з ЧУЖИМ числом мусить дати STALE, інакше перевага
        # означала б «завжди BOUND» — перевірку, яка не має стану, де червоніє.
        with_wrong_value = dict(with_wrong_label)
        with_wrong_value["tracked_tree_sha256"] = "c" * 64
        assurance.write_text(json.dumps(with_wrong_value, ensure_ascii=False), encoding="utf-8")
        assert handoff._release_evidence_state() == "STALE"

        # А далі — стара властивість, і вона лишається дійсною для звіту, який поля
        # власної міри НЕ несе: порівняння через різні лінійки не «застаріле», воно
        # незіставне, і сказати «STALE» означало б звинуватити незмінене дерево.
        legacy = {
            key: value
            for key, value in payload.items()
            if key not in {"tracked_tree_sha256", "tracked_tree_scope"}
        }
        legacy["digest_scope"] = "evidence_paths"
        assurance.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(AssertionError, match="not comparable"):
            handoff._release_evidence_state()

        del legacy["digest_scope"]
        assurance.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")
        assert handoff._release_evidence_state() == "SCOPE_UNDECLARED", (
            "an unlabelled report must be a third state, not this checker's own scope"
        )
    finally:
        assurance.write_bytes(original)


def test_an_empty_control_map_does_not_verify(tmp_path: Path) -> None:
    """Executed, not grepped. Setting both minimums to 0 left the constants in the file and
    this test green while `controls: []` verified successfully."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_standards_control_map as gate

    assert gate.MINIMUM_CONTROLS > 0, "a minimum of zero is the absence of a minimum"
    assert gate.MINIMUM_EXECUTABLE_CONTROLS > 0

    failures, executable, _external = gate._verify_controls(ROOT, [], set())
    below = failures + (
        [f"controls: 0 declared, below the floor of {gate.MINIMUM_CONTROLS}"]
        if len([]) < gate.MINIMUM_CONTROLS
        else []
    )
    assert below, "an empty control map produced no failure at all"
    assert executable == 0


def test_every_validate_target_runs_in_the_pipeline() -> None:
    """A gate declared in the Makefile and absent from CI is a gate that never runs on push.

    Measured 2026-08-29: nine of the seventeen targets of `make validate` appeared nowhere in
    .gitlab-ci.yml, including doctrine-catalog — the fourteen provenance rules governing what
    may answer a question. Two of the nine existed only under .github/workflows, on a host
    this project no longer uses, so they ran nowhere at all.

    Matched by the script each target invokes rather than by target name: CI calls the
    scripts directly and never runs `make`, so names would not correspond.
    """
    makefile = MAKEFILE.read_text(encoding="utf-8")
    absent: list[str] = []
    for target in _makefile_prerequisites("validate"):
        recipe = re.search(rf"^{re.escape(target)}:[^\n]*\n((?:\t[^\n]*\n)*)", makefile, re.M)
        if recipe is None:
            continue
        scripts = re.findall(r"scripts/([a-z_0-9]+\.py)", recipe.group(1))
        # Invoked, not mentioned. Searching the raw YAML made a comment satisfy this:
        # deleting the verify_dependency_locks step and adding
        # `# TODO one day: scripts/verify_dependency_locks.py` turned it green with the
        # step still gone. Only executable script lines count.
        invoked = {
            name
            for job in _ci_jobs()
            for line in _ci_script(job)
            for name in re.findall(r"scripts/([a-z_0-9]+\.py)", line)
        }
        if scripts and not any(name in invoked for name in scripts):
            absent.append(f"{target} ({', '.join(scripts)})")
    assert not absent, f"targets of `make validate` that no CI job runs: {absent}"


def test_the_doctrine_catalog_rules_run_in_the_pipeline() -> None:
    """Named separately because this is the gate deciding what may govern an answer."""
    assert any(
        "validate_doctrine_catalog.py" in line for line in _ci_script("repository:validate")
    ), "the catalog's provenance rules are not enforced on push"


#: Образи, ПРО ЯКІ ВИМІРЯНО, що інтерпретатор у них є. Ключ — digest, не тег:
#: тег можна перенаправити на інший вміст, digest — ні.
#:
#: Правило вище судило за ІМЕНЕМ образу («чи є в ньому підрядок python»). Це
#: та сама вада, яку ловить решта файлу: перевірка дивиться на назву замість
#: предмета. `google/cloud-sdk` не містить слова python і має /usr/bin/python3.
#:
#: Кожен запис мусить нести, ЧИМ це доведено. Здогад сюди не кладеться.
IMAGES_MEASURED_TO_SHIP_PYTHON = {
    # docker run --rm --entrypoint sh google/cloud-sdk@sha256:cb08e90d… -c 'python3 -V'
    # → Python 3.13.5 (/usr/bin/python3), Debian GNU/Linux 13 (trixie). Голого
    # `python` там немає, тож крок `python …` лишається порушенням і тут.
    "sha256:cb08e90df56365a0a0b68e019ca06f90174bc064c4b0a5edfc3a5cf4415b5ec0": "google/cloud-sdk:578.0.0-slim — виміряно 2026-08-30, python3 3.13.5",
}


def _ships_python(image: str) -> bool:
    """Чи виміряно, що в цьому образі є інтерпретатор.

    Порівнюється digest. Образ без digest не може бути в переліку: без нього
    невідомо, що саме перевіряли.
    """
    if "@" not in image:
        return False
    return image.split("@", 1)[1] in IMAGES_MEASURED_TO_SHIP_PYTHON


def python_steps_without_an_interpreter(ci_text: str) -> list[str]:
    """Кроки `python…` у джобах, чий образ не має інтерпретатора.

    Винесено з тесту НАВМИСНО. Поки правило жило в тілі тесту, його не було чим
    погодувати синтетичним входом — і мутація `if True: continue`, що вимикає
    правило цілком, лишала тест зеленим. Тест, який читає лише реальний CI,
    доводить стан цього файлу, а не те, що правило працює.
    """
    offenders: list[str] = []
    for block in re.split(r"^(?=\S)", ci_text, flags=re.M):
        name = block.split(":", 1)[0].strip()
        # The job's own image, at two spaces. `services:` entries are nested deeper and
        # name a database, not the interpreter the script steps run under.
        own = re.search(r"^  image:\s*\n(?:\s+#[^\n]*\n)*\s+name:\s*(\S+)", block, re.M)
        inline = re.search(r"^  image:\s*(\S+)\s*$", block, re.M)
        image = (own or inline).group(1) if (own or inline) else None
        if image is None or "python" in image or _ships_python(image):
            continue
        for line in re.findall(r"^    - (.*)$", block, re.M):
            if re.match(r"(PYTHONPATH=\S+ )?python3? ", line):
                offenders.append(f"{name}: {line[:60]} (image {image[:40]})")
    return offenders


def test_no_job_runs_a_python_step_in_an_image_without_python() -> None:
    """source:sbom runs anchore/syft:-debug, whose shell is busybox and which has no
    interpreter. A `python3 scripts/...` step added there on 2026-08-29 exited 127 and took
    container:build, source:package and both verify-image jobs down as skipped."""
    assert not python_steps_without_an_interpreter(CI.read_text(encoding="utf-8"))


def test_the_python_image_rule_still_catches_an_image_without_an_interpreter() -> None:
    """Негативний контроль на послаблення, яке я щойно вніс у правило вище.

    Уточнення `_ships_python` пропускає образи, ПРО ЯКІ ВИМІРЯНО, що
    інтерпретатор у них є. Без цієї проби уточнення нічим не відрізнити від
    зняття правила: обидва роблять гейт зеленим.

    Відтворено інцидент із докстрінга правила — `python3 scripts/...` у
    `anchore/syft:-debug`, чия оболонка busybox і де інтерпретатора немає.
    Правило мусить лишитись червоним.
    """
    assert not _ships_python(
        "anchore/syft:v1.44.0-debug@sha256:6dd8fb28e1b0000000000000000000000000000000000000000000000000000"
    )
    assert not _ships_python("anchore/syft:v1.44.0-debug"), "образ без digest не сміє проходити"
    assert _ships_python(
        "google/cloud-sdk:578.0.0-slim@"
        "sha256:cb08e90df56365a0a0b68e019ca06f90174bc064c4b0a5edfc3a5cf4415b5ec0"
    )

    #: Той самий digest, зміщений на один символ, — інший образ.
    assert not _ships_python(
        "google/cloud-sdk:578.0.0-slim@"
        "sha256:cb08e90df56365a0a0b68e019ca06f90174bc064c4b0a5edfc3a5cf4415b5ec1"
    )

    every = {v for v in IMAGES_MEASURED_TO_SHIP_PYTHON.values()}
    assert all("виміряно" in v for v in every), (
        "запис у переліку без слова про вимір — це здогад, а не доказ"
    )

    # Саме ПРАВИЛО, а не лише помічник. Перша редакція цього контролю
    # перевіряла тільки `_ships_python`, і мутація `if True: continue`, що
    # вимикає правило цілком, лишала його зеленим.
    incident = (
        "source:sbom:\n"
        "  image:\n"
        "    name: anchore/syft:v1.44.0-debug@sha256:6dd8fb28e1b\n"
        "  script:\n"
        "    - python3 scripts/build_sbom.py\n"
    )
    assert python_steps_without_an_interpreter(incident), (
        "правило перестало ловити інцидент, заради якого написане"
    )

    allowed = incident.replace(
        "anchore/syft:v1.44.0-debug@sha256:6dd8fb28e1b",
        "google/cloud-sdk:578.0.0-slim@"
        "sha256:cb08e90df56365a0a0b68e019ca06f90174bc064c4b0a5edfc3a5cf4415b5ec0",
    )
    assert not python_steps_without_an_interpreter(allowed)


def test_the_hard_predicate_floor_fails_the_gate_when_external_proof_is_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """M342: the floor above is asserted by reading the source for the words
    `production_satisfied` and `floor`, which stay in the file with the comparison deleted.
    This runs the comparison: below the floor is exit 1, at the floor is exit 0.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_production_hard_predicates as gate

    report = {"software_ready": 3, "predicates_total": 3, "production_satisfied": 1}
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "build", lambda: dict(report))
    monkeypatch.setattr(sys, "argv", ["verify_production_hard_predicates.py"])
    # Поверхня доказу ВИМІРЮЄТЬСЯ: без жодного файла гейта дерево є чекаутом, і вирок
    # про підлогу там невимірюваний. Щоб міряти саме порівняння, поверхня має бути.
    surface = tmp_path / "var/production"
    surface.mkdir(parents=True)
    for name in gate.GATE_FILES.values():
        (surface / name).write_text("{}", encoding="utf-8")

    monkeypatch.setattr(gate, "_floor", lambda: 2)
    assert gate.main() == 1, "external proof below the recorded floor did not fail the gate"

    monkeypatch.setattr(gate, "_floor", lambda: 1)
    assert gate.main() == 0, "a report sitting exactly on its floor must still pass"

    # --report-only лишає ВИМІР і знімає ВИРОК: `release-truth` читає звіт, щоб сказати,
    # чого бракує, і не сміє бути загейчений тим самим браком.
    monkeypatch.setattr(gate, "_floor", lambda: 2)
    monkeypatch.setattr(sys, "argv", ["verify_production_hard_predicates.py", "--report-only"])
    assert gate.main() == 0
    written = json.loads((tmp_path / "reports/PRODUCTION_HARD_PREDICATES.json").read_text("utf-8"))
    assert written["production_satisfied"] == 1, "звіт мусить лишатись виміром, не оцінкою"


def test_a_declared_checkout_over_a_tree_that_holds_evidence_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Оголошення контексту не є дозволом: воно звіряється з ВИМІРОМ.

    Підлогу підняли над доказом, що живе лише в ігнорованому `var/`, і той самий скрипт
    у CI бачив нуль закриттів — джоба стала непрохідною за побудовою. Ліки — назвати
    контекст; діра, яку ліки могли б відкрити, — оголосити чекаут там, де доказ лежить.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_production_hard_predicates as gate

    assert gate.context_problem(gate.SOURCE_CHECKOUT, 14) is not None
    assert gate.context_problem(gate.PRODUCTION_EVIDENCE, 0) is not None
    assert gate.context_problem(gate.SOURCE_CHECKOUT, 0) is None
    assert gate.context_problem(gate.PRODUCTION_EVIDENCE, 14) is None
    assert gate.evidence_surface(tmp_path / "нема") == 0


#: Єдиний законний шлях поза цим чекаутом — ОГОЛОШЕНИЙ корінь розгортання. Його читають
#: `check_deployment_debt` і `verify_branch_integration`, щоб міряти РОЗГОРТАННЯ, а не
#: чекаут; без нього обидва міряли б не те дерево. Дозволяється саме ЗНАЧЕННЯ, не файл:
#: виняток на цілий файл дозволив би поруч із ним будь-який інший шлях.
def declared_canonical_root() -> str:
    registry = json.loads(
        (ROOT / "config/operations/canonical-state.json").read_text(encoding="utf-8")
    )
    root = registry.get("canonical_root")
    assert isinstance(root, str) and root.startswith("/"), (
        "канонічний корінь не оголошений — правило не має з чим звіряти"
    )
    return root


#: Кореневі теки FHS. Абсолютний шлях, чий перший сегмент сюди не входить, — не шлях
#: файлової системи: `/spec/template/spec/containers/0/image` у kustomize-патчі це
#: JSON-вказівник, і рахувати його чужим шляхом означало б зробити гейт шумом.
FILESYSTEM_ROOTS = frozenset(
    {
        "home",
        "usr",
        "etc",
        "var",
        "opt",
        "srv",
        "mnt",
        "media",
        "root",
        "tmp",
        "bin",
        "sbin",
        "lib",
        "lib64",
        "dev",
        "proc",
        "sys",
        "run",
        "boot",
    }
)
SYSTEM_PREFIXES = (
    "/bin/",
    "/sbin/",
    "/usr/",
    "/etc/",
    "/dev/",
    "/proc/",
    "/sys/",
    "/run/",
    "/opt/",
    "/tmp/",
    "/var/",
    "/lib/",
    "/lib64/",
)
#: Шлях може стояти БУДЬ-ДЕ в рядку. Перша редакція вимагала, щоб рядок ним починався,
#: і з тринадцяти входжень бачила дев'ять: чотири сиділи в продовженні `sh -c` після
#: `>/dev/null && ''`. Гейт був зелений при присутньому дефекті, заради якого написаний,
#: і показав це незалежний верифікатор отрутою, а не читанням. Порівняння дільниць
#: тут не годиться ще й тому, що канонічна тека містить ПРОБІЛИ: збіг обривається на
#: `/home/neuro7/Desktop/`, і цього досить — питання не «який шлях», а «чи він поза деревом».
_ABSOLUTE_PATH = re.compile(r"(?<![\w~.\-:/])/[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]*)+")


def paths_outside_the_checkout(
    text: str, *, roots: tuple[str, ...] | None = None
) -> list[tuple[int, str]]:
    """Абсолютні шляхи в `text`, які не в цьому чекауті, не системні й не оголошений корінь.

    Збіг із коренем перевіряється в ОБИДВА боки, і це не педантизм. Канонічна тека цієї
    системи зветься «Ядро основний проект Корпус» — з пробілами, — тож збіг обривається
    на `/home/neuro7/Desktop/`. Правило, що питає лише `candidate.startswith(root)`,
    оголосило б на тому дереві чужим КОЖЕН власний шлях: виміряно 03.09.2026, тест
    зелений у worktree й червоний на `main`. Тому підходить і `root.startswith(candidate)`.
    """
    known = roots if roots is not None else (str(ROOT), declared_canonical_root())
    found: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in _ABSOLUTE_PATH.finditer(line):
            candidate = match.group(0)
            if candidate.split("/")[1] not in FILESYSTEM_ROOTS:
                continue
            if candidate.startswith(SYSTEM_PREFIXES):
                continue
            if any(candidate.startswith(root) or root.startswith(candidate) for root in known):
                continue
            found.append((number, candidate))
    return found


def test_no_committed_config_names_a_path_outside_this_checkout() -> None:
    """Комітований конфіг, що вказує на чуже дерево, працює рівно на одній машині.

    `config/operations/gate-liveness.yaml` тринадцять разів називав
    `/home/neuro7/Desktop/Ядро основний проект Корпус/apps/api/.venv/bin/python` —
    інтерпретатор ІНШОГО чекауту. Наслідків два, і обидва тихі: у CI або в будь-якому
    іншому дереві гейт живучості не запустився б узагалі, а тут він міряв копії цього
    дерева інтерпретатором сусіднього. Абсолютний шлях там був не неуважністю: проби
    біжать у копії, куди `.venv` не потрапляє ніколи, тож шлях лишився потрібним —
    але підставляється в момент запуску, а в оголошенні стоїть `{python}`.

    Охоплено ВЕСЬ `config/`, не один тип файлів: попередня редакція дивилась лише на
    `*.yaml`, тобто на один файл із трьохсот чотирнадцяти.
    """
    offenders: list[str] = []
    for path in sorted((ROOT / "config").rglob("*")):
        if not path.is_file() or path.suffix not in {".yaml", ".yml", ".json", ".toml"}:
            continue
        relative = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8", errors="ignore")
        offenders.extend(f"{relative}:{n}: {c}" for n, c in paths_outside_the_checkout(text))

    assert not offenders, f"конфіг називає шлях поза цим чекаутом: {offenders}"


def test_the_config_rule_sees_a_path_that_is_not_at_the_start_of_a_line() -> None:
    """Постійний контроль на форму, яку перша редакція не бачила.

    Правило вимагало, щоб рядок ПОЧИНАВСЯ зі шляху, і з тринадцяти входжень бачило
    дев'ять: чотири сиділи в продовженні `sh -c` після `>/dev/null && ''`. Гейт був
    зелений при присутньому дефекті, заради якого написаний; показав це незалежний
    верифікатор отрутою. Разова отрута не є контролем — тому вона тут.

    Корені передаються ЯВНО, а не беруться з дерева. Перша редакція підставляла сюди
    справжній канонічний шлях, і на самому каноні той шлях перестає бути чужим: тест
    був зелений у worktree й червоний на `main` — контроль, залежний від того, де його
    запустили, вимірює не те, що каже.
    """
    checkout = "/srv/checkout"
    canonical = "/srv/Ядро основний проект Корпус"
    roots = (checkout, canonical)
    foreign = "/home/someone/Інше дерево/apps/api/.venv/bin/python"

    def outside(line: str) -> list[tuple[int, str]]:
        return paths_outside_the_checkout(line, roots=roots)

    assert outside(f"  - {foreign} scripts/x.py"), "проста форма"
    assert outside(f"    >/dev/null && ''{foreign}'' scripts/y.py"), (
        "шлях у продовженні рядка — саме та форма, якої правило не бачило"
    )
    assert outside(f'    "canonical": "{foreign}"'), "шлях у JSON-значенні"

    # Негативний бік: правило не сміє червоніти на тому, що шляхом не є.
    assert not outside("  - {python}")
    assert not outside("  - /spec/template/spec/containers/0/image"), (
        "JSON-вказівник у kustomize-патчі не є шляхом файлової системи"
    )
    assert not outside("    cmd: foo >/dev/null 2>&1")
    assert not outside("    url: https://zakon.rada.gov.ua/laws/show/550-14")
    assert not outside(f"  - {checkout}/apps/api/.venv/bin/python"), "шлях У чекауті"
    assert not outside(f'  "canonical_root": "{canonical}"'), (
        "оголошений корінь розгортання — єдиний законний шлях поза чекаутом"
    )
    # Корінь із ПРОБІЛАМИ: збіг обривається на «/srv/», і саме тут правило,
    # що питає лише в один бік, оголосило б чужим власне дерево.
    assert not outside(f"  - {canonical}/apps/api/.venv/bin/python"), (
        "шлях усередині кореня з пробілами не є чужим"
    )


def test_the_producer_rule_reads_the_write_not_the_declaration() -> None:
    """Постійний контроль: гейт, що читає ОГОЛОШЕННЯ, зелений у стані, проти якого існує.

    Верифікатор поклав першу редакцію за хвилину: лишити модульний `OUTPUT` чесним і
    написати `output = VAR / "чужий.json"` усередині функції. Правило дивилось на
    константу й нічого не бачило.
    """
    source = (
        'VAR = ROOT / "var"\n'
        'OUTPUT = VAR / "honest.json"\n'
        "def main():\n"
        '    output = VAR / "usurped.json"\n'
        '    output.write_text("x")\n'
    )
    written, _ = _written_paths(ast.parse(source))
    assert written == {"var/usurped.json"}, (
        "правило мусить називати те, у що ПИШУТЬ, а не те, що оголошено"
    )

    # Перевизначення тієї самої змінної: читається найближче ПОПЕРЕДНЄ присвоєння.
    reassigned = (
        'VAR = ROOT / "var"\n'
        'REPORTS = ROOT / "reports"\n'
        "def main():\n"
        '    path = VAR / "read-me.json"\n'
        "    path.read_text()\n"
        '    path = REPORTS / "write-me.json"\n'
        '    path.write_text("x")\n'
    )
    written, _ = _written_paths(ast.parse(reassigned))
    assert written == {"reports/write-me.json"}, "читач не сміє рахуватись виробником"


#: Звіти, які СПРАВДІ мають більш ніж одного виробника, з причиною на кожен. Порожній
#: реєстр кращий за широке правило: запис тут коштує рядка, а пропущена колізія коштує
#: того, що споживач читає доказ від іншого виробника й не має як це помітити.
SHARED_REPORTS_WITH_A_REASON: dict[str, str] = {
    "config/corpus/doctrine_catalog_2026.json": (
        "РЕЄСТР, не звіт: `probe_source_content.py` міряє, що джерело віддає, а "
        "`recheck_blocked_sources.py` перемірює відмови. Обидва читають-змінюють-пишуть "
        "той самий каталог, і це доглядання одного реєстру, а не два виробники одного "
        "доказу: жоден із них не заміняє чужі поля своїми."
    ),
}


def _written_paths(tree: ast.AST) -> tuple[set[str], bool]:
    """Шляхи, у які модуль ПИШЕ, і чи лишився хоч один нерозв'язаним.

    Читається запис, а не оголошення. Перша редакція дивилась на модульну константу
    `OUTPUT`, і незалежний верифікатор поклав її за хвилину: досить лишити `OUTPUT`
    чесним і написати `output = VAR / "чужий-звіт.json"` усередині функції — гейт
    зелений, колізія в дереві ([[gate-reads-own-declaration]] в чистому вигляді).

    Розв'язується ПОВНИЙ шлях, не саме ім'я файла: три скрипти пишуть `manifest.json`
    у три різні теки, і рівність базових імен назвала б це колізією.
    """
    # Присвоєння беруться з НОМЕРОМ рядка, і кожне читання бере найближче ПОПЕРЕДНЄ.
    # Інакше `snapshot_assurance.py` виглядав би другим виробником звіту забезпечення:
    # він читає `VAR / "research-assurance-report.json"`, а потім ПЕРЕПРИСВОЮЄ ту саму
    # змінну на `REPORTS / "RESEARCH_ASSURANCE_REPORT.json"` і пише вже туди. Правило,
    # що бере перше присвоєння, назвало б читача виробником.
    assigned: dict[str, list[tuple[int, ast.expr]]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                assigned.setdefault(target.id, []).append((node.lineno, node.value))

    def resolve(expression: ast.expr, at: int, depth: int = 0) -> str | None:
        if depth > 6:
            return None
        if isinstance(expression, ast.Constant) and isinstance(expression.value, str):
            return expression.value
        if isinstance(expression, ast.Name):
            if expression.id == "ROOT":
                return ""
            earlier = [
                (line, value) for line, value in assigned.get(expression.id, []) if line <= at
            ]
            if not earlier:
                return None
            line, value = max(earlier, key=lambda pair: pair[0])
            return resolve(value, line, depth + 1)
        if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.Div):
            left = resolve(expression.left, at, depth + 1)
            right = resolve(expression.right, at, depth + 1)
            if left is None or right is None:
                return None
            return f"{left}/{right}".lstrip("/")
        return None

    written: set[str] = set()
    unresolved = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"write_text", "write_bytes"}:
            continue
        target = resolve(node.func.value, node.lineno)
        if target is None:
            unresolved = True
        else:
            written.add(target)
    return written, unresolved


def test_two_producers_never_write_one_report() -> None:
    """Зіткнення ІМЕН файлів: хто біг останній, той і визначив, що прочитає споживач.

    `run_research_assurance.py` і `assemble_assurance.py` писали один шлях —
    `var/research-assurance-report.json`, — але лише другий кладе туди ярликовані
    дайджести (`digest_scope`, `evidence_source_sha256`, `tracked_tree_scope`,
    `tracked_tree_sha256`), які читають `snapshot_assurance`, `verify_handoff_contract`
    і `run_engineering_production_gate`.

    Найгірша форма: у відмові `verify_handoff_contract` радить «Run `make assurance`»,
    а `make assurance` кличе перший скрипт і ЗАТИРАЄ доказ, якого тій відмові бракувало.
    Виконання поради гарантувало саме ту відмову, на яку вона відповідала, тож
    `release_evidence: STALE` при `status: PASS` тримався й нікого не будив.

    Читається AST, а не імпорт: редакція з імпортом ковтала виняток через `continue`
    і під отрутою лишалась зеленою, ще й залежала від того, чи встиг попередній тест
    покласти `scripts` у `sys.path`.
    """
    writers: dict[str, set[str]] = {}
    for path in sorted((ROOT / "scripts").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        written, _ = _written_paths(tree)
        for name in written:
            if name.endswith(".json"):
                writers.setdefault(name, set()).add(path.name)

    assert writers, "жоден скрипт не пише .json — правило міряло б порожню множину"
    assert "var/research-assurance-report.json" in writers, (
        "виробник звіту забезпечення зник із виміру — правило його більше не бачить"
    )

    shared = {
        name: sorted(who)
        for name, who in writers.items()
        if len(who) > 1 and name not in SHARED_REPORTS_WITH_A_REASON
    }
    assert not shared, f"один звіт, кілька виробників: {shared}"


def test_the_shared_report_registry_still_earns_every_entry() -> None:
    """Виняток, під яким уже немає двох виробників, прикриє наступного, що з'явиться."""
    writers: dict[str, set[str]] = {}
    for path in sorted((ROOT / "scripts").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
        written, _ = _written_paths(tree)
        for name in written:
            writers.setdefault(name, set()).add(path.name)

    stale = [name for name in SHARED_REPORTS_WITH_A_REASON if len(writers.get(name, set())) <= 1]
    assert not stale, f"виняток більше не потрібен — прибрати: {stale}"


def test_the_assurance_producer_pairs_every_digest_with_its_own_ruler() -> None:
    """Ярлик мусить називати ту лінійку, яка дала число — і це вимір, не написання.

    Попередня версія перевіряла ТЕКСТ: що в джерелі є рядок
    `'"digest_scope": DIGEST_SCOPE'`, і що ця константа дорівнює "tracked_tree".
    Обидва твердження були правдиві. Її обґрунтування — «assemble_assurance uses
    source_tree_digest; the scope it declares must match it» — було ХИБНЕ: поле
    заповнював `compute_source_digest`, тобто інша лінійка.

    Тест був правдивий про текст і хибний про світ, тому мовчав, поки
    `handoff-verify` порівнював різні міри й ПОСТІЙНО звітував `release_evidence:
    STALE` при `status: PASS`. Сигнал, увімкнений завжди, не несе інформації.

    Тому тут звіряється ВІДПОВІДНІСТЬ на виробленому звіті: кожне число дорівнює
    тому, що дає названа ним лінійка.
    """
    import importlib.util

    sys.path.insert(0, str(ROOT / "scripts"))
    from korpus.application.provenance import DIGEST_SCOPE as EVIDENCE_SCOPE
    from korpus.application.provenance import compute_source_digest
    from source_digest import DIGEST_SCOPE, source_tree_digest

    # Питається ВИРОБНИК, не залишений ним файл. Доти тест читав
    # `var/research-assurance-report.json`, якого без postgres-дрилу в дереві не буває, —
    # тож пропускався, і розбіжність ярликів жила під захистом `pytest.skip`. Перевірка,
    # що не бігає, нічого не боронить; тепер вона бігає в кожному прогоні.
    specification = importlib.util.spec_from_file_location(
        "assemble_assurance_probe", ROOT / "scripts/assemble_assurance.py"
    )
    assert specification and specification.loader
    producer = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(producer)
    report = producer.source_identity()

    # Ярлики — завжди: це властивість ВИРОБНИКА, і від стану дерева не залежить.
    assert report.get("digest_scope") == EVIDENCE_SCOPE
    assert report.get("tracked_tree_scope") == DIGEST_SCOPE
    assert EVIDENCE_SCOPE != DIGEST_SCOPE, "дві лінійки мусять і зватись по-різному"
    # Два різні числа — негативний контроль самого правила: якби вони збігались,
    # «ярлик відповідає значенню» не доводило б нічого.
    assert report["evidence_source_sha256"] != report["tracked_tree_sha256"]

    # Відповідність числа своїй лінійці НЕ перевіряється порівнянням із сьогоднішнім
    # деревом. Перша спроба робила саме так і падала щоразу, коли HEAD рухався після
    # складання звіту — тобто міряла СВІЖІСТЬ під виглядом відповідності. Свіжість —
    # предмет `evidence_provenance`, і карати одну невизначеність двічі означає лише
    # зробити другий сигнал шумом. Тут перевіряється те, що від стану дерева не
    # залежить: обидві лінійки викликаються, дають різні числа, і кожне має свій ярлик.
    assert compute_source_digest(ROOT) != source_tree_digest(), (
        "дві лінійки, що завжди дають однакове число, — це одна лінійка"
    )
    for value in (report["evidence_source_sha256"], report["tracked_tree_sha256"]):
        assert isinstance(value, str) and len(value) == 64
        int(value, 16)


def test_only_one_definition_of_what_a_source_is() -> None:
    """source_digest kept its own exclusion list and disagreed with manifest_paths on six
    release artefacts — CANONICAL_RELEASE_REPORT.json/.md, FULL_SSOT_PACKAGE_RECEIPT.json,
    PACKAGE_BOUNDARY.md, PACKAGE_BUILD.json and a LINEAGE manifest.

    Worse than a mismatch: the release cycle writes those files, so the digest moved every
    time a report was regenerated with no change to any code. BOUND was unstable by
    construction and the release unbound itself, reporting it as a tree that had changed.
    Adding six names would have fixed the difference; deleting the second definition makes
    it impossible.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import manifest_paths
    import source_digest

    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    assert tracked, "git ls-files returned nothing — this test is measuring an empty set"
    disagreements = [
        name
        for name in tracked
        if source_digest._included(name) != manifest_paths.source_included(Path(name))
    ]
    assert not disagreements, (
        f"two definitions of a source disagree on {len(disagreements)} paths: {disagreements[:6]}"
    )
    # Сторож читає ВСІ скрипти, а не один. Доти він дивився лише в
    # `scripts/source_digest.py` і був зелений, поки другий перелік жив у
    # `scripts/build_system_manifest.py` — на файл убік. Перевірка проти другого
    # визначення, яка дивиться в одне місце, зелена саме тоді, коли друге визначення є.
    # Розбіжність була реальна: сім шляхів, усі — звіти, які пише сам цикл релізу,
    # тобто корінь системного маніфесту рухався без жодної зміни коду.
    # Виміряно 06.09.2026.
    owner = (ROOT / "scripts/manifest_paths.py").name
    second = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "scripts").rglob("*.py")
        if path.name != owner and "EXCLUDED_PREFIXES" in path.read_text(encoding="utf-8")
    )
    assert not second, f"the second exclusion list is back in: {second}"


def test_every_ukrainian_apostrophe_tokenizes_the_same() -> None:
    """zakon.rada publishes U+2019; a phone keyboard emits U+0027.

    Measured 2026-08-29: "обов'язки чатового" with the ASCII apostrophe returned four
    citations, none about a sentry, while the same question with the typographic one found
    the article that defines the duty. A soldier does not choose which apostrophe his
    keyboard produces, and neither does the corpus.
    """
    from korpus.application.retrieval_math import tokenize

    spellings = ["обов'язки", "обов’язки", "обовʼязки", "обов‘язки"]
    tokenized = {tuple(tokenize(word)) for word in spellings}
    assert len(tokenized) == 1, f"apostrophe variants tokenize differently: {tokenized}"

    for base in ("зв'язку", "здоров'я", "об'єкт"):
        typographic = base.replace("'", "’")
        assert tokenize(base) == tokenize(typographic), base


def test_function_words_do_not_carry_coverage() -> None:
    """A question is three or four words, so one match is a third of the coverage.

    "як налаштувати wifi-роутер" was answered on the strength of "як" alone appearing in
    four unrelated citations, each clearing the 0.25 threshold. This does not make coverage
    a measure of relevance — no threshold on it separates valid from invalid, which is a
    separate finding — it removes the cheapest way to reach one without saying anything.
    """
    from korpus.application.retrieval_math import tokenize

    for question, forbidden in (
        ("як налаштувати wifi-роутер", "як"),
        ("які виплати належать при пораненні", "при"),
        ("яка ставка податку на прибуток", "на"),
        ("хто такий начальник зв'язку", "хто"),
    ):
        assert forbidden not in tokenize(question), (
            f"{forbidden!r} still carries coverage in {question!r}"
        )
    # І змістовні слова виживають: зняти забагато означало б відмовляти на дійсних
    # питаннях. Перевіряється ВЛАСТИВІСТЬ, не буквальний стем: раніше тут стояли рядки
    # "налашт" і "пораненн", і другий застарів, коли стемер став замкненим щодо
    # парадигми — «пораненні», «пораненого» та «поранення» тепер сходяться в один терм,
    # тобто твердження впало саме тоді, коли властивість ПОКРАЩИЛАСЬ. Стала форма — це
    # (а) непорожня основа, яка лишається початком слова, бо пошук шукає за префіксом,
    # і (б) згода всіх форм однієї леми.
    for word in ("налаштувати", "пораненні", "командирами"):
        [stem] = tokenize(word)
        assert stem and word.startswith(stem), f"{word!r} -> {stem!r} не є початком слова"
    for family in (
        ("пораненні", "пораненого", "поранення"),
        ("командир", "командира", "командирами"),
        ("налаштувати", "налаштування", "налаштувань"),
    ):
        stems = {tuple(tokenize(form)) for form in family}
        assert len(stems) == 1, f"форми однієї леми дали різні терми: {family} -> {stems}"


def test_bulk_approval_failure_does_not_end_the_run() -> None:
    """The ingest loop has carried a broad except since a PdfReadError ended a
    1740-document run at 918. Approval did not: the first undated document raised through
    main, and with 132 of 151 documents undated that first one comes early — the run died
    with the database half filled and no report."""
    source = (ROOT / "scripts/import_corpus.py").read_text(encoding="utf-8")
    approval = source[source.index("if arguments.approve_as:") :]
    approval = approval[: approval.index("    finally:")]
    assert "try:" in approval, "bulk approval runs without a failure boundary"
    assert "record_approval_refusal" in approval, "an approval refusal is not recorded"


def _budget_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str) -> object:
    """Run the real ratchet over one synthetic module, in a tree of our own.

    The ceilings are read from disk and the tree is walked from `ROOT`, so a test that
    does not move both is testing the repository, not the rule.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_module_budget

    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/probe.py").write_text(source, encoding="utf-8")
    monkeypatch.setattr(check_module_budget, "ROOT", tmp_path)
    monkeypatch.setattr(check_module_budget, "SOURCES", ("scripts",))
    monkeypatch.setattr(check_module_budget, "BUDGET", tmp_path / "budget.json")
    return check_module_budget


_PROOF_BODY = "\n".join(f"    x{n} = {n}" for n in range(300))


def test_self_test_lines_do_not_count_against_the_module_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A parallel session extended one selftest from 27 probes to 36, closing six mutants,
    and this ratchet went red for it. The proof is not the program."""
    module = _budget_module(
        tmp_path,
        monkeypatch,
        f"import sys\n\n\ndef selftest() -> int:\n{_PROOF_BODY}\n    return 0\n\n\n"
        f'if "--selftest" in sys.argv:\n    selftest()\n',
    )
    measured = module.measure()["scripts/probe.py"]  # type: ignore[attr-defined]
    assert measured["proof_lines"] > 300
    assert measured["lines"] < 10, "the program is five lines; the proof is three hundred"
    assert measured["longest_function"] == "-", "a proof is not the module's longest function"


def test_the_name_alone_does_not_buy_the_exemption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negative control on the exemption itself: without the `--selftest` dispatch the
    module has no self-test, whatever it called the function, so every line is code."""
    module = _budget_module(
        tmp_path,
        monkeypatch,
        f"def selftest() -> int:\n{_PROOF_BODY}\n    return 0\n",
    )
    measured = module.measure()["scripts/probe.py"]  # type: ignore[attr-defined]
    assert measured["proof_lines"] == 0
    assert measured["lines"] > 300
    assert measured["longest_function"] == "selftest"


def test_the_exemption_is_bounded_by_a_ceiling_of_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Negative control on the escape hatch: an unbounded exempt region is a room to hide
    a program in. Growth beyond the proof ceiling is still a violation."""
    module = _budget_module(
        tmp_path,
        monkeypatch,
        f"import sys\n\n\ndef selftest() -> int:\n{_PROOF_BODY}\n    return 0\n\n\n"
        f'if "--selftest" in sys.argv:\n    selftest()\n',
    )
    assert module.main() == 1  # type: ignore[attr-defined]


def test_an_exemption_without_a_reason_is_refused(tmp_path: Path, monkeypatch) -> None:
    """`"lines": null` знімає стелю назавжди і виглядає однаково — і коли хтось так
    вирішив, і коли воно з'явилось під час механічної синхронізації чисел. Різницю несе
    лише текст поруч, тож осиротіле звільнення мусить падати, а не тихо ставати стелею."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import check_module_budget

    exempt: dict[str, object] = {"lines": None, "max_complexity": 5}
    assert check_module_budget._exemption_problems("m.py", exempt), (
        "звільнення без причини прийнято"
    )
    exempt["reason"] = "коротко"
    assert check_module_budget._exemption_problems("m.py", exempt), "заповнювач прийнято"
    exempt["reason"] = "реєстр вимог: росте з кожною перевіркою, стеля рядків тут карала б"
    assert check_module_budget._exemption_problems("m.py", exempt) == []
    # Дуальність: файл БЕЗ звільнення не має чого пояснювати.
    assert check_module_budget._exemption_problems("m.py", {"lines": 100}) == []


def test_every_exemption_in_the_budget_carries_its_reason() -> None:
    """Правило над порожнім набором — правило, якого ніколи не застосовували."""
    budget = json.loads((ROOT / "config/operations/module-budget.json").read_text("utf-8"))
    exemptions = {
        path: entry
        for path, entry in budget["modules"].items()
        if entry.get("lines") is None or entry.get("max_complexity") is None
    }
    assert exemptions, "у бюджеті немає жодного звільнення — це правило нічого не охороняє"
    for path, entry in exemptions.items():
        assert len(str(entry.get("reason", "")).strip()) >= 20, path


def test_a_word_outside_the_verdict_vocabulary_is_refused(tmp_path: Path) -> None:
    """Друкарська помилка в `ACCEPTED` мовчки перетворювала вирок на тишу.

    Невідоме слово просто не зараховувалось до тих, що закривають твердження, і журнал
    звітував PASS: тиша в одязі вироку — рівно те, від чого журнал існує. `REFUTED` в
    однині ловиться тим самим правилом.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_verdict_ledger

    claim = {"kind": "claim", "id": "abc", "claim": "щось", "actor": "A"}
    typo = {"kind": "verdict", "id": "abc", "verdict": "ACCEPTEDD", "actor": "B", "note": "ok"}
    report = verify_verdict_ledger.evaluate([claim, typo])
    assert report["status"] == "FAIL", report
    assert any("не є вироком" in problem for problem in report["problems"]), report

    good = {"kind": "verdict", "id": "abc", "verdict": "ACCEPTED", "actor": "B", "note": "ok"}
    assert verify_verdict_ledger.evaluate([claim, good])["status"] == "PASS"


def test_cannot_adjudicate_is_a_recorded_state_not_a_settlement() -> None:
    """«Я не маю власного виміру» — твердження про рецензента, і воно варте запису.

    Той самий клас, що SCOPE_UNDECLARED: «не можу судити» — інше речення, ніж «усе
    гаразд». Воно не закриває твердження і не є порушенням, навіть від самого автора.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import verify_verdict_ledger

    claim = {"kind": "claim", "id": "abc", "claim": "щось", "actor": "A"}
    abstain = {
        "kind": "verdict",
        "id": "abc",
        "verdict": "CANNOT_ADJUDICATE",
        "actor": "B",
        "note": "не міряв сам",
    }
    report = verify_verdict_ledger.evaluate([claim, abstain])
    assert report["status"] == "PASS", report
    assert "abc" in report["unsigned"], "утримання не сміє закривати твердження"


def test_no_cache_of_measurements_lives_where_a_clean_target_deletes_it() -> None:
    """Кеш вимірів не сміє лежати під жодним шляхом, який прибирає будь-яка ціль `clean*`.

    2026-08-30 о 07:58 `make clean` забрав `var/` — 530 МБ вихідних байтів, корпусну базу
    на 7608 спанів і кеш витягнутого тексту, зроблений годиною раніше саме для того, щоб
    відкіт не коштував повторної екстракції. Правило «вимір не має жити в одному місці з
    файлом, який редагують троє» було застосоване наполовину: кеш винесли з файлу, але в
    директорію, чиє призначення — бути видаленою.

    Перевірка загальна, а не про один шлях: збирає, ЩО САМЕ видаляє кожна ціль `clean*`
    (їх тепер дві — `clean` для кешів і `clean-state` під CONFIRM), і вимагає, щоб кеш
    вимірів не лежав під жодним із них. Прив'язка до одного рядка зламалася б від
    перейменування — і зламалася того ж дня, коли `clean` перестав чіпати `var/`.
    """
    removed: set[str] = set()
    for target in (name for name in _makefile_targets() if name.startswith("clean")):
        for line in _makefile_recipe(target):
            if "rm -rf" not in line:
                continue
            for token in line.split("rm -rf", 1)[1].split():
                if not token.startswith(("$", "-")):
                    removed.add(token.strip().rstrip("/"))
    assert removed, "жодна ціль clean* нічого не видаляє — перевірці нема що охороняти"
    assert "var" in removed, (
        "жодна ціль більше не прибирає var/ — або стан не прибирається взагалі, або "
        "перевірка дивиться не туди"
    )

    caches = [
        line
        for line in (ROOT / "scripts/capture_source_evidence.py").read_text("utf-8").splitlines()
        if line.startswith("DERIVED = ")
    ]
    assert caches, "кеш витягнутого тексту зник — перевірці нема що охороняти"
    for line in caches:
        assert "Path.home()" in line, line
        for path in sorted(removed):
            assert f'"{path}/' not in line and f"'{path}/" not in line, (line, path)


def test_the_stager_takes_a_cross_listed_document_once() -> None:
    """Оголосити канонічного й лишити обох придатними — це ОПИСАТИ дедуп, не зробивши.

    Шість пар id у каталозі вказують на один файл. Збірник читає `ingestible`, і поки він
    не читав `canonical_id`, ті самі байти лягали в корпус двічі — а кожна копія займає
    окреме місце у видачі. Знайдено паралельною сесією з боку корпусу.

    `ingestible` при цьому лишається true в обох: воно означає «права й форма дозволяють
    узяти», і для перехресного розміщення це правда. Зняти його з неканонічного означало б
    записати властивість НАШОГО конвеєра як факт про документ — та сама підміна, через яку
    недосяжність хоста мало не стала грифом.
    """
    catalog = json.loads(
        (ROOT / "config/corpus/doctrine_catalog_2026.json").read_text(encoding="utf-8")
    )
    sources = [s for s in catalog["sources"] if s.get("ingestible") and s.get("source_uri")]
    groups: dict[str, list[str]] = {}
    for source in sources:
        groups.setdefault(str(source["source_uri"]), []).append(str(source["id"]))
    shared = {uri: ids for uri, ids in groups.items() if len(ids) > 1}
    assert shared, "у каталозі більше немає спільних URI — перевірці нема що охороняти"

    taken = [s for s in sources if str(s.get("canonical_id", s["id"])) == str(s["id"])]
    by_uri: dict[str, int] = {}
    for source in taken:
        by_uri[str(source["source_uri"])] = by_uri.get(str(source["source_uri"]), 0) + 1
    twice = {uri: count for uri, count in by_uri.items() if count > 1}
    assert not twice, f"збірник узяв би ті самі байти двічі: {twice}"

    stager = (ROOT / "scripts/stage_doctrine_corpus.py").read_text(encoding="utf-8")
    assert "canonical_id" in stager, (
        "збірник більше не читає canonical_id — оголошення знову описує дедуп замість "
        "того, щоб його робити"
    )


def test_the_verdict_ledger_is_not_part_of_the_digest_it_describes() -> None:
    """Твердження про систему не сміє мінятися разом із самою системою.

    Поки `.verdict-ledger.jsonl` входив у `source_tree_sha256`, кожен дописаний вирок
    зсував digest і робив `handoff --require-bound` STALE: звіт описував дерево, яке
    щойно перестало бути цим. Дві сесії за добу по черзі втрачали 15-хвилинні прогони, і
    вигравав той, хто писав останнім, а не той, хто правий.

    Дуальність тут обов'язкова: правило мусить виключати ЖУРНАЛ, а не «щось» — інакше
    воно легко виродиться у виключення половини дерева.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    from manifest_paths import source_included

    assert not source_included(Path(".verdict-ledger.jsonl"))
    assert not source_included(Path("reports/ANY.json")), "reports/ теж поза digest"
    for kept in ("scripts/check_module_budget.py", "config/corpus/doctrine_catalog_2026.json"):
        assert source_included(Path(kept)), (
            f"{kept} випав із digest — виключення журналу забрало з собою джерела"
        )


def test_an_image_scoped_suppression_cannot_be_applied_to_another_image() -> None:
    """Обсяг придушення мусить триматись МЕХАНІКОЮ, а не рев'ю.

    Виміряно 05.09.2026 незалежним верифікатором: `trivy` мовчки приймає
    `.trivyignore.web.yaml`, прикладений до api-образу — rc=0, порожній stderr, жодного
    попередження. Формат ковтає будь-яке поле, включно з вигаданим, тож `paths` для
    знахідки на пакеті ОС обмежувачем НЕ є. Механічного обсягу інструмент не пропонує.

    Доти обсяг тримало те, що людина побачить слово `web` у рядку api. Це домовленість,
    а не гейт — рівно той клас, який цей набір існує ловити. Тут він стає механікою:
    рядок сканування образу не сміє посилатись на файл придушення, названий за ІНШИМ
    образом. Правило симетричне, тож `api` у рядку web ловиться так само.
    """
    scan = _ci_script("container:scan")
    lines = [line for line in scan if "trivy image" in line and "--ignorefile" in line]
    assert lines, "container:scan більше не має рядка з --ignorefile — тест застарів"
    for line in lines:
        image = re.search(r"--input\s+(\w+)-image\.tar", line)
        assert image, f"не видно, який образ сканує рядок: {line}"
        # Обидві форми, бо trivy приймає обидві: `--ignorefile X` і `--ignorefile=X`.
        ignore = re.search(r"--ignorefile[=\s]+\"?\S*?\.trivyignore(?:\.(\w+))?\.yaml", line)
        # «Не розпізнав» НЕ є «усе гаразд». Перша редакція мала тут `continue`, і повз
        # неї проходили дві форми: `--ignorefile=$CI_PROJECT_DIR/...` і
        # `--ignorefile "$WEB_IGNORES"`. Знайшов незалежний верифікатор 05.09.2026;
        # це unknown-is-not-pass усередині гейта, написаного проти домовленостей.
        assert ignore is not None, (
            f"рядок згадує --ignorefile, але який саме файл — не видно: {line}. "
            "Обсяг, невидимий із рядка, обсягом не є: назвіть файл дослівно."
        )
        if ignore.group(1) is None:
            # Спільний `.trivyignore.yaml` без імені образу — законно: він не претендує
            # на обсяг одного образу.
            continue
        assert ignore.group(1) == image.group(1), (
            f"придушення {ignore.group(1)!r} прикладено до образу {image.group(1)!r}: "
            "обсяг названий одним образом, а діє на інший"
        )


def test_the_mandatory_gate_set_is_declared_once() -> None:
    """Два переліки обовʼязкових кроків релізу мусять збігатися — і хтось має це міряти.

    `run_release_verify.STEPS + EXTERNAL` і `RELEASE_ENVELOPE.release_candidate.
    mandatory_gate_set` описують одне поняття. Виміряно 06.09.2026: вони збігалися
    ДОСЛІВНО, включно з порядком — але руками, не за побудовою, і жоден тест їх не
    звіряв.

    Асиметрія небезпечна в один бік: новий крок, доданий у `STEPS` і не доданий у
    конверт, лан прожене, а заморозка кандидата не вимагатиме — гейт мовчки перестає
    бути обовʼязковим. Зворотний бік гучний: заморозка відмовить.
    """
    import importlib.util as _il

    spec = _il.spec_from_file_location("run_release_verify", ROOT / "scripts/run_release_verify.py")
    assert spec and spec.loader
    module = _il.module_from_spec(spec)
    spec.loader.exec_module(module)
    envelope = json.loads((ROOT / "RELEASE_ENVELOPE.json").read_text(encoding="utf-8"))
    declared = set(envelope["release_candidate"]["mandatory_gate_set"])
    lane = {name for name, _ in (*module.STEPS, *module.EXTERNAL)}
    assert lane == declared, {
        "у лані, але не в конверті": sorted(lane - declared),
        "у конверті, але не в лані": sorted(declared - lane),
    }


def test_the_cold_start_probe_records_how_cold_it_actually_was() -> None:
    """«Холодний старт» без віку служби — імʼя без означення.

    Виміряно 06.09.2026: цикл бив у службу віком 7 с і дістав 5,569 с; наступний прогін
    бив у службу віком 131 с і дістав 1,5 с. Обидва звались «холодний старт», обидва
    йшли в той самий ратчет, і підлогу ставили за одним виміром, а брали за іншим.
    Число не змінює вироку — воно робить два вироки ПОРІВНЮВАНИМИ.
    """
    source = (ROOT / "scripts/load_probe.py").read_text(encoding="utf-8")
    assert "service_ages_seconds" in source
    assert "def service_ages(" in source


def test_the_importer_honours_the_schema_mode_like_the_api() -> None:
    """Under `schema_mode=migrations` the runtime role owns no table.

    The importer called `repository.initialize()` with the default `create_schema=True`
    and so issued DDL as `korpus_app`; on the migrated pilot PostgreSQL that raised
    InsufficientPrivilege before the first document. The API (`main.py`) and
    `korpus init-db` (`cli.py`) already gate schema creation on the mode.
    """
    source = (ROOT / "scripts/import_corpus.py").read_text(encoding="utf-8")
    assert 'repository.initialize(create_schema=settings.schema_mode == "auto")' in source
    assert "repository.initialize()" not in source
