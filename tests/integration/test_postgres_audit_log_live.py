"""PostgresAuditLog against a real Postgres.

Run with a Postgres reachable at CEMAF_TEST_POSTGRES_DSN (CI provides one):
    CEMAF_TEST_POSTGRES_DSN=postgresql://cemaf@localhost:5432/cemaf \
        uv run pytest -q tests/integration/test_postgres_audit_log_live.py

Before this file the Postgres audit backend had no test of any kind.
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cemaf.audit.exceptions import AuditEntryConflict
from cemaf.audit.models import Actor, ActorKind, AuditEntry, AuditEntryType
from cemaf.audit.postgres_audit_log import PostgresAuditLog
from cemaf.audit.protocols import AuditLog
from cemaf.audit.signing import SigningKeyRegistry
from cemaf.audit.trail import InMemoryAuditTrail

_DSN = os.getenv("CEMAF_TEST_POSTGRES_DSN")

pytestmark = pytest.mark.skipif(_DSN is None, reason="set CEMAF_TEST_POSTGRES_DSN to run against Postgres")


class InMemoryEd25519Key:
    """KeyProvider holding a freshly generated Ed25519 key (real crypto, no env var)."""

    def __init__(self, *, key_id: str) -> None:
        self._key_id = key_id
        self._private_key = Ed25519PrivateKey.generate()

    @property
    def key_id(self) -> str:
        return self._key_id

    def sign(self, payload: bytes) -> bytes:
        return self._private_key.sign(payload)

    def verify(self, payload: bytes, signature: bytes) -> bool:
        try:
            self._private_key.public_key().verify(signature, payload)
        except Exception:
            return False
        return True


@pytest.fixture
async def schema() -> AsyncIterator[str]:
    """A fresh schema per test, dropped afterwards."""
    import asyncpg

    name = f"cemaf_audit_{uuid.uuid4().hex[:8]}"
    yield name
    conn = await asyncpg.connect(_DSN)
    try:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
    finally:
        await conn.close()


def _entry(*, run_id: str, node_id: str) -> AuditEntry:
    return AuditEntry.create(
        type=AuditEntryType.NODE_EXECUTED,
        run_id=run_id,
        source="dag_executor",
        payload={"node_id": node_id, "output": {"rows": 3}},
        correlation_id=run_id,
    )


@pytest.mark.asyncio
async def test_entries_round_trip_through_real_postgres(schema: str) -> None:
    """Appended entries come back with their payload, type and order intact."""
    assert _DSN is not None
    log = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    try:
        first = _entry(run_id="run-a", node_id="extract")
        second = _entry(run_id="run-a", node_id="load")
        await log.append(first)
        await log.append(second)
        await log.append(_entry(run_id="run-b", node_id="other"))

        run_a = await log.query(run_id="run-a")

        assert [e.payload["node_id"] for e in run_a] == ["extract", "load"]
        assert run_a[0].type is AuditEntryType.NODE_EXECUTED
        assert run_a[0].payload["output"] == {"rows": 3}
        assert await log.count(run_id="run-a") == 2
        assert await log.count() == 3
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_signed_chain_verifies_and_a_tampered_row_is_caught(schema: str) -> None:
    """Signatures stored in Postgres verify, and editing a row in SQL breaks verification for that row."""
    import asyncpg

    assert _DSN is not None
    registry = SigningKeyRegistry(
        providers={"test": InMemoryEd25519Key(key_id="test")}, current_key_id="test"
    )
    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=registry, pool_min=1)
    try:
        await log.append(_entry(run_id="run-signed", node_id="extract"))
        tampered = _entry(run_id="run-signed", node_id="load")
        await log.append(tampered)

        assert await log.verify_chain("run-signed") == (True, None)

        conn = await asyncpg.connect(_DSN)
        try:
            await conn.execute(
                f'UPDATE "{schema}".audit_log SET payload = $1 WHERE id = $2',
                '{"node_id": "load", "output": {"rows": 999}}',
                tampered.id,
            )
        finally:
            await conn.close()

        assert await log.verify_chain("run-signed") == (False, tampered.id)
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_audit_trail_reads_a_run_timeline_from_postgres(schema: str) -> None:
    """The factory hands this class out as an AuditLog; the audit trail must work on top of it."""
    assert _DSN is not None
    log = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    try:
        await log.append(_entry(run_id="run-t", node_id="extract"))
        await log.append(_entry(run_id="run-t", node_id="load"))
        await log.append(_entry(run_id="run-other", node_id="unrelated"))

        assert isinstance(log, AuditLog)
        timeline = await InMemoryAuditTrail(audit_log=log).get_run_timeline("run-t")

        assert [e.payload["node_id"] for e in timeline] == ["extract", "load"]
    finally:
        await log.close()


def _signing_registry() -> SigningKeyRegistry:
    return SigningKeyRegistry(
        providers={
            "test": InMemoryEd25519Key(key_id="test"),
            "retired": InMemoryEd25519Key(key_id="retired"),
        },
        current_key_id="test",
    )


@pytest.mark.asyncio
async def test_the_actor_is_stored_read_back_and_covered_by_the_signature(schema: str) -> None:
    import asyncpg

    assert _DSN is not None
    drafter = Actor(kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id")
    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=_signing_registry(), pool_min=1)
    try:
        attributed = replace(_entry(run_id="run-actor", node_id="draft"), actor=drafter)
        await log.append(attributed)
        await log.append(_entry(run_id="run-actor", node_id="system-step"))

        stored = await log.query(run_id="run-actor")
        assert [entry.actor for entry in stored] == [drafter, None]
        assert await log.verify_chain("run-actor") == (True, None)

        conn = await asyncpg.connect(_DSN)
        try:
            await conn.execute(
                f'UPDATE "{schema}".audit_log SET actor = $1 WHERE id = $2',
                '{"kind": "agent", "id": "someone-else", "resolved_from": "payload.agent_id"}',
                attributed.id,
            )
        finally:
            await conn.close()

        assert await log.verify_chain("run-actor") == (False, attributed.id)
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_a_row_relabelled_with_another_registered_key_fails_verification(schema: str) -> None:
    import asyncpg

    assert _DSN is not None
    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=_signing_registry(), pool_min=1)
    try:
        entry = _entry(run_id="run-key", node_id="extract")
        await log.append(entry)
        assert await log.verify_chain("run-key") == (True, None)

        conn = await asyncpg.connect(_DSN)
        try:
            await conn.execute(
                f'UPDATE "{schema}".audit_log SET signer_key_id = $1 WHERE id = $2', "retired", entry.id
            )
        finally:
            await conn.close()

        assert await log.verify_chain("run-key") == (False, entry.id)
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_the_same_entry_twice_is_a_no_op_but_a_different_one_under_its_id_is_refused(
    schema: str,
) -> None:
    assert _DSN is not None
    log = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    try:
        entry = _entry(run_id="run-dup", node_id="extract")
        await log.append(entry)
        await log.append(entry)
        assert await log.count(run_id="run-dup") == 1

        with pytest.raises(AuditEntryConflict, match=entry.id):
            await log.append(replace(entry, payload={"node_id": "extract", "output": {"rows": 999}}))

        (kept,) = await log.query(run_id="run-dup")
        assert kept.payload == {"node_id": "extract", "output": {"rows": 3}}
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_a_table_created_before_the_actor_column_gains_it_and_old_rows_still_verify(
    schema: str,
) -> None:
    import asyncpg

    assert _DSN is not None
    registry = _signing_registry()
    old = _entry(run_id="run-old", node_id="extract")
    signed = registry.sign(old)
    conn = await asyncpg.connect(_DSN)
    try:
        await conn.execute(f'CREATE SCHEMA "{schema}"')
        await conn.execute(
            f"""
            CREATE TABLE "{schema}".audit_log (
                id TEXT NOT NULL, type TEXT NOT NULL, timestamp TIMESTAMPTZ NOT NULL, run_id TEXT NOT NULL,
                source TEXT NOT NULL, correlation_id TEXT, payload JSONB NOT NULL DEFAULT '{{}}',
                metadata JSONB NOT NULL DEFAULT '{{}}', signature BYTEA, signer_key_id TEXT,
                signature_algorithm TEXT DEFAULT 'ed25519', PRIMARY KEY (id)
            )
            """
        )
        await conn.execute(
            f'INSERT INTO "{schema}".audit_log (id, type, timestamp, run_id, source, correlation_id, payload,'
            " metadata, signature, signer_key_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
            old.id,
            old.type.value,
            old.timestamp,
            old.run_id,
            old.source,
            old.correlation_id,
            json.dumps(old.payload),
            json.dumps(old.metadata),
            signed.signature,
            signed.signer_key_id,
        )
    finally:
        await conn.close()

    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=registry, pool_min=1)
    try:
        drafter = Actor(kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id")
        await log.append(replace(_entry(run_id="run-old", node_id="draft"), actor=drafter))

        stored = await log.query(run_id="run-old")
        assert [entry.actor for entry in stored] == [None, drafter]
        assert await log.verify_chain("run-old") == (True, None)
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_values_postgres_rewrites_still_verify_after_a_clean_round_trip(schema: str) -> None:
    assert _DSN is not None
    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=_signing_registry(), pool_min=1)
    numbers = {
        "big": 1e20,
        "edge": 1e16,
        "max": 1.7976931348623157e308,
        "zero": -0.0,
        "small": 1e-7,
        "int": 2**60,
        "inexact": 1e23,
        "tiny": 5e-324,
        "third": 1 / 3,
        "negative": -2.5e18,
    }
    try:
        entry = replace(
            _entry(run_id="run-numbers", node_id="extract"),
            payload={"node_id": "extract", "numbers": numbers, "text": "límite ✓"},
            metadata={"ratio": 1e22},
            timestamp=datetime(2026, 12, 1, 12, 0, 0, 123456, tzinfo=timezone(timedelta(hours=2))),
        )
        await log.append(entry)

        assert await log.verify_chain("run-numbers") == (True, None)
        await log.append(entry)  # the same entry again is still a no-op
        assert await log.count(run_id="run-numbers") == 1
    finally:
        await log.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tamper",
    [
        "payload = 'false'",
        "metadata = '0'",
        "signature_algorithm = 'none'",
        "signature_algorithm = NULL",
        'actor = \'{"kind": "root", "id": "x", "resolved_from": "y"}\'',
        "actor = '[1]'",
        'actor = actor || \'{"display": "someone-else"}\'::jsonb',
    ],
    ids=[
        "payload-false",
        "metadata-zero",
        "algorithm-none",
        "algorithm-null",
        "actor-kind",
        "actor-list",
        "actor-extra",
    ],
)
async def test_an_edited_row_fails_verification_without_raising(schema: str, tamper: str) -> None:
    import asyncpg

    assert _DSN is not None
    drafter = Actor(kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id")
    log = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=_signing_registry(), pool_min=1)
    try:
        entry = replace(_entry(run_id="run-edit", node_id="draft"), payload={}, actor=drafter)
        await log.append(entry)
        assert await log.verify_chain("run-edit") == (True, None)

        conn = await asyncpg.connect(_DSN)
        try:
            await conn.execute(f'UPDATE "{schema}".audit_log SET {tamper} WHERE id = $1', entry.id)
        finally:
            await conn.close()

        assert await log.verify_chain("run-edit") == (False, entry.id)
    finally:
        await log.close()


@pytest.mark.asyncio
async def test_signing_an_entry_that_was_stored_unsigned_is_refused_not_ignored(schema: str) -> None:
    assert _DSN is not None
    entry = _entry(run_id="run-unsigned", node_id="extract")
    unsigned = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    signed = PostgresAuditLog(dsn=_DSN, schema=schema, signing_registry=_signing_registry(), pool_min=1)
    try:
        await unsigned.append(entry)

        with pytest.raises(AuditEntryConflict, match=entry.id):
            await signed.append(entry)
    finally:
        await unsigned.close()
        await signed.close()


@pytest.mark.asyncio
async def test_eight_instances_starting_at_once_on_a_new_schema_all_succeed(schema: str) -> None:
    assert _DSN is not None
    logs = [PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1) for _ in range(8)]
    try:
        counts = await asyncio.gather(*(log.count() for log in logs))

        assert counts == [0] * 8
    finally:
        await asyncio.gather(*(log.close() for log in logs))


@pytest.mark.asyncio
async def test_a_role_with_only_insert_and_select_can_use_a_complete_table(schema: str) -> None:
    import asyncpg

    assert _DSN is not None
    role = f"audit_writer_{uuid.uuid4().hex[:8]}"
    owner = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    await owner.count()
    await owner.close()
    admin = await asyncpg.connect(_DSN)
    try:
        await admin.execute(f'CREATE ROLE "{role}" LOGIN')
        await admin.execute(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"')
        await admin.execute(f'GRANT INSERT, SELECT ON "{schema}".audit_log TO "{role}"')
        parts = urlsplit(_DSN)
        writer_dsn = urlunsplit(parts._replace(netloc=f"{role}@{parts.hostname}:{parts.port or 5432}"))
        writer = PostgresAuditLog(dsn=writer_dsn, schema=schema, pool_min=1)
        try:
            await writer.append(_entry(run_id="run-writer", node_id="extract"))
            assert await writer.count(run_id="run-writer") == 1
        finally:
            await writer.close()
    finally:
        await admin.execute(f'DROP OWNED BY "{role}"')
        await admin.execute(f'DROP ROLE "{role}"')
        await admin.close()


@pytest.mark.asyncio
async def test_starting_up_on_a_complete_table_does_not_wait_for_an_open_reader(schema: str) -> None:
    import asyncpg

    assert _DSN is not None
    first = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    await first.count()
    reader = await asyncpg.connect(_DSN)
    transaction = reader.transaction()
    await transaction.start()
    await reader.fetch(f'SELECT 1 FROM "{schema}".audit_log')
    second = PostgresAuditLog(dsn=_DSN, schema=schema, pool_min=1)
    try:
        assert await asyncio.wait_for(second.count(), timeout=5) == 0
    finally:
        await transaction.rollback()
        await reader.close()
        await first.close()
        await second.close()
