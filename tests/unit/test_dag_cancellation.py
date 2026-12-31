"""Contract tests for CancellationToken integration in DAGExecutor."""

import asyncio
from pathlib import Path

import pytest

from cemaf.context.context import Context
from cemaf.core.execution import CancellationToken
from cemaf.events.bus import InMemoryEventBus
from cemaf.events.protocols import Event, EventType
from cemaf.observability.run_logger import FileRunLogger, InMemoryRunLogger
from cemaf.orchestration.dag import DAG, Edge, Node
from cemaf.orchestration.executor import DAGExecutor, NodeResult


class MockNodeExecutor:
    """Mock executor that tracks calls and optionally triggers cancellation."""

    def __init__(self, cancel_after: int = -1, token: CancellationToken | None = None) -> None:
        self.calls: list[str] = []
        self._cancel_after = cancel_after
        self._token = token

    async def execute_node(self, node: Node, context: Context) -> NodeResult:
        self.calls.append(str(node.id))
        if self._token and len(self.calls) >= self._cancel_after:
            self._token.cancel(reason="test cancellation")
        return NodeResult(node_id=node.id, success=True, output=f"result-{node.id}")


def _build_3_node_dag() -> DAG:
    """Build a simple A -> B -> C DAG."""
    dag = DAG(name="test-dag")
    dag = dag.add_node(node=Node.agent(id="a", name="A", agent_id="AgentA"))
    dag = dag.add_node(node=Node.agent(id="b", name="B", agent_id="AgentB"))
    dag = dag.add_node(node=Node.agent(id="c", name="C", agent_id="AgentC"))
    dag = dag.add_edge(edge=Edge(source="a", target="b"))
    dag = dag.add_edge(edge=Edge(source="b", target="c"))
    return dag


class TestDAGCancellation:
    """Contract: DAGExecutor must respect CancellationToken."""

    @pytest.mark.asyncio
    async def test_run_accepts_cancellation_token(self) -> None:
        """run() must accept an optional cancellation_token parameter."""
        executor_mock = MockNodeExecutor()
        dag_executor = DAGExecutor(node_executor=executor_mock)
        dag = _build_3_node_dag()

        token = CancellationToken()
        result = await dag_executor.run(
            dag=dag,
            initial_context=Context(),
            cancellation_token=token,
        )
        assert result.status.value == "completed"
        assert len(executor_mock.calls) == 3

    @pytest.mark.asyncio
    async def test_cancelled_token_stops_execution(self) -> None:
        """When token is cancelled mid-run, remaining nodes must not execute."""
        token = CancellationToken()
        executor_mock = MockNodeExecutor(cancel_after=1, token=token)
        dag_executor = DAGExecutor(node_executor=executor_mock)
        dag = _build_3_node_dag()

        result = await dag_executor.run(
            dag=dag,
            initial_context=Context(),
            cancellation_token=token,
        )

        # Node A executed, then token was cancelled, so B and C should be skipped
        assert executor_mock.calls == ["a"]
        assert result.status.value == "failed"
        assert "cancell" in (result.error or "").lower()

    @pytest.mark.asyncio
    async def test_pre_cancelled_token_skips_all(self) -> None:
        """If token is already cancelled before run(), no nodes execute."""
        token = CancellationToken()
        token.cancel(reason="pre-cancelled")

        executor_mock = MockNodeExecutor()
        dag_executor = DAGExecutor(node_executor=executor_mock)
        dag = _build_3_node_dag()

        result = await dag_executor.run(
            dag=dag,
            initial_context=Context(),
            cancellation_token=token,
        )

        assert executor_mock.calls == []
        assert result.status.value == "failed"

    @pytest.mark.asyncio
    async def test_no_token_runs_normally(self) -> None:
        """Without a cancellation token, execution proceeds normally (backwards compatible)."""
        executor_mock = MockNodeExecutor()
        dag_executor = DAGExecutor(node_executor=executor_mock)
        dag = _build_3_node_dag()

        result = await dag_executor.run(dag=dag, initial_context=Context())
        assert result.status.value == "completed"
        assert len(executor_mock.calls) == 3


class _WaitsForever:
    """Node executor whose first node never returns, so the run can be cancelled mid-node."""

    def __init__(self, run_logger: InMemoryRunLogger | None = None) -> None:
        self.started = asyncio.Event()
        self._run_logger = run_logger
        self.claimed_success_while_running: bool | None = None

    async def execute_node(self, node: Node, context: Context) -> NodeResult:
        if self._run_logger is not None:
            self.claimed_success_while_running = self._run_logger.get_current_record().success
        self.started.set()
        await asyncio.Event().wait()
        return NodeResult(node_id=node.id, success=True)


class TestRunRecordIntegrity:
    """The run record must tell the truth when a run is cancelled or a subscriber fails."""

    @pytest.mark.asyncio
    async def test_a_task_cancelled_mid_node_leaves_a_failed_record_not_an_open_one(
        self, tmp_path: Path
    ) -> None:
        run_logger = FileRunLogger(root=tmp_path)
        node_executor = _WaitsForever()
        dag_executor = DAGExecutor(node_executor=node_executor, run_logger=run_logger)

        task = asyncio.create_task(dag_executor.run(dag=_build_3_node_dag(), initial_context=Context()))
        await node_executor.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        (record,) = run_logger.get_history()
        assert record.success is False
        assert record.completed_at is not None
        assert "cancelled or stopped" in record.error
        assert run_logger.get_current_record() is None

    @pytest.mark.asyncio
    async def test_a_record_of_a_run_in_progress_does_not_claim_success(self) -> None:
        run_logger = InMemoryRunLogger()
        node_executor = _WaitsForever(run_logger=run_logger)
        dag_executor = DAGExecutor(node_executor=node_executor, run_logger=run_logger)

        task = asyncio.create_task(dag_executor.run(dag=_build_3_node_dag(), initial_context=Context()))
        await node_executor.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert node_executor.claimed_success_while_running is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("event_type", [EventType.DAG_COMPLETED, EventType.TASK_COMPLETED])
    async def test_a_subscriber_that_raises_fails_the_run_and_the_record_agrees(
        self, event_type: EventType
    ) -> None:
        bus = InMemoryEventBus()
        run_logger = InMemoryRunLogger()

        def broken_subscriber(event: Event) -> None:
            raise RuntimeError("audit sink offline")

        bus.subscribe(event_type, broken_subscriber)
        dag_executor = DAGExecutor(node_executor=MockNodeExecutor(), run_logger=run_logger, event_bus=bus)

        result = await dag_executor.run(dag=_build_3_node_dag(), initial_context=Context())

        assert result.status.value == "failed"
        assert "audit sink offline" in result.error
        (record,) = run_logger.get_history()
        assert record.success is False
        assert "audit sink offline" in record.error
        assert record.completed_at is not None
