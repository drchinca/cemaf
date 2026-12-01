"""Content-addressed GCS artifact store, exercised against an in-memory bucket."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

import pytest

from cemaf.context.manifest import ContentDigest
from cemaf.context.patch import SecurityLevel
from cemaf.persistence.artifacts import (
    ArtifactAccessDeniedError,
    ArtifactIntegrityError,
    ArtifactResolver,
    SQLiteArtifactRegistry,
)
from cemaf.persistence.gcs_artifacts import REF_METADATA_KEY, GCSArtifactRegistry

TENANT = "tenant-a"
READER = "bench-runner"
BUCKET = "synthetic-bucket"


class PreconditionFailedError(Exception):
    """Stands in for GCS's 412 on a create-only upload to a live key."""


class MemoryBlob:
    """One object in a MemoryBucket; mirrors the Blob calls the store makes."""

    def __init__(self, *, bucket: MemoryBucket, name: str) -> None:
        self.bucket = bucket
        self.name = name
        stored = bucket.objects.get(name)
        self.metadata: dict[str, str] | None = dict(stored[1]) if stored else None

    def exists(self) -> bool:
        return self.name in self.bucket.objects

    def upload_from_string(self, data: bytes, content_type: str, if_generation_match: int) -> None:
        self.bucket.uploads += 1
        if if_generation_match == 0 and self.name in self.bucket.objects:
            raise PreconditionFailedError(self.name)
        self.bucket.objects[self.name] = (bytes(data), dict(self.metadata or {}))
        self.bucket.content_types[self.name] = content_type

    def download_as_bytes(self) -> bytes:
        return self.bucket.objects[self.name][0]


class MemoryBucket:
    """A dict-backed bucket: name -> (bytes, metadata)."""

    def __init__(self, *, name: str) -> None:
        self.name = name
        self.objects: dict[str, tuple[bytes, dict[str, str]]] = {}
        self.content_types: dict[str, str] = {}
        self.uploads = 0

    def blob(self, blob_name: str) -> MemoryBlob:
        return MemoryBlob(bucket=self, name=blob_name)

    def list_blobs(self, prefix: str) -> Iterable[MemoryBlob]:
        return [MemoryBlob(bucket=self, name=key) for key in sorted(self.objects) if key.startswith(prefix)]


def _store(bucket: MemoryBucket, *, reader_id: str = READER) -> GCSArtifactRegistry:
    return GCSArtifactRegistry(bucket=bucket, tenant_id=TENANT, reader_id=reader_id)


@pytest.mark.asyncio
async def test_put_stores_content_addressed_object_and_returns_gs_ref() -> None:
    bucket = MemoryBucket(name=BUCKET)
    content = b'{"case_id": "synthetic-1"}\n'

    ref = await _store(bucket).put(
        artifact_id="cases.jsonl", version="v1", content=content, media_type="application/x-ndjson"
    )

    sha = ContentDigest.of(content).digest
    key = f"cemaf-artifacts/{TENANT}/cases.jsonl/v1/{sha}"
    assert ref.locator == f"gs://{BUCKET}/{key}"
    assert ref.digest.digest == sha
    assert ref.logical_bytes == len(content)
    assert bucket.objects[key][0] == content
    assert bucket.content_types[key] == "application/x-ndjson"
    assert isinstance(_store(bucket), ArtifactResolver)


@pytest.mark.asyncio
async def test_ids_with_slashes_cannot_collide_with_nested_keys() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)

    ref = await store.put(artifact_id="a/b", version="v1", content=b"one")
    other = await store.put(artifact_id="a", version="b/v1", content=b"two")

    assert ref.locator != other.locator
    assert await store.head("a/b", "v1") == ref
    assert await store.head("a", "b/v1") == other


@pytest.mark.asyncio
async def test_same_content_twice_is_idempotent_and_uploads_once() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)

    first = await store.put(artifact_id="cases", version="v1", content=b"abc")
    second = await store.put(artifact_id="cases", version="v1", content=b"abc")

    assert second == first
    assert bucket.uploads == 1


@pytest.mark.asyncio
async def test_different_content_for_a_pinned_revision_is_refused() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    await store.put(artifact_id="cases", version="v1", content=b"abc")

    with pytest.raises(ArtifactIntegrityError, match="cannot be replaced"):
        await store.put(artifact_id="cases", version="v1", content=b"abd")

    assert len(bucket.objects) == 1


@pytest.mark.asyncio
async def test_concurrent_identical_puts_settle_on_one_object() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)

    refs = await asyncio.gather(
        *(store.put(artifact_id="cases", version="v1", content=b"same") for _ in range(10))
    )

    assert len(bucket.objects) == 1
    assert {ref.digest for ref in refs} == {ContentDigest.of(b"same")}


@pytest.mark.asyncio
async def test_head_reads_the_ref_without_downloading() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")

    assert await store.head("cases", "v1") == ref
    with pytest.raises(ArtifactIntegrityError, match="missing"):
        await store.head("cases", "v2")


@pytest.mark.asyncio
async def test_resolve_returns_verified_bytes_for_the_reader() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")

    content = await store.resolve(ref=ref, principal_id=READER, clearance=SecurityLevel.INTERNAL)

    assert content == b"abc"


@pytest.mark.asyncio
async def test_resolve_refuses_tampered_bytes() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")
    key = ref.locator.removeprefix(f"gs://{BUCKET}/")
    bucket.objects[key] = (b"abd", bucket.objects[key][1])

    with pytest.raises(ArtifactIntegrityError, match="integrity"):
        await store.resolve(ref=ref, principal_id=READER, clearance=SecurityLevel.INTERNAL)


@pytest.mark.asyncio
async def test_resolve_refuses_a_ref_whose_digest_was_edited() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")
    forged = ref.model_copy(update={"digest": ContentDigest.of(b"other")})

    with pytest.raises(ArtifactIntegrityError):
        await store.resolve(ref=forged, principal_id=READER, clearance=SecurityLevel.INTERNAL)


@pytest.mark.asyncio
async def test_resolve_refuses_a_deleted_object() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")
    bucket.objects.clear()

    with pytest.raises(ArtifactIntegrityError, match="missing"):
        await store.resolve(ref=ref, principal_id=READER, clearance=SecurityLevel.INTERNAL)


@pytest.mark.asyncio
async def test_metadata_ref_not_matching_its_key_is_refused() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(artifact_id="cases", version="v1", content=b"abc")
    key = ref.locator.removeprefix(f"gs://{BUCKET}/")
    moved = key.replace("/v1/", "/v2/")
    bucket.objects[moved] = bucket.objects.pop(key)

    with pytest.raises(ArtifactIntegrityError, match="does not match its key"):
        await store.head("cases", "v2")
    assert REF_METADATA_KEY in bucket.objects[moved][1]


@pytest.mark.asyncio
async def test_only_the_credentialed_reader_is_authorized() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = _store(bucket)
    ref = await store.put(
        artifact_id="cases", version="v1", content=b"abc", security_level=SecurityLevel.CONFIDENTIAL
    )

    with pytest.raises(ArtifactAccessDeniedError):
        await store.resolve(ref=ref, principal_id="someone-else", clearance=SecurityLevel.CONFIDENTIAL)
    with pytest.raises(ArtifactAccessDeniedError):
        await store.resolve(ref=ref, principal_id=READER, clearance=SecurityLevel.INTERNAL)
    assert not await store.authorize(
        ref=ref, tenant_id="tenant-b", principal_id=READER, clearance=SecurityLevel.CONFIDENTIAL
    )
    assert store.authorization_version == f"gcs-iam:{READER}"


@pytest.mark.asyncio
async def test_other_tenants_refs_are_refused() -> None:
    bucket = MemoryBucket(name=BUCKET)
    ref = await _store(bucket).put(artifact_id="cases", version="v1", content=b"abc")
    other_tenant = GCSArtifactRegistry(bucket=bucket, tenant_id="tenant-b", reader_id=READER)

    with pytest.raises(ArtifactAccessDeniedError):
        await other_tenant.resolve(ref=ref, principal_id=READER, clearance=SecurityLevel.INTERNAL)


@pytest.mark.asyncio
async def test_oversized_content_is_refused_before_upload() -> None:
    bucket = MemoryBucket(name=BUCKET)
    store = GCSArtifactRegistry(bucket=bucket, tenant_id=TENANT, reader_id=READER, max_artifact_bytes=2)

    with pytest.raises(ValueError, match="byte limit"):
        await store.put(artifact_id="cases", version="v1", content=b"abc")
    assert bucket.uploads == 0


@pytest.mark.asyncio
async def test_sqlite_and_gcs_stores_take_the_same_put_arguments(tmp_path) -> None:
    local = SQLiteArtifactRegistry(path=tmp_path / "artifacts.sqlite", tenant_id=TENANT)
    remote = _store(MemoryBucket(name=BUCKET))
    arguments = {
        "artifact_id": "cases",
        "version": "v1",
        "content": b"abc",
        "media_type": "application/x-ndjson",
    }

    local_ref = await local.put(**arguments)
    remote_ref = await remote.put(**arguments)

    assert local_ref.media_type == remote_ref.media_type == "application/x-ndjson"
    assert local_ref.digest == remote_ref.digest
    with pytest.raises(ArtifactIntegrityError):
        await local.put(artifact_id="cases", version="v1", content=b"abc", media_type="text/plain")
