"""
PostgreSQL-backed AuditLog with Ed25519 signature storage.

The log only ever INSERTs and SELECTs, but this module does not revoke UPDATE or
DELETE — grant the application role INSERT + SELECT only to make the table
append-only at the database level. With a signing registry, ``verify_chain``
detects any row edited after it was written, including a row whose signer key id
or actor was changed. Entries are signed one by one and
do not reference each other, so a deleted, reordered or missing row is not
detected. The table is not partitioned.

Requires ``asyncpg`` (``pip install 'cemaf[postgres]'``).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import TYPE_CHECKING, Any

from cemaf.audit.exceptions import AuditEntryConflict, MalformedAuditRow, UnsignablePayload
from cemaf.audit.models import Actor, AuditEntry, AuditEntryType

if TYPE_CHECKING:
    from cemaf.audit.signing import SigningKeyRegistry


SIGNATURE_ALGORITHM = "ed25519"
_ACTOR_COLUMN = "actor"
_SCHEMA_LOCK_ID = 7_236_045  # arbitrary; shared by every instance that creates or upgrades the table


class PostgresAuditLog:
    """
    Append-only AuditLog backed by PostgreSQL.

    Table layout uses a simple primary key (``id TEXT``) with two composite
    indexes for the most common query patterns (by run_id+timestamp and by
    type+timestamp).

    If *signing_registry* is provided every appended entry is signed before
    insertion, and the signature columns are populated.  The ``verify_chain``
    method checks the signature of every stored entry of a run; it needs the
    database and the signing registry.

    Args:
        dsn:              asyncpg-compatible DSN, e.g.
                          ``"postgresql://user:pass@host/db"``.
        signing_registry: Optional registry; when set entries are signed.
        schema:           Postgres schema name (default ``"cemaf"``).
        pool_min:         Minimum pool connections (default 2).
        pool_max:         Maximum pool connections (default 5).
    """

    def __init__(
        self,
        dsn: str,
        signing_registry: SigningKeyRegistry | None = None,
        schema: str = "cemaf",
        pool_min: int = 2,
        pool_max: int = 5,
    ) -> None:
        try:
            import asyncpg  # noqa: PLC0415, F401
        except ImportError as exc:
            raise ImportError(
                "asyncpg is required for PostgresAuditLog. Install it with: pip install 'cemaf[postgres]'"
            ) from exc

        self._dsn = dsn
        self._signing_registry = signing_registry
        self._schema = schema
        self._pool_min = pool_min
        self._pool_max = pool_max
        self._pool: Any = None  # asyncpg.Pool, typed as Any to avoid hard dep

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _get_pool(self) -> Any:
        """Return the connection pool, creating it on first call."""
        if self._pool is None:
            import asyncpg  # noqa: PLC0415

            pool = await asyncpg.create_pool(
                self._dsn,
                min_size=self._pool_min,
                max_size=self._pool_max,
            )
            try:
                await self._ensure_schema(pool=pool)
            except BaseException:
                await pool.close()
                raise
            self._pool = pool
        return self._pool

    async def close(self) -> None:
        """Gracefully close the connection pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def _ensure_schema(self, *, pool: Any) -> None:
        """Make sure the audit_log table exists with every column, touching the schema only when needed.

        A table that is already complete needs no DDL, so a role with only INSERT and SELECT
        can run this, and starting up never takes a lock that blocks readers.
        """
        schema = self._schema
        columns_sql = """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = $1 AND table_name = 'audit_log'
        """
        create_ddl = f"""
        CREATE SCHEMA IF NOT EXISTS {schema};

        CREATE TABLE IF NOT EXISTS {schema}.audit_log (
            id                  TEXT        NOT NULL,
            type                TEXT        NOT NULL,
            timestamp           TIMESTAMPTZ NOT NULL,
            run_id              TEXT        NOT NULL,
            source              TEXT        NOT NULL,
            correlation_id      TEXT,
            payload             JSONB       NOT NULL DEFAULT '{{}}',
            metadata            JSONB       NOT NULL DEFAULT '{{}}',
            signature           BYTEA,
            signer_key_id       TEXT,
            signature_algorithm TEXT        DEFAULT 'ed25519',
            actor               JSONB,
            PRIMARY KEY (id)
        );

        CREATE INDEX IF NOT EXISTS idx_al_run_ts
            ON {schema}.audit_log (run_id, timestamp);

        CREATE INDEX IF NOT EXISTS idx_al_type_ts
            ON {schema}.audit_log (type, timestamp);
        """
        async with pool.acquire() as conn:
            columns = {row["column_name"] for row in await conn.fetch(columns_sql, schema.lower())}
            if _ACTOR_COLUMN in columns:
                return
            # One instance at a time creates or upgrades the table.
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock($1)", _SCHEMA_LOCK_ID)
                if columns:
                    await conn.execute(
                        f"ALTER TABLE {schema}.audit_log ADD COLUMN IF NOT EXISTS {_ACTOR_COLUMN} JSONB"
                    )
                else:
                    await conn.execute(create_ddl)

    # ------------------------------------------------------------------
    # AuditLog protocol
    # ------------------------------------------------------------------

    async def append(self, entry: AuditEntry) -> None:
        """
        Insert *entry* into the audit_log table.

        If a signing registry is configured, the entry is signed first and
        the signature columns are populated.
        """
        pool = await self._get_pool()

        signature: bytes | None = None
        signer_key_id: str | None = None
        sig_alg: str | None = None

        if self._signing_registry is not None:
            from cemaf.audit.models_v2 import SignedAuditEntry  # noqa: PLC0415

            signed: SignedAuditEntry = self._signing_registry.sign(entry)
            signature = signed.signature
            signer_key_id = signed.signer_key_id
            sig_alg = signed.signature_algorithm

        sql = f"""
        INSERT INTO {self._schema}.audit_log
            (id, type, timestamp, run_id, source, correlation_id,
             payload, metadata, signature, signer_key_id, signature_algorithm, actor)
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12)
        ON CONFLICT (id) DO NOTHING
        RETURNING id
        """
        same_content_sql = f"""
        SELECT type = $2 AND timestamp = $3 AND run_id = $4 AND source = $5
               AND correlation_id IS NOT DISTINCT FROM $6
               AND payload = $7::jsonb AND metadata = $8::jsonb
               AND actor IS NOT DISTINCT FROM $9::jsonb
               AND signature IS NOT DISTINCT FROM $10
               AND signer_key_id IS NOT DISTINCT FROM $11
        FROM {self._schema}.audit_log WHERE id = $1
        """  # nosec B608
        content = (
            entry.id,
            entry.type.value,
            entry.timestamp,
            entry.run_id,
            entry.source,
            entry.correlation_id,
            json.dumps(entry.payload),
            json.dumps(entry.metadata),
        )
        actor = None if entry.actor is None else json.dumps(entry.actor.to_dict())
        async with pool.acquire() as conn:
            inserted = await conn.fetchval(
                sql, *content, signature, signer_key_id, sig_alg or SIGNATURE_ALGORITHM, actor
            )
            if inserted is not None:
                return
            # The id is already stored. The same entry again is a no-op; different content is an error.
            if not await conn.fetchval(same_content_sql, *content, actor, signature, signer_key_id):
                message = f"audit entry {entry.id!r} is already stored with different content"
                raise AuditEntryConflict(f"{message}; nothing was overwritten")

    async def query(
        self,
        *,
        run_id: str | None = None,
        entry_type: AuditEntryType | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> tuple[AuditEntry, ...]:
        """Return entries matching the given filters, ordered by timestamp ascending."""
        pool = await self._get_pool()

        conditions: list[str] = []
        params: list[Any] = []
        idx = 1

        if run_id is not None:
            conditions.append(f"run_id = ${idx}")
            params.append(run_id)
            idx += 1

        if entry_type is not None:
            conditions.append(f"type = ${idx}")
            params.append(entry_type.value)
            idx += 1

        if since is not None:
            conditions.append(f"timestamp >= ${idx}")
            params.append(since)
            idx += 1

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)

        sql = f"""
        SELECT id, type, timestamp, run_id, source,
               correlation_id, payload, metadata, actor
        FROM {self._schema}.audit_log
        {where}
        ORDER BY timestamp ASC
        LIMIT ${idx}
        """

        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        return tuple(self._row_to_entry(r) for r in rows)

    async def count(self, *, run_id: str | None = None) -> int:
        """Return total number of entries, optionally filtered by *run_id*."""
        pool = await self._get_pool()

        if run_id is not None:
            sql = f"SELECT COUNT(*) FROM {self._schema}.audit_log WHERE run_id = $1"  # nosec B608
            async with pool.acquire() as conn:
                return int(await conn.fetchval(sql, run_id))
        else:
            sql = f"SELECT COUNT(*) FROM {self._schema}.audit_log"  # nosec B608
            async with pool.acquire() as conn:
                return int(await conn.fetchval(sql))

    # ------------------------------------------------------------------
    # Extra: verify_chain (not in AuditLog protocol)
    # ------------------------------------------------------------------

    async def verify_chain(self, run_id: str) -> tuple[bool, str | None]:
        """
        Verify the Ed25519 signature on every entry for *run_id*.

        Entries are fetched in ascending timestamp order.

        Returns:
            ``(True, None)`` — all signatures are valid.
            ``(False, entry_id)`` — the first entry whose signature fails.

        Raises:
            RuntimeError: If no signing_registry was configured.
        """
        if self._signing_registry is None:
            raise RuntimeError(
                "verify_chain requires a signing_registry; "
                "pass signing_registry= to PostgresAuditLog.__init__"
            )

        pool = await self._get_pool()

        sql = f"""
        SELECT id, type, timestamp, run_id, source,
               correlation_id, payload, metadata, actor,
               signature, signer_key_id, signature_algorithm
        FROM {self._schema}.audit_log
        WHERE run_id = $1
        ORDER BY timestamp ASC
        """
        async with pool.acquire() as conn:
            rows = await conn.fetch(sql, run_id)

        from cemaf.audit.models_v2 import SignedAuditEntry  # noqa: PLC0415

        for row in rows:
            sig = row["signature"]
            if not sig or row["signature_algorithm"] != SIGNATURE_ALGORITHM:
                # Unsigned, or relabelled with an algorithm this log never uses.
                return False, row["id"]
            try:
                base = self._row_to_entry(row)
            except MalformedAuditRow:
                return False, row["id"]

            signed = SignedAuditEntry.from_audit_entry(
                entry=base,
                signature=bytes(sig),
                signer_key_id=row["signer_key_id"] or "",
            )
            # Verify under the key the row names; a rewritten key id must not pass.
            try:
                verified = self._signing_registry.verify(signed)
            except UnsignablePayload:
                verified = False
            if not verified:
                return False, row["id"]

        return True, None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_entry(row: Any) -> AuditEntry:
        """Convert an asyncpg Record to an AuditEntry."""
        payload = row["payload"]
        metadata = row["metadata"]

        # asyncpg may return JSONB as a string or already parsed
        if isinstance(payload, str):
            payload = json.loads(payload)
        if isinstance(metadata, str):
            metadata = json.loads(metadata)
        actor = row["actor"]
        if isinstance(actor, str):
            actor = json.loads(actor)
        try:
            read_actor = None if actor is None else Actor.from_dict(actor)
        except ValueError as error:
            raise MalformedAuditRow(f"audit row {row['id']!r} holds a damaged actor: {error}") from error

        return AuditEntry(
            id=row["id"],
            type=AuditEntryType(row["type"]),
            timestamp=row["timestamp"],
            run_id=row["run_id"],
            source=row["source"],
            correlation_id=row["correlation_id"],
            # Stored values are returned as they are; a row edited to a non-object fails verification.
            payload=payload,
            metadata=metadata,
            actor=read_actor,
        )
