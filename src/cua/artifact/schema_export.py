"""Generates the committed JSON Schema for `CapabilitySpec` (spec FR-016, R2.7) — the
machine-checkable half of the artifact contract a calling agent validates against. Run as
`python -m cua.artifact.schema_export` to regenerate `artifact/schema/capability.schema.json`
after any change to `cua.artifact.models`."""

from __future__ import annotations

import json
from pathlib import Path

from cua.artifact.models import CapabilitySpec

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "capability.schema.json"


def generate_schema() -> dict[str, object]:
    return CapabilitySpec.model_json_schema()


def write_schema(path: Path = DEFAULT_SCHEMA_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    schema = generate_schema()
    path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    written_to = write_schema()
    print(f"Wrote {written_to}")
