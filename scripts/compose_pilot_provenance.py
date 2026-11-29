"""Bind the synthetic Compose smoke to a frozen Git context and measured image IDs."""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import stat
import subprocess
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from compose_pilot_environment import (
    PROFILE_RELATIVE,
    SERVICES,
    SmokeFailure,
    parse_services,
    require,
    sanitize,
)
from trusted_system_tools import git_environment, git_executable

GIT_ID = re.compile(r"[a-f0-9]{40}")
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")
CONTAINER_ID = re.compile(r"[a-f0-9]{64}")
PULLED_IMAGE = re.compile(r"[a-zA-Z0-9/_.:-]+@sha256:[a-f0-9]{64}")
BUILD_DOCKERFILES = {
    "api": "apps/api/Dockerfile",
    "migrate": "apps/api/Dockerfile",
    "web": "apps/web/Dockerfile",
    "worker": "apps/api/Dockerfile",
}
CONTAINER_PROJECTION = (
    "[{{json .Id}},{{json .Image}},"
    '{{json (index .Config.Labels "com.docker.compose.project")}},'
    '{{json (index .Config.Labels "com.docker.compose.service")}}]'
)
RUN_FIELDS = ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB")


def git(root: Path, *arguments: str) -> bytes:
    executable = git_executable()
    require(executable, "trusted Git executable is unavailable")
    assert executable is not None
    try:
        result = subprocess.run(
            [
                executable,
                "--no-replace-objects",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "tar.umask=0022",
                *arguments,
            ],
            cwd=root,
            env=git_environment(),
            capture_output=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise SmokeFailure("Git source verification exceeded its deadline") from exc
    require(result.returncode == 0, "Git could not establish the smoke source identity")
    return result.stdout


def clean_checkout(root: Path, commit: str) -> None:
    require(
        Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").strip())) == root,
        "Compose source must be a Git checkout root",
    )
    require(
        git(root, "rev-parse", "HEAD").decode("ascii").strip() == commit,
        "Compose source HEAD moved",
    )
    require(
        not git(root, "status", "--porcelain=v1", "--untracked-files=normal"),
        "Compose source is dirty or contains untracked paths",
    )


def tree_files(root: Path, tree: str) -> dict[Path, tuple[int, str]]:
    inventory: dict[Path, tuple[int, str]] = {}
    for record in git(root, "ls-tree", "-r", "-z", tree).split(b"\0"):
        if not record:
            continue
        header, name = record.split(b"\t", 1)
        mode, kind, object_id = header.decode("ascii").split()
        relative = Path(name.decode("utf-8"))
        require(
            mode in {"100644", "100755"}
            and kind == "blob"
            and GIT_ID.fullmatch(object_id)
            and relative not in inventory
            and not relative.is_absolute()
            and not {"..", ".git"}.intersection(relative.parts),
            "Git tree contains an unsupported Compose context entry",
        )
        inventory[relative] = (int(mode[3:], 8), object_id)
    require(inventory, "Compose context cannot be empty")
    return inventory


def snapshot_digest(
    context: Path,
    inventory: dict[Path, tuple[int, str]],
    *,
    archived: bool = True,
) -> str:
    directories = {parent for relative in inventory for parent in relative.parents}
    if archived:
        found = {path.relative_to(context) for path in context.rglob("*")}
        require(
            found == set(inventory) | (directories - {Path(".")}), "Compose context paths changed"
        )
    digest = hashlib.sha256()
    for relative, (mode, object_id) in sorted(inventory.items()):
        path = context / relative
        metadata = path.lstat()
        observed_mode = stat.S_IMODE(metadata.st_mode)
        require(
            stat.S_ISREG(metadata.st_mode)
            and (observed_mode == mode if archived else observed_mode & 0o100 == mode & 0o100),
            "Compose context path kind or mode changed",
        )
        payload = path.read_bytes()
        expected = hashlib.sha1(f"blob {len(payload)}\0".encode(), usedforsecurity=False)
        expected.update(payload)
        require(expected.hexdigest() == object_id, "Compose context bytes differ from Git tree")
        digest.update(relative.as_posix().encode("utf-8") + b"\0")
        digest.update(mode.to_bytes(2, "big") + hashlib.sha256(payload).digest())
    return digest.hexdigest()


@dataclass(frozen=True)
class FrozenSource:
    checkout: Path
    directory: Path
    commit: str
    tree: str
    files: dict[Path, tuple[int, str]]
    sha256: str

    @classmethod
    def capture(cls, checkout: Path, directory: Path) -> FrozenSource:
        checkout = checkout.resolve()
        commit = git(checkout, "rev-parse", "HEAD").decode("ascii").strip()
        require(GIT_ID.fullmatch(commit), "invalid Compose source commit")
        clean_checkout(checkout, commit)
        tree = git(checkout, "rev-parse", f"{commit}^{{tree}}").decode("ascii").strip()
        require(GIT_ID.fullmatch(tree), "invalid Compose source tree")
        files = tree_files(checkout, tree)
        payload = git(checkout, "archive", "--format=tar", commit)
        try:
            with tarfile.open(fileobj=io.BytesIO(payload), mode="r:") as archive:
                archive.extractall(directory, filter="data")
        except tarfile.TarError as exc:
            raise SmokeFailure("Git did not produce a regular source archive") from exc
        frozen = cls(checkout, directory, commit, tree, files, snapshot_digest(directory, files))
        frozen.verify_checkout()
        return frozen

    def verify_checkout(self) -> None:
        clean_checkout(self.checkout, self.commit)
        require(
            snapshot_digest(self.checkout, self.files, archived=False) == self.sha256,
            "Compose checkout bytes differ from frozen context",
        )

    def verify(self) -> None:
        self.verify_checkout()
        require(snapshot_digest(self.directory, self.files) == self.sha256, "Compose context drift")

    def report(self) -> dict[str, object]:
        return {
            "source_commit": self.commit,
            "tracked_source_dirty": False,
            "source_tree": self.tree,
            "build_context": {
                "scope": "git_archive_verified_against_tree",
                "sha256": self.sha256,
                "tracked_files": len(self.files),
                "input_sha256": context_inputs(self.directory, self.files),
            },
            "runner": runner_identity(self.commit),
        }


def context_inputs(directory: Path, files: dict[Path, tuple[int, str]]) -> dict[str, str]:
    inputs = [
        PROFILE_RELATIVE,
        ".dockerignore",
        "apps/api/requirements.runtime.lock",
        "apps/api/requirements.dev.lock",
        "apps/web/package-lock.json",
        "apps/api/Dockerfile",
        "apps/web/Dockerfile",
    ]
    observed = {
        name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in inputs
    }
    migration_paths = [
        path for path in sorted(files) if path.is_relative_to("apps/api/migrations/versions")
    ]
    require(migration_paths, "Compose build context has no tracked migrations")
    migrations = hashlib.sha256()
    for relative in migration_paths:
        migrations.update(relative.as_posix().encode() + b"\0")
        migrations.update(hashlib.sha256((directory / relative).read_bytes()).digest())
    observed["apps/api/migrations/versions"] = migrations.hexdigest()
    return observed


def runner_identity(commit: str) -> dict[str, object]:
    identity = {"platform": platform.system(), "architecture": platform.machine()}
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return {"kind": "local", **identity}
    required = {field: os.environ.get(field, "") for field in RUN_FIELDS}
    require(
        os.environ.get("GITHUB_SHA") == commit and all(required.values()),
        "GitHub Actions did not identify the exact Compose source",
    )
    return {"kind": "github-actions", **identity, **required}


def image_references(
    configuration: dict[str, Any],
    project: str,
    source: Path,
) -> dict[str, str]:
    services = configuration["services"]
    require(set(services) == SERVICES, "Compose image plan has incomplete or unexpected services")
    result: dict[str, str] = {}
    for service, specification in sorted(services.items()):
        if service in BUILD_DOCKERFILES:
            build = specification.get("build")
            require(
                isinstance(build, dict)
                and set(build) == {"context", "dockerfile"}
                and Path(build["context"]).resolve() == source
                and (source / build["dockerfile"]).resolve() == source / BUILD_DOCKERFILES[service]
                and "image" not in specification,
                "Compose build does not match the frozen build plan",
            )
            result[service] = f"{project}-{service}"
        else:
            reference = specification.get("image")
            require(
                isinstance(reference, str)
                and PULLED_IMAGE.fullmatch(reference)
                and "build" not in specification,
                "Compose external image does not have an immutable pin",
            )
            result[service] = reference
    return result


def image_id(output: str) -> str:
    value = output.strip()
    require(IMAGE_ID.fullmatch(value), "Docker did not return one immutable image ID")
    return value


DockerExecute = Callable[[list[str], int], str]
Cohort = dict[str, tuple[str, str]]


def resolved_image_ids(
    references: dict[str, str],
    docker: list[str],
    execute: DockerExecute,
) -> dict[str, str]:
    command = [*docker, "image", "inspect", "--format", "{{.Id}}"]
    return {service: image_id(execute([*command, ref], 30)) for service, ref in references.items()}


def container_inventory(owned: list[str]) -> set[str]:
    identities = set(owned)
    require(
        len(owned) == len(identities) == len(SERVICES)
        and all(CONTAINER_ID.fullmatch(value) for value in owned),
        "Compose container inventory is incomplete, malformed, or duplicated",
    )
    return identities


def inspect_owned_images(
    project: str,
    owned: list[str],
    expected: dict[str, str],
    docker: list[str],
    execute: DockerExecute,
) -> Cohort:
    container_inventory(owned)
    command = [*docker, "inspect", "--type", "container", "--format", CONTAINER_PROJECTION, *owned]
    raw = execute(command, 30)
    return runtime_images(project, owned, [json.loads(row) for row in raw.splitlines()], expected)


def runtime_images(
    project: str,
    owned_ids: list[str],
    inspections: list[list[str]],
    expected: dict[str, str],
) -> Cohort:
    seen: Cohort = {}
    identities = container_inventory(owned_ids)
    require(
        len(inspections) == len(expected) and set(expected) == SERVICES,
        "Compose inspection does not cover all expected services",
    )
    for container, actual, actual_project, service in inspections:
        require(actual_project == project and service in expected, "foreign Compose container")
        require(container in identities and service not in seen, "duplicate or unowned container")
        identities.remove(container)
        require(actual == expected[service], "running Compose image differs from prepared image")
        seen[service] = (container, actual)
    return seen


RUNTIME_FACTS = {
    "database": "postgresql",
    "object_store": "local",
    "object_root": "/data/objects",
    "quarantine_root": "/data/quarantine",
    "process_uid": 10001,
    "object_owner_uid": 10001,
    "quarantine_owner_uid": 10001,
    "malware_scan": "clamd",
    "ingestion": "durable_async",
    "auth": "jwt",
    "review_separation": True,
    "schema": "migrations",
}


def check_service_readiness(services: dict[str, dict[str, Any]]) -> None:
    require(set(services) == SERVICES, "Compose did not create every expected service")
    for name, state in services.items():
        if name == "migrate":
            require(
                state["state"] == "exited" and state["exit_code"] == 0,
                "initialization service did not succeed",
            )
        else:
            require(state["state"] == "running", "runtime service is not running")
            if name != "worker":
                require(state["health"] == "healthy", "runtime service is not healthy")


def safe_docker_diagnostics(compose: DockerExecute, secrets: list[str]) -> dict[str, object]:
    commands = {"service_states_at_failure": ["ps", "--all", "--format", "json"]}
    commands.update(
        (f"sanitized_{name}_diagnostics", ["logs", "--no-color", "--tail", "25", name])
        for name in sorted(SERVICES)
    )
    result: dict[str, object] = {}
    for name, arguments in commands.items():
        try:
            output = compose(arguments, 20)
            result[name] = (
                parse_services(output)
                if arguments[0] == "ps"
                else sanitize(output, secrets)[-6000:]
            )
        except (SmokeFailure, OSError, ValueError, KeyError, TypeError):
            result[name] = "unavailable"
    return result


def safe_failure(error: Exception) -> str:
    return str(error) if isinstance(error, SmokeFailure) else type(error).__name__
