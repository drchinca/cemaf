"""Integration: audit entries for a node name the agent that ran it, not the framework.

Real executor, real agent registry, real InMemoryEventBus and EventBusAuditLog. No mocks.
"""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from cemaf.agents.base import AgentContext, AgentResult, AgentState
from cemaf.agents.registry import AgentRegistry
from cemaf.audit.models import Actor, ActorKind, AuditEntryType
from cemaf.audit.subscriber import EventBusAuditLog
from cemaf.bootstrap import create_executor
from cemaf.context.patch import SecurityLevel
from cemaf.core.types import AgentID, NodeID
from cemaf.events.bus import InMemoryEventBus
from cemaf.orchestration.dag import DAG, Edge, EdgeCondition, Node
from cemaf.orchestration.services import RuntimeServices


class _Goal(BaseModel):
    pass


class _Worker:
    """An agent that succeeds or fails on demand."""

    def __init__(self, *, name: str, fails: bool = False) -> None:
        self._name = name
        self._fails = fails

    @property
    def id(self) -> AgentID:
        return AgentID(self._name)

    @property
    def description(self) -> str:
        return self._name

    @property
    def skills(self) -> tuple[()]:
        return ()

    async def run(self, goal: _Goal, context: AgentContext) -> AgentResult[str]:
        if self._fails:
            return AgentResult.fail(error="reviewer could not finish", state=AgentState())
        return AgentResult.ok(output=f"{self._name} done", state=AgentState())


async def _audited_run(*, reviewer_fails: bool) -> tuple[EventBusAuditLog, str]:
    registry = AgentRegistry()
    registry.register_agent(agent_instance=_Worker(name="drafter"), goal_type=_Goal)
    registry.register_agent(agent_instance=_Worker(name="reviewer", fails=reviewer_fails), goal_type=_Goal)
    bus = InMemoryEventBus()
    audit_log = EventBusAuditLog()
    audit_log.subscribe(event_bus=bus)
    executor = create_executor(
        clearance=SecurityLevel.INTERNAL,
        agent_registry=registry,
        services=RuntimeServices(event_bus=bus),
    )
    dag = DAG(
        name="draft_then_review",
        nodes=(
            Node.agent(id="draft", name="draft", agent_id="drafter", output_key="draft"),
            Node.agent(id="review", name="review", agent_id="reviewer", output_key="review"),
        ),
        edges=(Edge(source=NodeID("draft"), target=NodeID("review"), condition=EdgeCondition.ON_SUCCESS),),
        entry_node=NodeID("draft"),
    )
    result = await executor.run(dag=dag)
    return audit_log, str(result.run_id)


@pytest.mark.asyncio
async def test_each_node_entry_is_attributed_to_the_agent_that_ran_it() -> None:
    audit_log, run_id = await _audited_run(reviewer_fails=False)

    entries = await audit_log.query(run_id=run_id, entry_type=AuditEntryType.NODE_EXECUTED)

    actors = {entry.payload["node_id"]: entry.actor for entry in entries}
    assert actors == {
        "draft": Actor(kind=ActorKind.AGENT, id="drafter", resolved_from="payload.agent_id"),
        "review": Actor(kind=ActorKind.AGENT, id="reviewer", resolved_from="payload.agent_id"),
    }


@pytest.mark.asyncio
async def test_a_failed_node_is_still_attributed_to_its_agent() -> None:
    audit_log, run_id = await _audited_run(reviewer_fails=True)

    entries = await audit_log.query(run_id=run_id, entry_type=AuditEntryType.NODE_EXECUTED)

    failed = next(entry for entry in entries if entry.payload["node_id"] == "review")
    assert failed.payload["success"] is False
    assert failed.actor == Actor(kind=ActorKind.AGENT, id="reviewer", resolved_from="payload.agent_id")


@pytest.mark.asyncio
async def test_the_run_level_entry_stays_attributed_to_the_framework() -> None:
    audit_log, run_id = await _audited_run(reviewer_fails=False)

    (completed,) = await audit_log.query(run_id=run_id, entry_type=AuditEntryType.DAG_COMPLETED)

    assert completed.actor == Actor.system()
