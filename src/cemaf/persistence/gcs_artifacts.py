"""Tenant-scoped immutable snapshots in a Google Cloud Storage bucket.

Each snapshot is one object at a content-addressed key,
``<prefix>/<tenant>/<artifact>/<version>/<sha256>``, carrying its ``ArtifactRef``
as object metadata. Resolution downloads the bytes and verifies the digest.

Authorization is honest about what GCS can vouch for. Object access is governed
by the bucket's IAM, i.e. by the credentials the injected client carries; GCS
has no per-artifact grant this store could read or write. So the store serves
exactly one principal, ``reader_id``, the identity behind those credentials,
and denies every other principal. It offers no ``set_access``: granting a
second principal means giving that principal its own credentials and its own
store, which is an IAM change, not an artifact-store write.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import Protocol
from urllib.parse import quote

from cemaf.context.manifest import ArtifactRef, ContentDigest
from cemaf.context.patch import SecurityLevel
from cemaf.persistence.artifacts import ArtifactAccessDeniedError, ArtifactIntegrityError

GCS_SCHEME = "gs://"
REF_METADATA_KEY = "cemaf-artifact-ref"
DEFAULT_KEY_PREFIX = "cemaf-artifacts"
DEFAULT_MAX_ARTIFACT_BYTES = 64 * 1024 * 1024
# A generation precondition of 0 means "only create; fail if any live object exists at the key".
CREATE_ONLY_GENERATION = 0


class StorageBlob(Protocol):
    """The part of ``google.cloud.storage.Blob`` this store uses."""

    name: str
    metadata: dict[str, str] | None

    def exists(self) -> bool: ...
    def upload_from_string(self, data: bytes, content_type: str, if_generation_match: int) -> None: ...
    def download_as_bytes(self) -> bytes: ...


class StorageBucket(Protocol):
    """The part of ``google.cloud.storage.Bucket`` this store uses."""

    name: str

    def blob(self, blob_name: str) -> StorageBlob: ...
    def list_blobs(self, prefix: str) -> Iterable[StorageBlob]: ...


def _segment(value: str) -> str:
    """Percent-encode one key segment so ids containing '/' cannot collide."""
    return quote(value, safe="")


class GCSArtifactRegistry:
    """Immutable, content-addressed snapshots in one GCS bucket for one tenant."""

    def __init__(
        self,
        *,
        bucket: StorageBucket,
        tenant_id: str,
        reader_id: str,
        key_prefix: str = DEFAULT_KEY_PREFIX,
        max_artifact_bytes: int = DEFAULT_MAX_ARTIFACT_BYTES,
    ) -> None:
        if not tenant_id or not reader_id or max_artifact_bytes < 1:
            raise ValueError("A tenant, a reader and a positive artifact byte limit are required")
        self.bucket = bucket
        self.tenant_id = tenant_id
        self.reader_id = reader_id
        self.key_prefix = key_prefix.strip("/")
        self.max_artifact_bytes = max_artifact_bytes

    @classmethod
    def connect(
        cls,
        *,
        bucket_name: str,
        tenant_id: str,
        reader_id: str,
        project: str | None = None,
        key_prefix: str = DEFAULT_KEY_PREFIX,
    ) -> GCSArtifactRegistry:
        """Open a bucket with application-default credentials; needs the ``gcs`` extra."""
        try:
            from google.cloud import storage  # noqa: PLC0415 (optional extra, imported on use)
        except ImportError as error:
            raise ImportError("GCSArtifactRegistry needs the 'gcs' extra: cemaf[gcs]") from error
        client = storage.Client(project=project)
        return cls(
            bucket=client.bucket(bucket_name),
            tenant_id=tenant_id,
            reader_id=reader_id,
            key_prefix=key_prefix,
        )

    @property
    def authorization_version(self) -> str:
        # Grants live in bucket IAM, outside this store; from here they never change.
        return f"gcs-iam:{self.reader_id}"

    def _version_prefix(self, artifact_id: str, version: str) -> str:
        parts = (self.key_prefix, _segment(self.tenant_id), _segment(artifact_id), _segment(version))
        return "/".join(part for part in parts if part) + "/"

    def _locator(self, key: str) -> str:
        return f"{GCS_SCHEME}{self.bucket.name}/{key}"

    def _key_of(self, ref: ArtifactRef) -> str:
        prefix = f"{GCS_SCHEME}{self.bucket.name}/"
        if not ref.locator.startswith(prefix):
            raise ArtifactIntegrityError("Reference does not point into this bucket")
        key = ref.locator.removeprefix(prefix)
        if key != self._version_prefix(ref.artifact_id, ref.version) + ref.digest.digest:
            raise ArtifactIntegrityError("Reference locator does not match its identity and digest")
        return key

    def _stored_refs(self, artifact_id: str, version: str) -> list[ArtifactRef]:
        refs = []
        for blob in self.bucket.list_blobs(prefix=self._version_prefix(artifact_id, version)):
            raw_ref = (blob.metadata or {}).get(REF_METADATA_KEY)
            if raw_ref is None:
                raise ArtifactIntegrityError("A stored snapshot has no reference metadata")
            ref = ArtifactRef.model_validate_json(raw_ref)
            if ref.locator != self._locator(blob.name):
                raise ArtifactIntegrityError("A stored snapshot's reference does not match its key")
            refs.append(ref)
        return refs

    def _put_sync(self, *, ref: ArtifactRef, content: bytes) -> ArtifactRef:
        existing = self._stored_refs(ref.artifact_id, ref.version)
        if existing:
            return self._same_or_refuse(existing=existing, ref=ref)
        blob = self.bucket.blob(self._key_of(ref))
        blob.metadata = {REF_METADATA_KEY: ref.model_dump_json()}
        try:
            blob.upload_from_string(
                content, content_type=ref.media_type, if_generation_match=CREATE_ONLY_GENERATION
            )
        except Exception:
            # A concurrent writer may have won the create-only race; accept only the same content.
            existing = self._stored_refs(ref.artifact_id, ref.version)
            if not existing:
                raise
            return self._same_or_refuse(existing=existing, ref=ref)
        return ref

    @staticmethod
    def _same_or_refuse(*, existing: list[ArtifactRef], ref: ArtifactRef) -> ArtifactRef:
        if len(existing) != 1:
            raise ArtifactIntegrityError("An immutable revision has more than one snapshot")
        stored = existing[0]
        if stored.digest != ref.digest or stored.security_level != ref.security_level:
            raise ArtifactIntegrityError("An immutable revision cannot be replaced")
        return stored

    async def put(
        self,
        *,
        artifact_id: str,
        version: str,
        content: bytes,
        security_level: SecurityLevel = SecurityLevel.INTERNAL,
        media_type: str = "application/octet-stream",
    ) -> ArtifactRef:
        """Store bytes once; the same content again returns the first reference."""
        if len(content) > self.max_artifact_bytes:
            raise ValueError("Artifact exceeds the configured byte limit")
        digest = ContentDigest.of(content)
        key = self._version_prefix(artifact_id, version) + digest.digest
        ref = ArtifactRef(
            tenant_id=self.tenant_id,
            artifact_id=artifact_id,
            version=version,
            locator=self._locator(key),
            digest=digest,
            logical_bytes=len(content),
            media_type=media_type,
            security_level=security_level,
        )
        return await asyncio.to_thread(self._put_sync, ref=ref, content=content)

    async def head(self, artifact_id: str, version: str) -> ArtifactRef:
        """Read a revision's reference from object metadata, without its bytes."""
        refs = await asyncio.to_thread(self._stored_refs, artifact_id, version)
        if not refs:
            raise ArtifactIntegrityError("Pinned evidence is missing")
        if len(refs) != 1:
            raise ArtifactIntegrityError("An immutable revision has more than one snapshot")
        return refs[0]

    async def register(self, ref: ArtifactRef) -> None:
        if ref.tenant_id != self.tenant_id or await self.head(ref.artifact_id, ref.version) != ref:
            raise ArtifactIntegrityError("Reference does not match an existing immutable snapshot")

    async def authorize(
        self,
        *,
        ref: ArtifactRef,
        tenant_id: str,
        principal_id: str,
        clearance: SecurityLevel,
    ) -> bool:
        return (
            tenant_id == self.tenant_id
            and ref.tenant_id == tenant_id
            and principal_id == self.reader_id
            and clearance.rank >= ref.security_level.rank
        )

    def _download_sync(self, key: str) -> bytes:
        blob = self.bucket.blob(key)
        if not blob.exists():
            raise ArtifactIntegrityError("Pinned evidence is missing")
        return blob.download_as_bytes()

    async def resolve(self, *, ref: ArtifactRef, principal_id: str, clearance: SecurityLevel) -> bytes:
        """Download a pinned snapshot and verify its size and digest."""
        if not await self.authorize(
            ref=ref, tenant_id=self.tenant_id, principal_id=principal_id, clearance=clearance
        ):
            raise ArtifactAccessDeniedError("Evidence access denied by current policy")
        key = self._key_of(ref)
        await self.register(ref)
        content = await asyncio.to_thread(self._download_sync, key)
        if len(content) != ref.logical_bytes or ContentDigest.of(content) != ref.digest:
            raise ArtifactIntegrityError("Pinned evidence failed integrity verification")
        return content
