"""Audit data models — entry types, entries, and reports."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from cemaf.core.types import JSON
from cemaf.core.utils import generate_id, utc_now


class AuditEntryType(StrEnum):
    """Categories of auditable events in the framework."""

    NODE_EXECUTED = "node.executed"
    AGENT_COMPLETED = "agent.completed"
    CONTEXT_PATCHED = "context.patched"
    EVAL_RESULT = "eval.result"
    QUALITY_ALERT = "quality.alert"
    DAG_COMPLETED = "dag.completed"
    MEMORY_EXTRACTED = "memory.extracted"
    ACCESS_DENIED = "access.denied"
    KEY_ROTATION = "security.key_rotation"


_ACTOR_FIELDS = frozenset({"kind", "id", "resolved_from"})


class ActorKind(StrEnum):
    """Kind of principal an audit entry is attributed to."""

    AGENT = "agent"
    TOOL = "tool"
    SYSTEM = "system"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class Actor:
    """Identity attributed to an audit entry, resolved server-side.

    ``resolved_from`` records which framework-controlled field yielded the
    identity (``"payload.agent_id"``, ``"payload.tool_id"``, ``"system"``). It
    is diagnostic only — a caller-supplied ``Event.source`` is never trusted
    as identity and never referenced here.
    """

    kind: ActorKind
    id: str
    resolved_from: str

    @classmethod
    def system(cls) -> Actor:
        """The framework itself is the actor (no agent/tool attribution)."""
        return cls(kind=ActorKind.SYSTEM, id="system", resolved_from="system")

    def to_dict(self) -> dict[str, str]:
        """The form an actor is signed and stored in."""
        return {"kind": ActorKind(self.kind).value, "id": self.id, "resolved_from": self.resolved_from}

    @classmethod
    def from_dict(cls, data: object) -> Actor:
        """Read an actor back from its stored form; exactly these three text fields, nothing else."""
        if not isinstance(data, dict) or data.keys() != _ACTOR_FIELDS:
            raise ValueError("an actor has exactly the fields kind, id and resolved_from")
        if not all(isinstance(data[name], str) for name in _ACTOR_FIELDS):
            raise ValueError("every actor field is text")
        return cls(kind=ActorKind(data["kind"]), id=data["id"], resolved_from=data["resolved_from"])


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """Immutable record of a single auditable event."""

    id: str
    type: AuditEntryType
    timestamp: datetime
    run_id: str
    source: str  # Diagnostic hint (emitter self-report). Do not use for identity — see `actor`.
    correlation_id: str | None = None
    payload: JSON = field(default_factory=dict)
    metadata: JSON = field(default_factory=dict)
    actor: Actor | None = None

    @classmethod
    def create(
        cls,
        *,
        type: AuditEntryType,
        run_id: str,
        source: str,
        payload: JSON | None = None,
        correlation_id: str | None = None,
        metadata: JSON | None = None,
        actor: Actor | None = None,
    ) -> AuditEntry:
        """Factory that auto-generates id and timestamp."""
        return cls(
            id=generate_id(prefix="audit"),
            type=type,
            timestamp=utc_now(),
            run_id=run_id,
            source=source,
            correlation_id=correlation_id,
            payload=copy.deepcopy(payload) if payload else {},
            metadata=copy.deepcopy(metadata) if metadata else {},
            actor=actor,
        )


@dataclass(frozen=True, slots=True)
class AuditReport:
    """Summary report generated from audit entries."""

    run_id: str | None
    generated_at: datetime
    total_entries: int
    quality_scores: tuple[float, ...]
    quality_mean: float
    anomalies: tuple[AuditEntry, ...]
    coverage_gaps: tuple[str, ...]  # node_ids without eval
    metadata: JSON = field(default_factory=dict)
