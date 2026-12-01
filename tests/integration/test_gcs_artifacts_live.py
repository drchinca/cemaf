"""Opt-in round trip through a real GCS bucket.

Run with:
    CEMAF_GCS_TEST_BUCKET=<bucket> uv run pytest -q tests/integration/test_gcs_artifacts_live.py
"""

from __future__ import annotations

import os
import uuid

import pytest

from cemaf.context.patch import SecurityLevel
from cemaf.persistence.gcs_artifacts import GCSArtifactRegistry

BUCKET_ENV = "CEMAF_GCS_TEST_BUCKET"


@pytest.mark.asyncio
async def test_live_bucket_round_trip_is_content_addressed_and_idempotent() -> None:
    bucket_name = os.getenv(BUCKET_ENV)
    if not bucket_name:
        pytest.skip(f"{BUCKET_ENV} not set")
    pytest.importorskip("google.cloud.storage")
    store = GCSArtifactRegistry.connect(
        bucket_name=bucket_name, tenant_id="cemaf-live-test", reader_id="cemaf-live-test"
    )
    content = f"synthetic {uuid.uuid4()}".encode()

    ref = await store.put(artifact_id="round-trip", version=uuid.uuid4().hex, content=content)
    again = await store.put(artifact_id=ref.artifact_id, version=ref.version, content=content)

    assert again == ref
    assert ref.locator.startswith(f"gs://{bucket_name}/")
    assert await store.head(ref.artifact_id, ref.version) == ref
    assert (
        await store.resolve(ref=ref, principal_id="cemaf-live-test", clearance=SecurityLevel.INTERNAL)
        == content
    )
