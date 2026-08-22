"""Load-bearing test (Constitution Principle VII): the capability artifact schema must
round-trip through the filesystem store with no loss, and its schema/content-hash/
review-state fields must survive the round trip intact."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from cua.artifact.models import (
    CapabilitySpec,
    Checkpoint,
    CheckpointCondition,
    ReviewState,
    StepSpec,
)
from cua.artifact.store import FilesystemArtifactStore, compute_content_hash
from cua.surface.protocol import NavigateAction


def _build_spec() -> CapabilitySpec:
    step = StepSpec(
        index=0,
        action_template=NavigateAction(url="http://localhost:8000/"),
        checkpoint=Checkpoint(
            description="Search page loaded",
            condition=CheckpointCondition(kind="url_matches", value="localhost:8000"),
        ),
        human_confirmed_when_recorded=True,
    )
    draft = CapabilitySpec(
        name="lookup-member-balance",
        version=1,
        schema_version="1.0",
        content_hash="placeholder",
        review_state=ReviewState.DRAFT,
        source_application="mock-legacy-cu-console",
        source_application_version="variant-a@1.0",
        goal_description="Look up a member by ID and read their current savings balance.",
        steps=[step],
        success_condition=Checkpoint(
            description="Savings balance visible",
            condition=CheckpointCondition(kind="element_present", target_label="savings_balance"),
        ),
        created_at=datetime(2026, 8, 22, tzinfo=UTC),
    )
    real_hash = compute_content_hash(draft)
    return draft.model_copy(update={"content_hash": real_hash})


def test_round_trip_preserves_all_fields(tmp_path: Path) -> None:
    spec = _build_spec()
    store = FilesystemArtifactStore(base_dir=tmp_path)

    store.save(spec)
    loaded = store.load(spec.name, spec.version)

    assert loaded == spec


def test_schema_version_content_hash_review_state_survive(tmp_path: Path) -> None:
    spec = _build_spec()
    store = FilesystemArtifactStore(base_dir=tmp_path)

    store.save(spec)
    loaded = store.load(spec.name, spec.version)

    assert loaded.schema_version == spec.schema_version
    assert loaded.content_hash == spec.content_hash
    assert loaded.content_hash != "placeholder"
    assert loaded.review_state == ReviewState.DRAFT


def test_content_hash_is_recomputed_from_canonical_content(tmp_path: Path) -> None:
    spec = _build_spec()
    store = FilesystemArtifactStore(base_dir=tmp_path)

    # Saving a spec whose content_hash field disagrees with its actual content must not
    # persist the stale hash — the store is the source of truth for content-addressing.
    tampered = spec.model_copy(update={"content_hash": "sha256:not-the-real-hash"})
    store.save(tampered)
    loaded = store.load(spec.name, spec.version)

    assert loaded.content_hash == compute_content_hash(spec)
    assert loaded.content_hash != "sha256:not-the-real-hash"


def test_load_missing_capability_raises(tmp_path: Path) -> None:
    store = FilesystemArtifactStore(base_dir=tmp_path)

    with pytest.raises(FileNotFoundError):
        store.load("does-not-exist", 1)
