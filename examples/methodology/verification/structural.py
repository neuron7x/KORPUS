from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from build import ROOT, require, validate


def check_rejection(transform, error):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for directory in ("demo", "source_notes", "workers"):
            shutil.copytree(ROOT / directory, root / directory)
        transform(root)
        try:
            validate(root)
        except ValueError as exc:
            require(error in str(exc), f"incorrect rejection: {exc}")
        else:
            raise ValueError("negative control was accepted")


validate()
check_rejection(lambda root: (root / "demo/docs/data.json").write_text("{}"), "derived publication differs")
check_rejection(lambda root: (root / "workers/metrics.json").write_text("[]"), "worker digest mismatch")
check_rejection(lambda root: (root / "source_notes/base-public.json").write_text("{}"), "v03 base changed")
check_rejection(lambda root: (root / "source_notes/retrieval-profiles.json").write_text("{}"), "retrieval profile inventory")
print("Structural: 5/5 (control, altered publication, altered worker, altered base, incomplete retrieval profiles)")
