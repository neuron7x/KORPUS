"""Publish exact successful scanner outputs and safe refusal diagnostics."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scripts.coverage_execution_contract import write_json
from scripts.scanner_engine_result import read_output
from scripts.scanner_stdlib_result import structural_summary
from scripts.source_security_contract import EXECUTION_NAMES, SCHEMA
from scripts.source_security_source import runner_temporary

DIAGNOSTIC_PATHS = (
    "gitleaks.log",
    "gitleaks.json",
    "gitleaks-profile/cpu.pprof",
)
RECEIPT = "source-security-receipt.json"
Scan = Callable[[Path, Path, dict[str, Any]], dict[str, bytes]]


def _exit_codes(receipt: dict[str, Any]) -> dict[str, int]:
    executions = receipt.get("executions")
    if not isinstance(executions, list):
        return {}
    exit_codes = {}
    for tool in EXECUTION_NAMES:
        matches = [
            item.get("exit_code")
            for item in executions
            if isinstance(item, dict) and item.get("tool") == tool
        ]
        if len(matches) == 1 and type(matches[0]) is int and -255 <= matches[0] <= 255:
            exit_codes[tool] = matches[0]
    return exit_codes


def _diagnostic_member(source: Path, name: str) -> dict[str, Any]:
    relative = Path(name)
    try:
        raw = read_output(source / relative, source)
    except (OSError, ValueError):
        return {"available": False}
    try:
        result = json.loads(structural_summary(source, relative, raw))
    except ValueError:
        result = {
            "parse_failed": True,
            "source_bytes": len(raw),
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "raw_content_exported": False,
        }
    return {"available": True, **result}


def _refusal(receipt: dict[str, Any], native: Path | None) -> dict[str, Any]:
    return {
        "schema": "korpus.source-security-diagnostics.v1",
        "status": "FAIL",
        "production_authorized": False,
        "exit_codes": _exit_codes(receipt),
        "members": {
            name: _diagnostic_member(native, name) if native else {"available": False}
            for name in DIAGNOSTIC_PATHS
        },
    }


def _capture(
    collect: Scan, native: Path, temporary: Path, receipt: dict[str, Any]
) -> dict[str, bytes] | None:
    try:
        return collect(native, temporary, receipt)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        receipt["error"] = f"{type(error).__name__}: {error}"
        return None


def publish(root: Path, collect: Scan) -> dict[str, Any]:
    output = root / "var/source-security"
    output.mkdir(parents=True, exist_ok=False)
    receipt: dict[str, Any] = {"schema": SCHEMA, "status": "FAIL", "production_authorized": False}
    try:
        with TemporaryDirectory(
            prefix="korpus-source-security-", dir=runner_temporary(root)
        ) as path:
            temporary = Path(path)
            native = temporary / "native"
            native.mkdir(mode=0o700)
            members = _capture(collect, native, temporary, receipt)
            if members is None:
                write_json(output / RECEIPT, _refusal(receipt, native))
            else:
                for name, raw in members.items():
                    (output / name).write_bytes(raw)
                write_json(output / RECEIPT, receipt)
    except (OSError, ValueError) as error:
        receipt.update(status="FAIL", error=f"{type(error).__name__}: {error}")
        write_json(output / RECEIPT, _refusal(receipt, None))
    return receipt
