"""Restore-tested distribution of the Q&A supplement."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from build import ROOT, require, sha, validate
from offline import build as offline_build

PUBLIC = {"README.md", "docs/.nojekyll", "docs/index.html", "docs/style.css",
          "docs/app.mjs", "docs/corpus.mjs", "docs/data.json"}


def inventory(root):
    files = {}
    for path in root.rglob("*"):
        require(not path.is_symlink(), "symbolic link")
        if path.is_dir():
            continue
        require(path.is_file(), "nonregular member")
        files[path.relative_to(root).as_posix()] = path
    return files


def zip_files(files, output):
    with ZipFile(output, "w") as zip_file:
        for name, path in sorted(files.items()):
            meta = ZipInfo(name, (2026, 11, 29, 0, 0, 0))
            meta.create_system = 3
            meta.external_attr = 0o100644 << 16
            zip_file.writestr(meta, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=9)


def pack(root, target, restored):
    files = inventory(root)
    duplicate = target.with_suffix(".repeat")
    zip_files(files, target)
    zip_files(files, duplicate)
    require(sha(target) == sha(duplicate), "nondeterministic package")
    duplicate.unlink()
    restored.mkdir()
    with ZipFile(target) as archive:
        require(archive.namelist() == sorted(files) and archive.testzip() is None, "bad archive inventory")
        archive.extractall(restored)
    require({name: sha(path) for name, path in files.items()} ==
            {name: sha(path) for name, path in inventory(restored).items()}, "restore bytes differ")


def run(root, command):
    result = subprocess.run(command, cwd=root, text=True, capture_output=True)
    if result.returncode:
        print(result.stdout + result.stderr, file=sys.stderr)
        raise ValueError(f"failed verification, exit {result.returncode}")
    return result.stdout


def main(output):
    require(not output.exists(), "release output exists")
    validate(ROOT)
    with TemporaryDirectory(dir=output.parent) as scratch:
        temp = Path(scratch)
        working = temp / "working"
        working.mkdir()
        for name in ("demo", "source_notes", "workers", "verification"):
            shutil.copytree(ROOT / name, working / name, ignore=shutil.ignore_patterns("__pycache__"))
        delivery = temp / "delivery"
        delivery.mkdir()
        site = delivery / "KORPUS_GITHUB_05.zip"
        evidence = delivery / "KORPUS_REPOSITORY_RECORDS_05.zip"
        offline = delivery / "KORPUS_OFFLINE_05.html"
        require(inventory(working / "demo").keys() == PUBLIC, "public allowlist mismatch")
        checks = temp / "public-check"
        pack(working / "demo", site, checks)
        offline_build(site, offline)
        demo_files = inventory(working / "demo")
        require(all(sha(checks / name) == sha(source) for name, source in demo_files.items()), "public check mismatch")
        (working / "verification/execution.txt").write_text(
            run(working, ("node", "--test", "verification/test.mjs")) +
            run(working, (sys.executable, "-B", "verification/browser.py", str(offline))),
            encoding="utf-8",
        )
        manifest = working / "SHA256SUMS.txt"
        manifest.write_text("".join(f"{sha(path)}  {name}\n" for name, path in sorted(inventory(working).items())),
                            encoding="utf-8")
        restored = temp / "restored"
        pack(working, evidence, restored)
        validate(restored)
        run(restored, ("sha256sum", "--strict", "-c", "SHA256SUMS.txt"))
        final_checks = run(restored, (sys.executable, "-O", "-B", "verification/structural.py"))
        (delivery / "VERIFICATION.txt").write_text(final_checks + (restored / "verification/execution.txt").read_text(),
                                                  encoding="utf-8")
        (delivery / "SHA256SUMS.txt").write_text("".join(f"{sha(file)}  {file.name}\n" for file in (site, evidence, offline)),
                                                encoding="utf-8")
        delivery.rename(output)
    print(json.dumps({"public_files": len(PUBLIC), "cards": 63, "status": "PASS"}))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
