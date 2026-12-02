"""
DAG Executor - Runs DAGs with parallel execution support.

The executor:
- Resolves dependencies via topological sort
- Executes nodes in correct order
- Handles PARALLEL nodes with concurrent execution
- Handles ROUTER nodes with conditional branching
- Manages context propagation
- Provides checkpointing for resume
- Emits context patches for provenance tracking
- Integrates with RunLogger for recording

Note: Uses PEP 563 () to defer annotation evaluation
and avoid circular imports with cemaf.events, cemaf.moderation, and cemaf.observability.
Type imports happen at runtime within methods that need them.
"""

import asyncio
import dataclasses
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel, Field

from cemaf.context.context import Context
from cemaf.context.merge import (
    DEFAULT_MERGE_STRATEGY,
    MergeStrategy,
)
from cemaf.context.patch import ContextPatch, PatchOperation, PatchSource
from cemaf.core.constants import MAX_PARALLEL_NODES
from cemaf.core.enums import NodeType, RunStatus
from cemaf.core.execution import CancellationToken
from cemaf.core.recovery import AutoHealManager
from cemaf.core.types import JSON, NodeID, RunID
from cemaf.core.utils import utc_now
from cemaf.evals.online import EvalTrigger, GateFailure, OnlineEvalPipeline
from cemaf.evals.police import QualityPolice
from cemaf.events.protocols import Event, EventBus, EventType
from cemaf.memory.session import SessionManager
from cemaf.moderation.pipeline import ModerationPipeline
from cemaf.observability import get_logger, get_metrics
from cemaf.observability.budget_guard import BudgetGuard, RuntimeUsage, track_runtime_usage
from cemaf.observability.health import HealthMonitor
from cemaf.observability.run_logger import RunLogger
from cemaf.orchestration.dag import DAG, Edge, EdgeCondition, Node
from cemaf.orchestration.dependency_resolver import resolve_node_input
from cemaf.orchestration.node_handlers import (
    NodeHandlerContext,
    execute_conditional_node,
    execute_loop_node,
    execute_parallel_node,
    execute_router_node,
)
from cemaf.orchestration.node_handlers import (
    run_parallel_nodes as _run_parallel_nodes,
)
from cemaf.orchestration.services import RuntimeServices

logger = get_logger("orchestration.executor")
metrics = get_metrics()


# Per-run state lives in ContextVars so a single DAGExecutor instance is
# safe under concurrent run() calls — each async task sees its own run's
# route choices and correlation id without clobbering siblings. Defaults
# are None; run() seeds both on entry via .set() with fresh values.
_route_choices_var: ContextVar[dict[NodeID, set[NodeID]] | None] = ContextVar(
    "cemaf_route_choices",
    default=None,
)
_correlation_id_var: ContextVar[str] = ContextVar(
    "cemaf_correlation_id",
    default="",
)


_STOPPED_BEFORE_FINISHING = "the run was cancelled or stopped before it finished"


class HaltReason(StrEnum):
    """Why a DAG execution was halted mid-flight.

    Enum-typed so on-call engineers reading logs at 3am know immediately
    which gate fired — a bare `should_halt=True` with no reason is
    debuggable-pain.
    """

    BUDGET_EXHAUSTED = "budget_exhausted"
    QUALITY_DEGRADED = "quality_degraded"
    GATE_EVAL_FAILED = "gate_eval_failed"


ONLINE_GATE_METADATA_KEY = "online_gate"
ONLINE_GATE_SOURCE = "OnlineEvalPipeline"
HALT_METADATA_KEY = "halt"
CHECKPOINT_SNAPSHOT_MAX_CHARS = 500


def _context_snapshot(*, context: Context) -> dict[str, str]:
    """Context values as trimmed strings, the shape checkpoint events and gates see."""
    return {key: str(value)[:CHECKPOINT_SNAPSHOT_MAX_CHARS] for key, value in context.data.items()}


def _replace_node_result(
    *,
    node_results: list[NodeResult],
    completed: dict[NodeID, NodeResult],
    result: NodeResult,
) -> None:
    """Swap the latest recorded result for this node with a revised one."""
    for result_index in range(len(node_results) - 1, -1, -1):
        if node_results[result_index].node_id == result.node_id:
            node_results[result_index] = result
            break
    completed[result.node_id] = result


@dataclass(slots=True)
class _HealState:
    """Mutable per-attempt state for autonomous healing inside _execute_with_retry."""

    max_attempts: int
    count: int = 0
    attempted_keys: set[str] = field(default_factory=set)
    exhausted: bool = False


@dataclass(frozen=True, slots=True)
class HaltSignal:
    """Signal raised by an outer controller to stop mid-flight execution.

    `reason` drives alerting/routing; `detail` is a free-form human hint
    (budget state dict, quality window, etc.) for logs. `source` names
    the component that raised — BudgetGuard, QualityPolice, etc.
    """

    reason: HaltReason
    source: str
    detail: str = ""


def _stop_metadata(*, checkpoint_error: str | None) -> JSON:
    """Result metadata recording a stop checkpoint that could not be saved."""
    return {"checkpoint_error": checkpoint_error} if checkpoint_error else {}


def _new_run_id() -> RunID:
    """A run id with 128 random bits, so runs started at the same instant never share checkpoints."""
    return RunID(f"run_{uuid4().hex}")


def _failure_stops_run(*, node: Node, result: NodeResult) -> bool:
    """True when a failed node ends the run rather than letting it continue down other edges.

    A deterministic gate rejection, or a failed online GATE check, is terminal even when
    the node normally retries failures: the output was already judged, so unconditional
    edges must not let downstream work run around that decision.
    """
    interceptor_metadata = result.metadata.get("interceptors")
    gate_rejected = isinstance(interceptor_metadata, dict) and bool(interceptor_metadata.get("gate_rejected"))
    # An online GATE verdict (SPEC-01a Inv 15) halts the run even for retrying or CONDITIONAL nodes.
    online_gate_failed = ONLINE_GATE_METADATA_KEY in result.metadata
    return (
        not result.success
        and (not node.retry_on_failure or gate_rejected or online_gate_failed)
        and (node.type != NodeType.CONDITIONAL or online_gate_failed)
    )


def _current_route_choices() -> dict[NodeID, set[NodeID]]:
    """Read-accessor with defensive empty-dict fallback for pre-run reads."""
    choices = _route_choices_var.get()
    if choices is None:
        return {}
    return choices


def _derive_goal_text_for_event(*, inputs: dict[str, Any]) -> str:
    """First populated well-known goal field in inputs; '' on miss."""
    if not isinstance(inputs, dict):
        return ""
    for key in ("objective", "goal", "description", "task", "query", "feature_description"):
        value = inputs.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return ""


def _flatten_for_moderation(*, output: Any, max_depth: int = 10) -> str:
    """Extract concatenated string leaves from a possibly nested output.

    str(dict) produces Python repr (`{'key': 'val'}`) which moderation gates
    can't meaningfully parse — the separators and quotes drown out semantic
    content. This walker pulls every string leaf out and joins them with
    newlines so moderation sees the actual language, not the container.
    """
    parts: list[str] = []

    def _walk(value: Any, depth: int) -> None:
        if depth > max_depth:
            return
        if isinstance(value, str):
            parts.append(value)
        elif isinstance(value, dict):
            for v in value.values():
                _walk(v, depth + 1)
        elif isinstance(value, (list, tuple, set)):
            for v in value:
                _walk(v, depth + 1)
        elif value is None or isinstance(value, bool):
            return
        else:
            parts.append(str(value))

    _walk(output, 0)
    return "\n".join(parts)


class ExecutorConfig(BaseModel):
    """
    Configuration for DAGExecutor.

    Provides settings for execution behavior, logging, events, and moderation.
    """

    model_config = {"frozen": True}

    max_parallel: int = Field(
        default=MAX_PARALLEL_NODES,
        description="Maximum number of parallel node executions",
    )
    enable_logging: bool = Field(
        default=True,
        description="Enable run logging for replay and debugging",
    )
    enable_events: bool = Field(
        default=True,
        description="Enable event bus integration",
    )
    enable_moderation: bool = Field(
        default=True,
        description="Enable moderation pipeline for content safety",
    )
    merge_strategy: str = Field(
        default="last_write_wins",
        description="Strategy for merging parallel branch contexts: "
        "'last_write_wins', 'raise_on_conflict', 'deep_merge'",
    )
    node_timeout_seconds: float = Field(
        default=300.0,
        description="Per-node execution timeout in seconds",
    )


# NodeResult / ExecutionResult moved to orchestration/results.py (leaf value types)
# to break import cycles; re-exported here for backward-compatible imports.
from cemaf.orchestration.results import ExecutionResult as ExecutionResult  # noqa: E402
from cemaf.orchestration.results import NodeResult as NodeResult  # noqa: E402


@runtime_checkable
class NodeExecutor(Protocol):
    """Protocol for executing a node."""

    async def execute_node(
        self,
        node: Node,
        context: Context,  # Updated to Context
    ) -> NodeResult:
        """Execute a single node."""
        ...


class DAGExecutor:
    """
    Executes DAGs with dependency resolution and parallel execution.

    Supports:
    - TOOL/SKILL/AGENT nodes: Sequential execution
    - PARALLEL nodes: Concurrent execution of sub-nodes
    - ROUTER nodes: Conditional branching based on context
    - Edge conditions: ON_SUCCESS, ON_FAILURE, CONDITIONAL
    - Context patch emission for provenance tracking
    - Run logging for replay and debugging

    Usage:
        executor = DAGExecutor(node_executor=my_executor)
        result = await executor.run(dag, initial_context)

        # With logging
        executor = DAGExecutor(
            node_executor=my_executor,
            run_logger=InMemoryRunLogger(),
        )
    """

    def __init__(
        self,
        node_executor: NodeExecutor,
        *,
        services: RuntimeServices | None = None,
        config: ExecutorConfig | None = None,
        require_healthy: bool = True,
        # --- legacy kwargs (removed in 0.4) ---
        max_parallel: int | None = None,
        run_logger: RunLogger | None = None,
        event_bus: EventBus | None = None,
        moderation_pipeline: ModerationPipeline | None = None,
        merge_strategy: MergeStrategy | None = None,
        health_registry: HealthMonitor | None = None,
        auto_heal_manager: AutoHealManager | None = None,
        budget_guard: BudgetGuard | None = None,
        session_manager: SessionManager | None = None,
        node_timeout_seconds: float | None = None,
        quality_police: QualityPolice | None = None,
    ) -> None:
        """Construct a DAGExecutor from bundled services + config.

        Canonical form:
            DAGExecutor(
                node_executor=x,
                services=RuntimeServices(...),
                config=ExecutorConfig(...),
            )

        The legacy individual kwargs (run_logger, event_bus, …) are accepted
        during the 0.3.x line for migration ease but will be removed in 0.4.
        Mixing `services=` with a legacy kwarg is a ValueError — pick one.
        """
        if services is not None and any(
            v is not None
            for v in (
                run_logger,
                event_bus,
                moderation_pipeline,
                health_registry,
                auto_heal_manager,
                budget_guard,
                session_manager,
                quality_police,
            )
        ):
            raise ValueError(
                "Cannot mix `services=RuntimeServices(...)` with legacy per-field "
                "kwargs. Pass either a services bundle or the legacy kwargs — not both."
            )
        if services is None:
            services = RuntimeServices(
                run_logger=run_logger,
                event_bus=event_bus,
                moderation_pipeline=moderation_pipeline,
                health_monitor=health_registry,
                auto_heal_manager=auto_heal_manager,
                budget_guard=budget_guard,
                session_manager=session_manager,
                quality_police=quality_police,
            )
        cfg = config or ExecutorConfig()
        self._node_executor = node_executor
        self._max_parallel = max_parallel if max_parallel is not None else cfg.max_parallel
        self._node_timeout = (
            node_timeout_seconds if node_timeout_seconds is not None else cfg.node_timeout_seconds
        )
        self._run_logger = services.run_logger
        self._event_bus = services.event_bus
        self._moderation_pipeline = services.moderation_pipeline if cfg.enable_moderation else None
        self._quality_police = services.quality_police
        self._online_eval_pipeline = services.online_eval_pipeline
        self._merge_strategy = merge_strategy or DEFAULT_MERGE_STRATEGY
        self._health_registry = services.health_monitor
        self._require_healthy = require_healthy
        self._auto_heal_manager = services.auto_heal_manager
        self._budget_guard = services.budget_guard
        self._session_manager = services.session_manager
        self._tracer = services.tracer
        self._checkpointer = services.checkpointer
        if services.checkpoint_interval < 1:
            raise ValueError("RuntimeServices.checkpoint_interval must be >= 1")
        self._checkpoint_interval = services.checkpoint_interval
        self._knowledge_graph = services.knowledge_graph
        self._agent_directory = services.agent_directory
        self._collision_policy = services.collision_policy

    def _halt_signal(self) -> HaltSignal | None:
        """Aggregate halt check across all outer controllers.

        Returns the first-firing signal with structured reason + source, so
        logs and alerts carry WHY the DAG stopped. None = keep running.

        Priority: budget (harder stop — you literally can't afford more)
        over quality (soft stop — outputs are degraded).
        """
        if self._budget_guard is not None and self._budget_guard.should_halt():
            return HaltSignal(
                reason=HaltReason.BUDGET_EXHAUSTED,
                source="BudgetGuard",
                detail=str(self._budget_guard.to_dict()),
            )
        if self._quality_police is not None and self._quality_police.should_halt():
            return HaltSignal(
                reason=HaltReason.QUALITY_DEGRADED,
                source="QualityPolice",
                detail=str(self._quality_police.to_dict()),
            )
        return None

    async def _check_online_gate(
        self,
        *,
        pipeline: OnlineEvalPipeline,
        node: Node,
        result: NodeResult,
        context: Context,
        run_id: RunID,
        dag_name: str,
    ) -> GateFailure | None:
        """Run the online GATE bindings for a finished node; checkpointed nodes also check the context."""
        workspace_raw = context.data.get("workspace_id")
        workspace_id = str(workspace_raw) if workspace_raw is not None else None
        gate_failure = await pipeline.check_gate(
            node_id=str(node.id),
            output=result.output,
            trigger=EvalTrigger.EVERY_NODE,
            run_id=str(run_id),
            dag_name=dag_name,
            workspace_id=workspace_id,
        )
        if gate_failure is not None or not (node.checkpoint_enabled or node.type == NodeType.CHECKPOINT):
            return gate_failure
        return await pipeline.check_gate(
            node_id=str(node.id),
            output=_context_snapshot(context=context),
            trigger=EvalTrigger.CHECKPOINT_ONLY,
            run_id=str(run_id),
            dag_name=dag_name,
            workspace_id=workspace_id,
        )

    def _should_halt(self) -> bool:
        """Bool adapter over _halt_signal() for the NodeHandlerContext.should_halt callback."""
        return self._halt_signal() is not None

    def _end_run_if_still_open(self, *, run_id: RunID, final_context: Context, error: str) -> None:
        """Close this run's record as a failure unless it was already closed."""
        if self._run_logger is None:
            return
        current = self._run_logger.get_current_record()
        if current is None or current.run_id != str(run_id) or current.completed_at is not None:
            return
        self._run_logger.end_run(final_context=final_context, success=False, error=error)

    async def _emit_event(self, event_type: EventType, payload: JSON) -> None:
        """Emit event if bus is configured."""
        if self._event_bus is None:
            return
        event = Event.create(
            type=event_type,
            payload=payload,
            source="dag_executor",
            correlation_id=_correlation_id_var.get(),
        )
        await self._event_bus.publish(event=event)

    async def _save_checkpoint_on_stop(
        self,
        *,
        run_id: RunID,
        dag: DAG,
        completed: dict[NodeID, NodeResult],
        context: Context,
        error: str,
    ) -> str | None:
        """Save the FAILED checkpoint for a stopping run; return the save error instead of raising it."""
        try:
            await self._save_runtime_checkpoint(
                run_id=run_id,
                dag=dag,
                status=RunStatus.FAILED,
                completed=completed,
                context=context,
                error=error,
            )
        except Exception as exc:
            logger.warning("Could not save the stop checkpoint", run_id=str(run_id), error=str(exc))
            return str(exc)
        return None

    async def _save_runtime_checkpoint(
        self,
        *,
        run_id: RunID,
        dag: DAG,
        status: RunStatus,
        completed: dict[NodeID, NodeResult],
        context: Context,
        error: str | None = None,
        failed_node: NodeID | None = None,
    ) -> None:
        """Persist native executor state without bypassing runtime services."""
        if self._checkpointer is None:
            return
        from cemaf.orchestration.checkpointer import DAGCheckpoint

        order = dag.topological_sort()
        pending_nodes = (
            ()
            if status is RunStatus.COMPLETED
            else tuple(node_id for node_id in order if node_id not in completed or node_id == failed_node)
        )
        route_choices = {
            str(source): [str(target) for target in sorted(targets, key=str)]
            for source, targets in _current_route_choices().items()
        }
        await self._checkpointer.save(
            DAGCheckpoint(
                run_id=run_id,
                dag_name=dag.name,
                status=status,
                completed_nodes=tuple(completed),
                unsuccessful_nodes=tuple(
                    node_id for node_id, result in completed.items() if not result.success
                ),
                pending_nodes=pending_nodes,
                context=context,
                error=error,
                failed_node=failed_node,
                route_choices=route_choices,
            )
        )

    async def _moderate_result(self, *, result: NodeResult, context: Context) -> NodeResult:
        """Moderate a successful candidate before it becomes durable state."""
        if self._moderation_pipeline is None or not result.success or result.output is None:
            return result

        metadata = dict(result.metadata or {})
        metadata["_moderation_checked"] = True
        moderation_result = await self._moderation_pipeline.check_output(
            content=_flatten_for_moderation(output=result.output),
            context=context,
        )
        if moderation_result.allowed:
            return dataclasses.replace(result, metadata=metadata)

        violation_codes = [v.code for v in moderation_result.violations]
        logger.warning(
            "Node output blocked by moderation",
            node_id=str(result.node_id),
            violations=violation_codes,
        )
        metadata["moderation_blocked"] = True
        metadata["moderation_violations"] = violation_codes
        return NodeResult(
            node_id=result.node_id,
            success=False,
            output=None,
            error=f"Output blocked by moderation (codes: {violation_codes or ['unspecified']})",
            duration_ms=result.duration_ms,
            metadata=metadata,
        )

    async def _ingest_accepted_result(self, *, result: NodeResult, run_id: RunID) -> NodeResult:
        """Store only a final, gate-accepted agent result in session memory."""
        if self._session_manager is None or not result.success or result.output is None:
            return result
        metadata = dict(result.metadata or {})
        agent_name = metadata.get("agent_id")
        if not isinstance(agent_name, str) or not agent_name:
            return result
        try:
            await self._session_manager.ingest(
                session_id=str(run_id),
                key=f"{agent_name}_output",
                value={"output": result.output, "agent": agent_name},
            )
        except Exception as exc:
            logger.warning("Failed to ingest result for '%s'", agent_name, exc_info=True)
            warnings = list(metadata.get("context_warnings") or ())
            warnings.append(
                {
                    "stage": "session_ingest",
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                }
            )
            metadata["context_warnings"] = tuple(warnings)
            return dataclasses.replace(result, metadata=metadata)
        return result

    async def run(
        self,
        dag: DAG,
        initial_context: Context | None = None,
        run_id: RunID | None = None,
        cancellation_token: CancellationToken | None = None,
    ) -> ExecutionResult:
        """Public entry point. Wraps _run_impl in ContextVar reset guard."""
        effective_run_id = run_id or _new_run_id()
        route_token = _route_choices_var.set({})
        correlation_token = _correlation_id_var.set(str(effective_run_id))
        try:
            return await self._run_impl(
                dag=dag,
                initial_context=initial_context,
                run_id=effective_run_id,
                cancellation_token=cancellation_token,
            )
        finally:
            # Reset ContextVars so sequential awaits in the same task don't
            # inherit stale state from this run. Task-copy semantics protect
            # concurrent runs; this protects sequential ones.
            _route_choices_var.reset(route_token)
            _correlation_id_var.reset(correlation_token)

    async def resume(
        self,
        run_id: RunID,
        dag: DAG,
        cancellation_token: CancellationToken | None = None,
    ) -> ExecutionResult:
        """Resume a natively checkpointed run through the same service root."""
        if self._checkpointer is None:
            raise ValueError("RuntimeServices.checkpointer is required for resume")
        checkpoint = await self._checkpointer.load(run_id)
        if checkpoint is None:
            raise ValueError(f"No checkpoint found for {run_id}")
        if not checkpoint.can_resume():
            raise ValueError(f"Cannot resume: status={checkpoint.status}")
        if checkpoint.dag_name != dag.name:
            raise ValueError(f"DAG mismatch: {checkpoint.dag_name} != {dag.name}")

        restored_routes = {
            NodeID(source): {NodeID(target) for target in targets}
            for source, targets in checkpoint.route_choices.items()
            if isinstance(targets, (list, tuple, set))
        }
        route_token = _route_choices_var.set(restored_routes)
        correlation_token = _correlation_id_var.set(str(run_id))
        try:
            return await self._run_impl(
                dag=dag,
                initial_context=checkpoint.context,
                run_id=run_id,
                cancellation_token=cancellation_token,
                resume_checkpoint=checkpoint,
            )
        finally:
            _route_choices_var.reset(route_token)
            _correlation_id_var.reset(correlation_token)

    async def _run_impl(
        self,
        dag: DAG,
        initial_context: Context | None = None,
        run_id: RunID | None = None,
        cancellation_token: CancellationToken | None = None,
        resume_checkpoint: Any | None = None,
    ) -> ExecutionResult:
        """
        Execute the DAG.

        Args:
            dag: The DAG to execute
            initial_context: Starting context
            run_id: Optional run ID (generated if not provided)

        Returns:
            ExecutionResult with all node results and final context
        """
        # ContextVars were set by the public run() wrapper and will be
        # reset in its finally block. We just read them here.
        run_id = run_id or _new_run_id()
        context = initial_context or Context()
        node_results: list[NodeResult] = []
        started_at = utc_now()
        health_check_metadata: JSON = {}

        # Record DAG execution start
        metrics.counter("cemaf.dag.executions.total", tags={"dag_name": dag.name})
        logger.info(
            "Starting DAG execution",
            dag_name=dag.name,
            run_id=str(run_id),
            num_nodes=len(dag.nodes),
        )

        # Start logging if logger is configured
        if self._run_logger:
            self._run_logger.start_run(
                run_id=str(run_id),
                dag_name=dag.name,
                initial_context=context,
            )

        # Bootstrap memory session
        if self._session_manager:
            try:
                await self._session_manager.bootstrap(session_id=str(run_id))
            except Exception as e:
                logger.warning("Memory session bootstrap failed: %s", e)

        # Emit DAG started event after session bootstrap so event subscribers
        # can record it into the active episode.
        await self._emit_event(
            event_type=EventType.DAG_STARTED,
            payload={"dag_name": dag.name, "run_id": str(run_id)},
        )

        completed: dict[NodeID, NodeResult] = {}
        try:
            # Validate DAG
            dag.validate_structure()
            # Health check - fail-fast if critical dependencies unavailable
            if self._health_registry and self._require_healthy:
                health_result = await self._health_registry.check_all()
                health_check_metadata = health_result.__dict__

                from cemaf.observability.health import HealthStatus

                if health_result.status == HealthStatus.UNHEALTHY:
                    logger.error(
                        "Execution blocked by health check failure",
                        extra={
                            "health_status": health_result.status,
                            "health_message": health_result.message,
                            "dag_name": dag.name,
                            "run_id": str(run_id),
                        },
                    )
                    # Record health check blocking metric
                    metrics.counter(
                        "cemaf.dag.executions.blocked_by_health",
                        tags={"dag_name": dag.name},
                    )
                    # End run logging if started
                    if self._run_logger:
                        self._run_logger.end_run(
                            final_context=context,
                            success=False,
                            error=f"Health check failed: {health_result.message}",
                        )

                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        error=f"Pre-execution health check failed: {health_result.message}",
                        started_at=started_at,
                        completed_at=utc_now(),
                        health_check_metadata=health_check_metadata,
                    )

            # Get execution order
            order = dag.topological_sort()

            # Track completed nodes for edge conditions
            if resume_checkpoint is not None:
                for completed_node in resume_checkpoint.completed_nodes:
                    if completed_node != resume_checkpoint.failed_node:
                        completed[completed_node] = NodeResult(
                            node_id=completed_node,
                            success=completed_node not in resume_checkpoint.unsuccessful_nodes,
                            metadata={"resumed_from_checkpoint": True},
                        )

            if self._checkpointer is not None and resume_checkpoint is None:
                await self._save_runtime_checkpoint(
                    run_id=run_id,
                    dag=dag,
                    status=RunStatus.RUNNING,
                    completed=completed,
                    context=context,
                )

            # Build handler context for node-type dispatchers. route_choices
            # is a dict reference shared with the ContextVar's view; mutations
            # by handlers propagate to readers via the same object.
            # `should_halt` lets inner LOOP handlers poll for outer halts
            # (QualityPolice, BudgetGuard) between iterations so they don't
            # waste N-1 LLM calls after halt fires.
            handler_ctx = NodeHandlerContext(
                route_choices=_current_route_choices(),
                apply_output=self._apply_node_output,
                execute_with_retry=self._execute_with_retry,
                merge_strategy=self._merge_strategy,
                max_parallel=self._max_parallel,
                run_logger=self._run_logger,
                correlation_id=_correlation_id_var.get(),
                should_halt=self._should_halt,
                agent_directory=self._agent_directory,
                collision_policy=self._collision_policy,
                event_bus=self._event_bus,
            )

            for node_id in order:
                # Check cancellation before each node
                if cancellation_token and cancellation_token.is_cancelled:
                    cancel_msg = f"Execution cancelled: {cancellation_token.reason}"
                    logger.warning(cancel_msg, dag_name=dag.name, run_id=str(run_id))
                    checkpoint_error = await self._save_checkpoint_on_stop(
                        run_id=run_id, dag=dag, completed=completed, context=context, error=cancel_msg
                    )
                    if self._run_logger:
                        self._run_logger.end_run(
                            final_context=context,
                            success=False,
                            error=cancel_msg,
                        )
                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        node_results=tuple(node_results),
                        final_context=context,
                        error=cancel_msg,
                        started_at=started_at,
                        completed_at=utc_now(),
                        health_check_metadata=health_check_metadata,
                        metadata=_stop_metadata(checkpoint_error=checkpoint_error),
                    )

                if node_id in completed:
                    continue

                node = dag.get_node(node_id)
                if not node:
                    continue

                # Check if we should execute this node based on edge conditions
                incoming = dag.get_incoming_edges(node_id)
                should_execute = self._should_execute_node(node, incoming, completed, context)

                if not should_execute:
                    continue

                # Halt before spending on the next node, not only after a node
                # succeeds: a resumed run whose budget is already spent must stop
                # here instead of paying for one more node on every resume.
                pre_node_halt = self._halt_signal()
                if pre_node_halt is not None:
                    halt_msg = f"Execution halted before {node_id}: {pre_node_halt.reason.value}"
                    logger.warning(
                        halt_msg, dag_name=dag.name, run_id=str(run_id), source=pre_node_halt.source
                    )
                    checkpoint_error = await self._save_checkpoint_on_stop(
                        run_id=run_id, dag=dag, completed=completed, context=context, error=halt_msg
                    )
                    if self._run_logger:
                        self._run_logger.end_run(final_context=context, success=False, error=halt_msg)
                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        node_results=tuple(node_results),
                        final_context=context,
                        error=halt_msg,
                        started_at=started_at,
                        completed_at=utc_now(),
                        health_check_metadata=health_check_metadata,
                        metadata={
                            HALT_METADATA_KEY: {
                                "reason": pre_node_halt.reason.value,
                                "source": pre_node_halt.source,
                                "detail": pre_node_halt.detail,
                            },
                            **_stop_metadata(checkpoint_error=checkpoint_error),
                        },
                    )

                # Keep the pre-node state so non-standard aggregate nodes can
                # be rolled back if their final output fails moderation.
                context_before_node = context

                # Handle different node types
                if node.type == NodeType.PARALLEL:
                    (
                        group_result,
                        parallel_results,
                        new_context,
                    ) = await execute_parallel_node(
                        dag,
                        node,
                        context,
                        handler_ctx=handler_ctx,
                    )
                    context = new_context
                    node_results.append(group_result)
                    completed[node_id] = group_result

                    for parallel_result in parallel_results:
                        node_results.append(parallel_result)
                        completed[parallel_result.node_id] = parallel_result

                    result = group_result

                elif node.type == NodeType.ROUTER:
                    result, new_context = execute_router_node(node, context, handler_ctx=handler_ctx)
                    context = new_context
                    node_results.append(result)
                    completed[node_id] = result

                elif node.type == NodeType.CONDITIONAL:
                    result, new_context = execute_conditional_node(node, context, handler_ctx=handler_ctx)
                    context = new_context
                    node_results.append(result)
                    completed[node_id] = result

                elif node.type == NodeType.LOOP:
                    result, loop_results, new_context = await execute_loop_node(
                        dag,
                        node,
                        context,
                        handler_ctx=handler_ctx,
                    )
                    context = new_context
                    node_results.append(result)
                    completed[node_id] = result
                    for loop_result in loop_results:
                        node_results.append(loop_result)
                    # Mark body nodes as completed so topo sort skips them
                    for body_id in (node.config or {}).get("body_node_ids", []):
                        completed[NodeID(body_id)] = result

                elif node.type == NodeType.CHECKPOINT:
                    # Checkpoint node — emit DAG_CHECKPOINT for eval pipeline
                    checkpoint_result = NodeResult(
                        node_id=node_id,
                        success=True,
                        output={"checkpoint": str(node_id)},
                        duration_ms=0.0,
                    )
                    node_results.append(checkpoint_result)
                    completed[node_id] = checkpoint_result
                    result = checkpoint_result

                    _cp_ws = context.data.get("workspace_id")
                    _cp_workspace = str(_cp_ws) if _cp_ws is not None else None
                    await self._emit_event(
                        event_type=EventType.DAG_CHECKPOINT,
                        payload={
                            "node_id": str(node_id),
                            "dag_name": dag.name,
                            "dag_total_nodes": len(order),
                            "run_id": str(run_id),
                            "workspace_id": _cp_workspace,
                            "context_snapshot": _context_snapshot(context=context),
                        },
                    )

                else:
                    # Standard execution (TOOL, SKILL, AGENT)
                    result, new_context = await self._execute_with_retry(node, context)  # Added new_context
                    context = new_context  # Update context
                    node_results.append(result)
                    completed[node_id] = result

                # Standard nodes are moderated inside _try_once, before their
                # output is applied. Aggregate node handlers are checked here;
                # if blocked, restore their pre-node context before anything is
                # announced as completed.
                if not (result.metadata or {}).get("_moderation_checked"):
                    moderated_result = await self._moderate_result(result=result, context=context_before_node)
                    if moderated_result is not result:
                        result = moderated_result
                        if not result.success:
                            context = context_before_node
                        _replace_node_result(node_results=node_results, completed=completed, result=result)

                # Online GATE bindings are checked here, before the node is announced
                # or checkpointed, so a failure turns into a terminal node failure on
                # any event bus and a resume re-runs (and re-checks) this node.
                online_gate_failure: GateFailure | None = None
                if result.success and self._online_eval_pipeline is not None:
                    online_gate_failure = await self._check_online_gate(
                        pipeline=self._online_eval_pipeline,
                        node=node,
                        result=result,
                        context=context,
                        run_id=run_id,
                        dag_name=dag.name,
                    )
                    if online_gate_failure is not None:
                        result = NodeResult(
                            node_id=node_id,
                            success=False,
                            error=online_gate_failure.message,
                            duration_ms=result.duration_ms,
                            metadata={
                                **result.metadata,
                                ONLINE_GATE_METADATA_KEY: {
                                    "score": online_gate_failure.score,
                                    "rejected_output": result.output,
                                },
                            },
                        )
                        context = context_before_node
                        _replace_node_result(node_results=node_results, completed=completed, result=result)

                # Record per-node metrics.
                # We deliberately do NOT include node_id or run_id in tags —
                # those are unbounded cardinality dimensions and will OOM a
                # Prometheus registry within hours of real traffic. node_id and
                # run_id live in structured logs and audit entries where they
                # belong; metrics stay aggregable.
                node_type_name = node.type.value if hasattr(node.type, "value") else str(node.type)
                node_tags = {
                    "node_type": node_type_name,
                    "dag_name": dag.name,
                    "status": "success" if result.success else "failed",
                }
                metrics.counter("cemaf.node.executions.total", tags=node_tags)
                metrics.histogram("cemaf.node.duration_ms", result.duration_ms, tags=node_tags)
                if result.success:
                    metrics.counter("cemaf.node.executions.success", tags=node_tags)
                else:
                    metrics.counter("cemaf.node.executions.failed", tags=node_tags)

                # Emit node completion event (run_id + workspace_id for downstream audit / eval correlation)
                _ws_raw = context.data.get("workspace_id")
                _workspace_scope = str(_ws_raw) if _ws_raw is not None else None
                # Surface recovery + interceptor info from result.metadata so
                # subscribers (audit trail, harvest engine, quality police) can
                # react to "this node recovered N times" or "this node was
                # gate-rejected" without needing to re-walk the full result.
                # Keys are present-only — quiet for the happy path.
                _recovery_attempts = result.metadata.get("recovery_attempts")
                _gate_rejected = (result.metadata.get("interceptors") or {}).get("gate_rejected")
                _payload: dict[str, Any] = {
                    "node_id": str(node_id),
                    "success": result.success,
                    "duration_ms": result.duration_ms,
                    "error": result.error,
                    "output": result.output,
                    "run_id": str(run_id),
                    "workspace_id": _workspace_scope,
                }
                # Name who did the work, so the audit entry is attributed to the agent
                # or tool instead of the framework.
                _agent_id = result.metadata.get("agent_id") or (
                    node.ref_id if node.type == NodeType.AGENT else ""
                )
                if isinstance(_agent_id, str) and _agent_id:
                    _payload["agent_id"] = _agent_id
                elif node.type == NodeType.TOOL and node.ref_id:
                    _payload["tool_id"] = node.ref_id
                if _recovery_attempts is not None:
                    _payload["recovery_attempts"] = _recovery_attempts
                if _gate_rejected:
                    _payload["gate_rejected"] = True
                # Surface the node's decision metadata (council verdict + ballots,
                # auction winner + score, gate verdict) into the audit-feeding
                # event, so the audit trail's NODE_EXECUTED entry records WHAT was
                # decided — not just that a node ran. Without this the trail is
                # blind to the very decisions the glassbox claims to capture.
                for _decision_key in ("council", "selection", "auction", "gate"):
                    _decision = result.metadata.get(_decision_key)
                    if _decision is not None:
                        _payload[_decision_key] = _decision
                await self._emit_event(
                    event_type=EventType.TASK_COMPLETED if result.success else EventType.TASK_FAILED,
                    payload=_payload,
                )

                # Fire checkpoint event if node has checkpoint marker
                if node.checkpoint_enabled and result.success and node.type != NodeType.CHECKPOINT:
                    _cp2_ws = context.data.get("workspace_id")
                    _cp2_workspace = str(_cp2_ws) if _cp2_ws is not None else None
                    await self._emit_event(
                        event_type=EventType.DAG_CHECKPOINT,
                        payload={
                            "node_id": str(node_id),
                            "dag_name": dag.name,
                            "dag_total_nodes": len(order),
                            "run_id": str(run_id),
                            "workspace_id": _cp2_workspace,
                            "context_snapshot": _context_snapshot(context=context),
                        },
                    )

                if self._checkpointer is not None and len(node_results) % self._checkpoint_interval == 0:
                    await self._save_runtime_checkpoint(
                        run_id=run_id,
                        dag=dag,
                        status=RunStatus.RUNNING,
                        completed=completed,
                        context=context,
                        error=result.error,
                        failed_node=node_id if _failure_stops_run(node=node, result=result) else None,
                    )

                # Budget guard halt check after each node. Cost recording
                # itself happens inside _execute_with_retry (see there), so
                # LOOP body iterations also count toward the cap — otherwise
                # a runaway loop could burn its entire cost budget before the
                # outer halt check sees anything.
                if self._budget_guard and result.success and self._budget_guard.should_halt():
                    completed_at = utc_now()
                    duration_ms = (completed_at - started_at).total_seconds() * 1000
                    halt_msg = "Budget exhausted - execution halted"
                    checkpoint_error = await self._save_checkpoint_on_stop(
                        run_id=run_id, dag=dag, completed=completed, context=context, error=halt_msg
                    )
                    logger.warning(
                        halt_msg,
                        dag_name=dag.name,
                        budget_state=self._budget_guard.to_dict(),
                    )
                    if self._run_logger:
                        self._run_logger.end_run(
                            final_context=context,
                            success=False,
                            error=halt_msg,
                        )
                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        node_results=tuple(node_results),
                        final_context=context,
                        error=halt_msg,
                        started_at=started_at,
                        completed_at=completed_at,
                        health_check_metadata=health_check_metadata,
                        metadata={
                            "budget_guard": self._budget_guard.to_dict(),
                            **_stop_metadata(checkpoint_error=checkpoint_error),
                        },
                    )

                # Quality police check after each node
                if self._quality_police and self._quality_police.should_halt():
                    completed_at = utc_now()
                    halt_msg = "Quality degradation - execution halted"
                    checkpoint_error = await self._save_checkpoint_on_stop(
                        run_id=run_id, dag=dag, completed=completed, context=context, error=halt_msg
                    )
                    logger.warning(
                        halt_msg,
                        dag_name=dag.name,
                        quality_state=self._quality_police.to_dict(),
                    )
                    if self._run_logger:
                        self._run_logger.end_run(
                            final_context=context,
                            success=False,
                            error=halt_msg,
                        )
                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        node_results=tuple(node_results),
                        final_context=context,
                        error=halt_msg,
                        started_at=started_at,
                        completed_at=completed_at,
                        health_check_metadata=health_check_metadata,
                        metadata=_stop_metadata(checkpoint_error=checkpoint_error),
                    )

                if _failure_stops_run(node=node, result=result):
                    # Record DAG failure metrics
                    completed_at = utc_now()
                    duration_ms = (completed_at - started_at).total_seconds() * 1000
                    error_type = result.metadata.get("error_type", "Unknown") if result.error else "None"
                    failure_tags = {"dag_name": dag.name, "error_type": error_type}
                    metrics.counter("cemaf.dag.executions.failed", tags=failure_tags)
                    metrics.histogram("cemaf.dag.duration_ms", duration_ms, tags=failure_tags)

                    logger.error(
                        "DAG execution failed at node",
                        dag_name=dag.name,
                        failed_node=str(node_id),
                        error=result.error,
                        duration_ms=duration_ms,
                    )

                    # End run logging
                    if self._run_logger:
                        self._run_logger.end_run(
                            final_context=context,
                            success=False,
                            error=result.error,
                        )

                    if self._checkpointer is not None:
                        await self._save_runtime_checkpoint(
                            run_id=run_id,
                            dag=dag,
                            status=RunStatus.FAILED,
                            completed=completed,
                            context=context,
                            error=result.error,
                            failed_node=node_id,
                        )

                    _ws_fail = context.data.get("workspace_id")
                    _workspace_fail = str(_ws_fail) if _ws_fail is not None else None
                    # Emit DAG failed event
                    await self._emit_event(
                        event_type=EventType.TASK_FAILED,
                        payload={
                            "dag_name": dag.name,
                            "run_id": str(run_id),
                            "failed_node": str(node_id),
                            "error": result.error,
                            "workspace_id": _workspace_fail,
                        },
                    )

                    return ExecutionResult(
                        run_id=run_id,
                        dag_name=dag.name,
                        status=RunStatus.FAILED,
                        node_results=tuple(node_results),
                        final_context=context,
                        error=result.error,
                        started_at=started_at,
                        completed_at=completed_at,
                        health_check_metadata=health_check_metadata,
                        metadata=(
                            {
                                HALT_METADATA_KEY: {
                                    **asdict(
                                        HaltSignal(
                                            reason=HaltReason.GATE_EVAL_FAILED,
                                            source=ONLINE_GATE_SOURCE,
                                            detail=online_gate_failure.message,
                                        )
                                    ),
                                    "node_id": online_gate_failure.node_id,
                                    "score": online_gate_failure.score,
                                }
                            }
                            if online_gate_failure is not None
                            else {}
                        ),
                    )

            if self._checkpointer is not None:
                await self._save_runtime_checkpoint(
                    run_id=run_id,
                    dag=dag,
                    status=RunStatus.COMPLETED,
                    completed=completed,
                    context=context,
                )

            # Record DAG success metrics
            completed_at = utc_now()
            duration_ms = (completed_at - started_at).total_seconds() * 1000
            success_tags = {"dag_name": dag.name, "status": "completed"}
            metrics.counter("cemaf.dag.executions.completed", tags=success_tags)
            metrics.histogram("cemaf.dag.duration_ms", duration_ms, tags=success_tags)
            metrics.gauge(
                "cemaf.dag.nodes.completed",
                len(node_results),
                tags={"dag_name": dag.name},
            )

            logger.info(
                "DAG execution completed successfully",
                dag_name=dag.name,
                run_id=str(run_id),
                num_nodes=len(node_results),
                duration_ms=duration_ms,
            )

            # Emit DAG completed event
            await self._emit_event(
                event_type=EventType.DAG_COMPLETED,
                payload={
                    "dag_name": dag.name,
                    "run_id": str(run_id),
                    "num_nodes": len(node_results),
                    "duration_ms": duration_ms,
                },
            )

            # Close the record as a success only once nothing else can fail the run,
            # so the record and the returned result always agree.
            if self._run_logger:
                self._run_logger.end_run(final_context=context, success=True)

            return ExecutionResult(
                run_id=run_id,
                dag_name=dag.name,
                status=RunStatus.COMPLETED,
                node_results=tuple(node_results),
                final_context=context,
                started_at=started_at,
                completed_at=completed_at,
                health_check_metadata=health_check_metadata,
            )

        except Exception as e:
            self._end_run_if_still_open(run_id=run_id, final_context=context, error=str(e))

            if self._checkpointer is not None:
                await self._save_runtime_checkpoint(
                    run_id=run_id,
                    dag=dag,
                    status=RunStatus.FAILED,
                    completed=completed,
                    context=context,
                    error=str(e),
                )

            # Record DAG exception metrics
            completed_at = utc_now()
            duration_ms = (completed_at - started_at).total_seconds() * 1000
            error_type = type(e).__name__
            exception_tags = {"dag_name": dag.name, "error_type": error_type}
            metrics.counter("cemaf.dag.executions.failed", tags=exception_tags)
            metrics.histogram("cemaf.dag.duration_ms", duration_ms, tags=exception_tags)

            logger.error(
                "DAG execution failed with exception",
                dag_name=dag.name,
                run_id=str(run_id),
                error=str(e),
                error_type=error_type,
                duration_ms=duration_ms,
                exc_info=True,
            )

            # Emit DAG failed event (exception path)
            await self._emit_event(
                event_type=EventType.SYSTEM_ERROR,
                payload={
                    "dag_name": dag.name,
                    "run_id": str(run_id),
                    "error": str(e),
                    "error_type": error_type,
                },
            )

            return ExecutionResult(
                run_id=run_id,
                dag_name=dag.name,
                status=RunStatus.FAILED,
                node_results=tuple(node_results),
                final_context=context,
                error=str(e),
                started_at=started_at,
                completed_at=completed_at,
                health_check_metadata=health_check_metadata,
            )

        finally:
            # A cancelled run reaches here with its record still open; close it as a failure.
            self._end_run_if_still_open(run_id=run_id, final_context=context, error=_STOPPED_BEFORE_FINISHING)

            # Dispose memory session regardless of outcome
            if self._session_manager:
                try:
                    await self._session_manager.dispose(session_id=str(run_id))
                except Exception as e:
                    logger.warning("Memory session dispose failed: %s", e)

            # Run-scoped identity retention cleanup (SPEC-18 §2.1) — same
            # unconditional, swallow-and-log shape as session dispose above.
            if self._agent_directory is not None:
                try:
                    await self._agent_directory.dispose(run_id=RunID(str(run_id)))
                except Exception as e:
                    logger.warning("Agent directory dispose failed: %s", e)

    def _should_execute_node(
        self,
        node: Node,
        incoming_edges: tuple[Edge, ...],
        completed: dict[NodeID, NodeResult],
        context: Context,  # Updated to Context
    ) -> bool:
        """Check if a node should be executed based on join semantics."""
        if not incoming_edges:
            return True

        join_mode = self._get_join_mode(node)
        satisfied_edges = [self._edge_satisfied(edge, completed, context) for edge in incoming_edges]

        if join_mode == "any":
            return any(satisfied_edges)

        return all(satisfied_edges)

    def _get_join_mode(self, node: Node) -> str:
        """Get join semantics for multi-incoming edges."""
        join_mode = ""
        if isinstance(node.config, dict):
            join_mode = str(node.config.get("join", node.config.get("join_mode", ""))).lower()

        if join_mode in {"any", "or"}:
            return "any"
        if join_mode in {"all", "and"}:
            return "all"
        return "all"

    def _edge_satisfied(
        self,
        edge: Edge,
        completed: dict[NodeID, NodeResult],
        context: Context,  # Updated to Context
    ) -> bool:
        """Check if an edge condition is satisfied."""
        source_result = completed.get(edge.source)
        if not source_result:
            return False

        allowed_targets = _current_route_choices().get(edge.source)
        if allowed_targets is not None and edge.target not in allowed_targets:
            return False

        if edge.condition == EdgeCondition.ALWAYS:
            return True
        if edge.condition == EdgeCondition.ON_SUCCESS:
            return source_result.success
        if edge.condition == EdgeCondition.ON_FAILURE:
            return not source_result.success
        if edge.condition == EdgeCondition.JSON_RULE:  # Removed CONDITIONAL
            if edge.condition_rule:
                try:
                    return edge.condition_rule.evaluate(context)
                except Exception as e:
                    # Log evaluation failure and return False as fallback
                    logger.warning(
                        "Edge condition evaluation failed: %s",
                        str(e),
                        edge_source=edge.source,
                        edge_target=edge.target,
                        exc_info=True,
                    )
                    return False
            return False

        return False

    def _apply_node_output(
        self,
        node: Node,
        result: NodeResult,
        context: Context,
    ) -> Context:
        """Update context with node output if configured."""
        if (result.success) and node.output_key and result.output is not None:
            # When node.structured_output=True, use the dict-form output for
            # context so downstream nodes can resolve $$key.subkey$$ via
            # dot-path. Otherwise keep the JSON-string form (backward compat).
            _ctx_out = (result.metadata or {}).get("_context_output")
            context_value = _ctx_out if (node.structured_output and _ctx_out is not None) else result.output

            # Prefer the agent's own rationale (if it recorded one) as the patch
            # reason, so context history explains WHY a value was produced — not
            # just which node emitted it. Falls back to the generic node label.
            agent_reason = str((result.metadata or {}).get("reasoning", "")).strip()
            patch_reason = agent_reason or f"Output from node '{node.id}'"

            # Create patch for provenance
            patch = ContextPatch(
                path=node.output_key,
                operation=PatchOperation.SET,
                value=context_value,
                source=self._get_patch_source(node),
                source_id=str(node.id),
                reason=patch_reason,
                correlation_id=_correlation_id_var.get(),
            )

            # Record patch
            if self._run_logger:
                self._run_logger.record_patch(patch)

            return context.apply(patch)
        return context

    def _get_patch_source(self, node: Node) -> PatchSource:
        """Get the appropriate patch source for a node type."""
        if node.type == NodeType.TOOL:
            return PatchSource.TOOL
        elif node.type == NodeType.AGENT:
            return PatchSource.AGENT
        elif node.type in (NodeType.ROUTER, NodeType.CONDITIONAL, NodeType.PARALLEL):
            return PatchSource.SYSTEM
        else:
            return PatchSource.SYSTEM

    # Node-type handlers delegated to cemaf.orchestration.node_handlers

    async def _execute_with_retry(
        self,
        node: Node,
        context: Context,
    ) -> tuple[NodeResult, Context]:
        """Execute a node with retry + autonomous healing.

        Refactored from a 158-line god-method into a driver loop + two
        helpers: `_try_once` (run + budget record) and `_try_heal` (attempt
        autonomous recovery). Behavior is unchanged — same tests pass — but
        each failure mode is now independently readable and testable.
        """
        max_attempts = max(1, node.max_retries) if node.retry_on_failure else 1
        heal = _HealState(max_attempts=2)
        current_context = context
        last_error: str | None = None
        last_result: NodeResult | None = None
        start_time = utc_now()

        for attempt in range(max_attempts):
            try:
                result, current_context = await self._try_once(node=node, context=current_context)
                last_result = result
                if result.success:
                    return result, current_context
                last_error = result.error

                # An interceptor gate-reject (SPEC-01a) is deterministic — retrying
                # re-runs the agent for an identical reject and burns budget. Stop now.
                interceptors_meta = result.metadata.get("interceptors")
                if isinstance(interceptors_meta, dict) and interceptors_meta.get("gate_rejected"):
                    return result, current_context

                # Try autonomous heal. Returns a new context iff heal succeeded
                # AND produced a different state — in that case we retry with
                # the healed context immediately (skip the sleep).
                healed_context = await self._try_heal(
                    node=node,
                    result=result,
                    context=current_context,
                    heal=heal,
                )
                if healed_context is not None:
                    current_context = healed_context
                    continue
                if heal.exhausted:
                    break
                if not node.retry_on_failure:
                    break
            except Exception as exc:
                last_error = str(exc)

            if attempt < max_attempts - 1:
                await asyncio.sleep(0.1 * (attempt + 1))

        end_time = utc_now()
        if last_result is not None:
            return last_result, current_context
        return (
            NodeResult(
                node_id=node.id,
                success=False,
                error=last_error or "Max retries exceeded",
                duration_ms=(end_time - start_time).total_seconds() * 1000,
            ),
            current_context,
        )

    async def _try_once(
        self,
        *,
        node: Node,
        context: Context,
    ) -> tuple[NodeResult, Context]:
        """Resolve inputs, execute the node once, apply output, record budget cost.

        The one-attempt unit that _execute_with_retry drives. Extracted so the
        per-attempt bookkeeping is readable in isolation and the retry loop
        is just `try once → decide → maybe heal → maybe retry`.
        """
        node_span = (
            self._tracer.start_span(
                "cemaf.node.attempt",
                attributes={
                    "cemaf.run.id": _correlation_id_var.get(),
                    "cemaf.node.id": str(node.id),
                    "cemaf.node.type": (node.type.value if hasattr(node.type, "value") else str(node.type)),
                    "cemaf.agent.id": node.ref_id or "",
                },
            )
            if self._tracer is not None
            else None
        )
        resolved_context = context
        resolved_context = resolved_context.set("_run_id", _correlation_id_var.get())
        resolved_inputs: dict[str, Any] = {}
        if node.input_mapping:
            resolved_inputs = resolve_node_input(node.input_mapping, context)
            resolved_context = resolved_context.set("_resolved_inputs", resolved_inputs)

        await self._emit_event(
            event_type=EventType.TASK_STARTED,
            payload={
                "node_id": str(node.id),
                "node_type": (node.type.value if hasattr(node.type, "value") else str(node.type)),
                "agent_id": node.ref_id or "",
                "inputs": resolved_inputs,
                "goal_text": _derive_goal_text_for_event(inputs=resolved_inputs),
            },
        )

        try:
            try:
                with track_runtime_usage(self._budget_guard) as usage:
                    result = await asyncio.wait_for(
                        self._node_executor.execute_node(node, resolved_context),
                        timeout=self._node_timeout,
                    )
            except TimeoutError:
                result = NodeResult(
                    node_id=node.id,
                    success=False,
                    error=f"Node timed out after {self._node_timeout}s",
                )

            self._record_budget_usage(result=result, accounted=usage)
            result = await self._moderate_result(result=result, context=context)
            if result.success:
                result = await self._ingest_accepted_result(
                    result=result,
                    run_id=RunID(_correlation_id_var.get()),
                )
            new_context = self._apply_node_output(node, result, context)
            if node_span is not None:
                metadata = result.metadata or {}
                node_span.set_attribute("cemaf.node.success", result.success)
                node_span.set_attribute("cemaf.node.duration_ms", result.duration_ms)
                node_span.set_attribute(
                    "cemaf.cost.usd",
                    metadata.get("cost_estimate_usd", metadata.get("cost_usd", 0.0)),
                )
                node_span.set_attribute(
                    "cemaf.tokens.total",
                    metadata.get("tokens_total", metadata.get("tokens_used", 0)),
                )
                node_span.set_attribute(
                    "cemaf.recovery.attempts",
                    metadata.get("recovery_attempts", 0),
                )
                if result.error:
                    node_span.add_event("cemaf.node.failure", {"error": result.error})
                    node_span.set_status("ERROR", result.error)
                else:
                    node_span.set_status("OK")
            return result, new_context
        except Exception as exc:
            if node_span is not None:
                node_span.add_event(
                    "cemaf.node.exception",
                    {"error": str(exc), "error_type": type(exc).__name__},
                )
                node_span.set_status("ERROR", str(exc))
            raise
        finally:
            if node_span is not None:
                node_span.end()

    def _record_budget_usage(self, *, result: NodeResult, accounted: RuntimeUsage | None = None) -> None:
        """Record per-node cost against BudgetGuard, NaN-safe.

        Failed-but-billed calls count — the runaway-spend scenario the guard
        exists for is exactly the agent that burns tokens then fails.
        """
        if self._budget_guard is None:
            return
        meta = result.metadata or {}
        try:
            cost = float(meta.get("cost_estimate_usd", meta.get("cost_usd", 0.0)) or 0.0)
            tokens = int(meta.get("tokens_total", meta.get("tokens_used", 0)) or 0)
        except (TypeError, ValueError):
            cost, tokens = 0.0, 0
        import math

        if math.isnan(cost) or math.isinf(cost):
            cost = 0.0
        if accounted is not None:
            cost = max(0.0, cost - accounted.cost_usd)
            tokens = max(0, tokens - accounted.tokens)
        if cost > 0 or tokens > 0:
            self._budget_guard.record_usage(cost_usd=cost, tokens=tokens)

    async def _try_heal(
        self,
        *,
        node: Node,
        result: NodeResult,
        context: Context,
        heal: _HealState,
    ) -> Context | None:
        """Attempt autonomous healing; return a new context iff progress was made.

        Returns None when:
        - no heal manager configured
        - heal attempt budget exhausted (heal.exhausted becomes True)
        - heal.heal() itself failed
        - heal returned but didn't change the context state (dead-end)
        - we already tried healing this same (state, error) pair
        """
        if self._auto_heal_manager is None:
            return None

        if heal.count >= heal.max_attempts:
            logger.warning(
                "Maximum healing attempts exceeded for node, giving up",
                node_id=str(node.id),
                max_heal_attempts=heal.max_attempts,
                heal_count=heal.count,
            )
            heal.exhausted = True
            return None

        from cemaf.core.result import Result

        error_res: Result[None] = Result.fail(result.error or "Node failed", metadata=result.metadata)
        history_before = context.get_timeline()
        context_hash_before = context.state_hash()
        heal_result = self._auto_heal_manager.heal(error_res, context)
        if not heal_result.success:
            return None

        # Count every heal ATTEMPT even if it doesn't land.
        heal.count += 1
        heal_key = f"{context_hash_before}:{result.error}"

        if heal_key in heal.attempted_keys:
            logger.warning(
                "Auto-heal already attempted for this state, giving up to prevent loop",
                node_id=str(node.id),
                state_hash=context_hash_before,
            )
            return None
        if heal_result.data is None:
            return None
        if heal_result.data.state_hash() == context_hash_before:
            logger.warning(
                "Healing succeeded but didn't change context state, not retrying",
                node_id=str(node.id),
                state_hash=context_hash_before,
            )
            return None

        # Healing succeeded AND changed context — the retry has a chance now.
        heal.attempted_keys.add(heal_key)
        logger.info(
            "Autonomous recovery successful for node",
            node_id=str(node.id),
            heal_count=heal.count,
        )
        if self._run_logger:
            history_after = heal_result.data.get_timeline()
            for patch in history_after[len(history_before) :]:
                self._run_logger.record_patch(patch)
        return heal_result.data

    async def run_parallel_nodes(
        self,
        nodes: tuple[Node, ...],
        context: Context,
    ) -> tuple[tuple[NodeResult, ...], Context]:
        """Execute multiple nodes in parallel with context merging."""
        handler_ctx = NodeHandlerContext(
            route_choices=_current_route_choices(),
            apply_output=self._apply_node_output,
            execute_with_retry=self._execute_with_retry,
            merge_strategy=self._merge_strategy,
            max_parallel=self._max_parallel,
            run_logger=self._run_logger,
            correlation_id=_correlation_id_var.get(),
            agent_directory=self._agent_directory,
            collision_policy=self._collision_policy,
            event_bus=self._event_bus,
        )
        return await _run_parallel_nodes(
            nodes=nodes,
            context=context,
            handler_ctx=handler_ctx,
        )
