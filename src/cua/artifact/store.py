"""The `ArtifactStore` Protocol and its one implementation: the filesystem (Constitution IX
— no database). Capability artifacts are YAML files under `<base_dir>/<name>/vN.yaml`
(spec FR-006, FR-016); PostgreSQL/object storage are the documented, unbuilt production
upgrade path behind this same Protocol."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import yaml

from cua.artifact.models import CapabilitySpec, ReviewState


def compute_content_hash(spec: CapabilitySpec) -> str:
    """Hash the canonicalized artifact content, excluding the `content_hash` field itself
    (and the review/approval bookkeeping fields, which are provenance, not content)."""
    canonical = spec.model_dump(
        mode="json",
        exclude={"content_hash", "review_state", "approved_at", "approved_by"},
    )
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


class ArtifactStore(Protocol):
    """The one interface every caller uses to persist and retrieve capability artifacts."""

    def save(self, spec: CapabilitySpec) -> None: ...

    def load(self, name: str, version: int | None = None) -> CapabilitySpec: ...

    def list(self) -> list[CapabilitySpec]: ...

    def approve(self, name: str, version: int, *, approved_by: str | None = None) -> None: ...

    def next_version(self, name: str) -> int:
        """The version number a new discovery run under `name` should be saved as (FR-049:
        1 if `name` is new, otherwise one past the highest existing version — a new draft,
        never an overwrite)."""
        ...


class FilesystemArtifactStore:
    """Filesystem/YAML implementation of `ArtifactStore`."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir

    def _capability_dir(self, name: str) -> Path:
        return self._base_dir / name

    def _version_path(self, name: str, version: int) -> Path:
        return self._capability_dir(name) / f"v{version}.yaml"

    def next_version(self, name: str) -> int:
        existing = self._existing_versions(name)
        return max(existing, default=0) + 1

    def _existing_versions(self, name: str) -> list[int]:
        capability_dir = self._capability_dir(name)
        if not capability_dir.is_dir():
            return []
        versions: list[int] = []
        for path in capability_dir.glob("v*.yaml"):
            try:
                versions.append(int(path.stem[1:]))
            except ValueError:
                continue
        return sorted(versions)

    def save(self, spec: CapabilitySpec) -> None:
        """Persist `spec` under its `(name, version)`. The store recomputes `content_hash`
        from the canonical content — a caller-supplied hash that disagrees with the actual
        content is never trusted (FR-049: a new discovery run under an existing name is
        saved as a new draft version, never overwriting an existing one in place)."""
        capability_dir = self._capability_dir(spec.name)
        capability_dir.mkdir(parents=True, exist_ok=True)

        finalized = spec.model_copy(update={"content_hash": compute_content_hash(spec)})
        payload = finalized.model_dump(mode="json")
        path = self._version_path(spec.name, spec.version)
        path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")

    def load(self, name: str, version: int | None = None) -> CapabilitySpec:
        resolved_version = version if version is not None else self._resolve_current_version(name)
        path = self._version_path(name, resolved_version)
        if not path.is_file():
            raise FileNotFoundError(f"No capability artifact at {path}")
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        return CapabilitySpec.model_validate(payload)

    def _resolve_current_version(self, name: str) -> int:
        """The current approved version if one exists, otherwise the latest draft."""
        versions = self._existing_versions(name)
        if not versions:
            raise FileNotFoundError(f"No capability artifact named {name!r}")
        approved = [v for v in versions if self.load(name, v).review_state == ReviewState.APPROVED]
        return max(approved) if approved else max(versions)

    def list(self) -> list[CapabilitySpec]:
        if not self._base_dir.is_dir():
            return []
        specs: list[CapabilitySpec] = []
        for capability_dir in sorted(self._base_dir.iterdir()):
            if not capability_dir.is_dir():
                continue
            for version in self._existing_versions(capability_dir.name):
                specs.append(self.load(capability_dir.name, version))
        return specs

    def approve(self, name: str, version: int, *, approved_by: str | None = None) -> None:
        """The sole path that moves `review_state` to `approved` (FR-048) — never automatic."""
        spec = self.load(name, version)
        approved = spec.model_copy(
            update={
                "review_state": ReviewState.APPROVED,
                "approved_at": datetime.now(UTC),
                "approved_by": approved_by,
            }
        )
        path = self._version_path(name, version)
        path.write_text(
            yaml.safe_dump(approved.model_dump(mode="json"), sort_keys=False), encoding="utf-8"
        )
