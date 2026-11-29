"""Materialize the exact tracked Git tree as the disposable Compose build context."""

from __future__ import annotations

import hashlib
import io
import os
import platform
import re
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from compose_pilot_environment import PROFILE_RELATIVE, SmokeFailure, require
from trusted_system_tools import git_environment, git_executable

GIT_ID = re.compile(r"[a-f0-9]{40}")
BLOB_SIZE = re.compile(rb"(?:0|[1-9][0-9]*)")
RUN_FIELDS = ("GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_JOB")
BlobInventory = dict[Path, tuple[int, bytes]]


def git(root: Path, *arguments: str, payload: bytes | None = None) -> bytes:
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
                *arguments,
            ],
            cwd=root,
            env=git_environment(),
            input=payload,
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
    listing = git(root, "ls-tree", "-r", "-z", tree)
    require(listing.endswith(b"\0"), "Git tree inventory has invalid record framing")
    inventory: dict[Path, tuple[int, str]] = {}
    for record in listing[:-1].split(b"\0"):
        require(record, "Git tree inventory contains an empty record")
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


def read_blob(stream: io.BytesIO, object_id: str) -> bytes:
    header = stream.readline().removesuffix(b"\n").split(b" ")
    require(
        len(header) == 3
        and header[:2] == [object_id.encode("ascii"), b"blob"]
        and BLOB_SIZE.fullmatch(header[2]),
        "Git blob batch returned an invalid header",
    )
    remaining = stream.getbuffer().nbytes - stream.tell()
    require(len(header[2]) <= len(str(remaining)), "Git blob batch size exceeds its output")
    size = int(header[2])
    require(size < remaining, "Git blob batch ended early")
    payload = stream.read(size)
    require(len(payload) == size and stream.read(1) == b"\n", "Git blob batch lost framing")
    return payload


def materialize_tree(checkout: Path, directory: Path, tree: str) -> BlobInventory:
    objects = tree_files(checkout, tree)
    requested = b"".join(f"{object_id}\n".encode("ascii") for _, object_id in objects.values())
    captured = io.BytesIO(git(checkout, "cat-file", "--batch", payload=requested))
    files: BlobInventory = {}
    for relative, (mode, object_id) in objects.items():
        payload = read_blob(captured, object_id)
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(payload)
        target.chmod(mode)
        files[relative] = (mode, hashlib.sha256(payload).digest())
    require(not captured.read(1), "Git blob batch contains an unexpected trailer")
    return files


def snapshot_digest(
    context: Path,
    inventory: BlobInventory,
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
    for relative, (mode, expected_sha256) in sorted(inventory.items()):
        path = context / relative
        metadata = path.lstat()
        observed_mode = stat.S_IMODE(metadata.st_mode)
        require(
            stat.S_ISREG(metadata.st_mode)
            and (observed_mode == mode if archived else observed_mode & 0o100 == mode & 0o100),
            "Compose context path kind or mode changed",
        )
        observed_sha256 = hashlib.sha256(path.read_bytes()).digest()
        require(observed_sha256 == expected_sha256, "Compose context bytes differ from Git tree")
        digest.update(relative.as_posix().encode("utf-8") + b"\0")
        digest.update(mode.to_bytes(2, "big") + observed_sha256)
    return digest.hexdigest()


@dataclass(frozen=True)
class FrozenSource:
    checkout: Path
    directory: Path
    commit: str
    tree: str
    files: BlobInventory
    sha256: str

    @classmethod
    def capture(cls, checkout: Path, directory: Path) -> FrozenSource:
        checkout = checkout.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        require(
            not directory.is_symlink() and not any(directory.iterdir()),
            "Compose context destination is not a fresh directory",
        )
        commit = git(checkout, "rev-parse", "HEAD").decode("ascii").strip()
        require(GIT_ID.fullmatch(commit), "invalid Compose source commit")
        clean_checkout(checkout, commit)
        tree = git(checkout, "rev-parse", f"{commit}^{{tree}}").decode("ascii").strip()
        require(GIT_ID.fullmatch(tree), "invalid Compose source tree")
        files = materialize_tree(checkout, directory, tree)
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
                "scope": "git_blob_snapshot_verified_against_tree",
                "sha256": self.sha256,
                "tracked_files": len(self.files),
                "input_sha256": context_inputs(self.directory, self.files),
            },
            "runner": runner_identity(self.commit),
        }


def context_inputs(directory: Path, files: BlobInventory) -> dict[str, str]:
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
        migrations.update(files[relative][1])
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
