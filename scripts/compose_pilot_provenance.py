"""Bind the synthetic Compose smoke to a frozen Git context and measured image IDs."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from compose_pilot_environment import (
    SERVICES,
    SmokeFailure,
    parse_services,
    require,
    sanitize,
)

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
