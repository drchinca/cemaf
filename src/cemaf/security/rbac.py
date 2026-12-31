"""
RBAC/ABAC enforcer for memory scope access control.

RBACEnforcer: role-based access control with optional ABAC attribute conditions.
MappingBasedRBACEnforcer: alias for RBACEnforcer (for compatibility).
RBACMemoryStore: decorator that enforces RBAC on any MemoryStore.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from cemaf.core.enums import MemoryScope
from cemaf.memory.base import MemoryItem, MemoryStore
from cemaf.security.mappings import MappingProvider, ScopeAccess

if TYPE_CHECKING:
    from cemaf.audit.protocols import AuditLog


# ---------------------------------------------------------------------------
# Role constants
# ---------------------------------------------------------------------------

ROLE_READER = "READER"
ROLE_WRITER = "WRITER"
ROLE_SCOPE_ADMIN = "SCOPE_ADMIN"
ROLE_SYSTEM = "SYSTEM"

_ITEM_LEVEL_ACTIONS: frozenset[str] = frozenset({"read", "write", "delete"})

_ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ROLE_READER: frozenset({"read"}),
    ROLE_WRITER: frozenset({"read", "write", "delete"}),
    ROLE_SCOPE_ADMIN: frozenset({"read", "write", "delete", "list", "admin"}),
    ROLE_SYSTEM: frozenset({"read", "write", "delete", "list", "admin", "bypass"}),
}


logger = logging.getLogger(__name__)


@runtime_checkable
class ScopeAuthorizer(Protocol):
    """Structural scope authorization contract, implemented by RBACEnforcer."""

    def can(
        self, principal_id: str, action: str, scope: MemoryScope, scope_path: str | None = None
    ) -> bool: ...


# ---------------------------------------------------------------------------
# Exception
# ---------------------------------------------------------------------------


class PermissionDeniedError(Exception):
    """Raised when a principal lacks permission for an action on a scope."""

    def __init__(
        self,
        principal_id: str,
        action: str,
        scope: str,
        reason: str = "",
    ) -> None:
        self.principal_id = principal_id
        self.action = action
        self.scope = scope
        self.reason = reason
        detail = f"Principal '{principal_id}' cannot '{action}' on scope '{scope}'"
        if reason:
            detail += f": {reason}"
        super().__init__(detail)


# ---------------------------------------------------------------------------
# RBACEnforcer
# ---------------------------------------------------------------------------


class RBACEnforcer:
    """
    Evaluate whether a principal may perform *action* on *scope*.

    Resolution order:
    1. SYSTEM role -> always permitted.
    2. Role-based permissions from ``_ROLE_PERMISSIONS``.
    3. Direct-access grants with optional scope-path prefix and ABAC checks.
    """

    def __init__(self, mapping_provider: MappingProvider) -> None:
        self._provider = mapping_provider

    def can(
        self,
        principal_id: str,
        action: str,
        scope: MemoryScope,
        scope_path: str | None = None,
    ) -> bool:
        """
        Return True if *principal_id* is allowed to perform *action* on *scope*.

        Args:
            principal_id: The identity being checked.
            action: One of ``"read"``, ``"write"``, ``"delete"``, ``"list"``,
                    ``"admin"``, ``"bypass"``.
            scope: The MemoryScope to check against.
            scope_path: Hierarchical scope path for path-prefix checks.
        """
        roles = self._provider.get_roles(principal_id)

        # SYSTEM bypasses every check
        if ROLE_SYSTEM in roles:
            return True

        # Role-level check
        for role in roles:
            perms = _ROLE_PERMISSIONS.get(role, frozenset())
            if action in perms:
                return True

        # Direct-access grants
        principal = self._provider.get_principal(principal_id)
        attributes: dict[str, Any] = principal.attributes if principal is not None else {}

        for grant in self._provider.get_direct_access(principal_id):
            if not self._grant_matches(grant, action, scope, scope_path, attributes):
                continue
            return True

        return False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _grant_matches(
        grant: ScopeAccess,
        action: str,
        scope: MemoryScope,
        scope_path: str | None,
        attributes: dict[str, Any],
    ) -> bool:
        """
        Return True if *grant* permits *action* on *scope* for the given
        principal attributes.

        Scope-path prefix semantics:
        - For item-level actions (``read``, ``write``, ``delete``), the
          item's ``scope_path`` must start with the grant prefix.
        - For ``list`` (and ``admin``/``bypass``), a grant with a
          ``scope_path_prefix`` permits access to the scope as a whole;
          results are post-filtered by ``list_by_scope`` in
          ``RBACMemoryStore``.
        """
        # Action check
        if action not in grant.actions:
            return False

        # Scope check (None grant scope = all scopes)
        if grant.scope is not None and grant.scope != scope:
            return False

        # Scope-path prefix check — only enforced for item-level actions
        if (
            grant.scope_path_prefix is not None
            and (action in _ITEM_LEVEL_ACTIONS or scope_path is not None)
            and (scope_path is None or not scope_path.startswith(grant.scope_path_prefix))
        ):
            return False

        # ABAC conditions
        for attr_key, expected in grant.abac_conditions.items():
            actual = attributes.get(attr_key)
            if actual != expected:
                return False

        return True


# Alias for explicit naming
MappingBasedRBACEnforcer = RBACEnforcer


# ---------------------------------------------------------------------------
# RBACMemoryStore — decorator
# ---------------------------------------------------------------------------


class RBACMemoryStore(MemoryStore):
    """
    MemoryStore decorator that enforces RBAC on every operation.

    Wraps *inner* and checks permissions via *enforcer* before delegating.
    Access denials are logged to *audit_log* (if provided) as ACCESS_DENIED
    AuditEntry records.

    ``cleanup_expired()`` is a system operation and skips RBAC checks.

    Redaction:
        If *inner* has a redaction hook, it is copied so that items read
        through this wrapper are also redacted.
    """

    def __init__(
        self,
        inner: MemoryStore,
        enforcer: RBACEnforcer,
        principal_id: str,
        audit_log: AuditLog | None = None,
    ) -> None:
        super().__init__()
        self._inner = inner
        self._enforcer = enforcer
        self._principal_id = principal_id
        self._audit_log = audit_log
        # Held so an audit write in flight is not garbage-collected and its failure is seen.
        self._recording: set[asyncio.Task[None]] = set()

        # Propagate inner store's redaction hook if present
        if inner._redaction_hook is not None:
            self.set_redaction_hook(inner._redaction_hook)

    # ------------------------------------------------------------------
    # MemoryStore ABC implementation
    # ------------------------------------------------------------------

    async def get(self, scope: MemoryScope, key: str) -> MemoryItem | None:
        item = await self._inner.get(scope, key)
        self._check("read", scope, key, item.scope_path if item is not None else None)
        return self._apply_redaction(item)

    async def set(self, item: MemoryItem) -> None:
        existing = await self._inner.get(item.scope, item.key)
        if existing is not None:
            self._check("write", existing.scope, existing.key, existing.scope_path)
        self._check("write", item.scope, item.key, item.scope_path)
        await self._inner.set(item)

    async def delete(self, scope: MemoryScope, key: str) -> bool:
        item = await self._inner.get(scope, key)
        self._check("delete", scope, key, item.scope_path if item is not None else None)
        return await self._inner.delete(scope, key)

    async def list_by_scope(self, scope: MemoryScope) -> tuple[MemoryItem, ...]:
        self._check("list", scope)

        items = await self._inner.list_by_scope(scope)

        # Apply redaction to every item
        redacted: list[MemoryItem] = []
        for item in items:
            if not self._enforcer.can(self._principal_id, "list", scope, item.scope_path):
                continue
            # A path-restricted grant cannot expose an unscoped item.
            if item.scope_path is None and not self._has_unscoped_list(scope):
                continue
            r = self._apply_redaction(item)
            if r is not None:
                redacted.append(r)

        return tuple(redacted)

    async def cleanup_expired(self) -> int:
        """Delegate cleanup to inner store — no RBAC check (system operation)."""
        return await self._inner.cleanup_expired()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _check(self, action: str, scope: MemoryScope, key: str = "", scope_path: str | None = None) -> None:
        """Raise PermissionDeniedError (and log to audit) if access is denied."""
        if not self._enforcer.can(self._principal_id, action, scope, scope_path):
            self._record_denial(action, scope, key)
            raise PermissionDeniedError(
                principal_id=self._principal_id,
                action=action,
                scope=scope.value,
            )

    def _denial_recorded(self, task: asyncio.Task[None]) -> None:
        """Drop the finished audit write, logging it if it failed."""
        self._recording.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error("Recording an access-denied audit entry failed: %s", error, exc_info=error)

    def _record_denial(self, action: str, scope: MemoryScope, key: str) -> None:
        """Append an ACCESS_DENIED audit entry (fire-and-forget, sync-safe)."""
        if self._audit_log is None:
            return

        # Import lazily to avoid potential circular at module parse time.
        from cemaf.audit.models import AuditEntry, AuditEntryType  # noqa: PLC0415

        entry = AuditEntry.create(
            type=AuditEntryType.ACCESS_DENIED,
            run_id="security",
            source=self._principal_id,
            payload={
                "action": action,
                "scope": scope.value,
                "key": key,
            },
        )

        # Schedule the coroutine if an event loop is running; otherwise
        # create a task so callers don't need to be async themselves.
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None and loop.is_running():
            task = loop.create_task(self._audit_log.append(entry))
            self._recording.add(task)
            task.add_done_callback(self._denial_recorded)
        else:
            # Best-effort synchronous path (tests without a running loop)
            import threading  # noqa: PLC0415

            def _run() -> None:
                try:
                    asyncio.run(self._audit_log.append(entry))  # type: ignore[union-attr]
                except Exception:
                    logger.exception("Recording an access-denied audit entry failed")

            t = threading.Thread(target=_run, daemon=True)
            t.start()
            t.join(timeout=2.0)

    def _has_unscoped_list(self, scope: MemoryScope) -> bool:
        """Check unrestricted list grants without widening a path-bound grant."""
        roles = self._enforcer._provider.get_roles(self._principal_id)
        if any("list" in _ROLE_PERMISSIONS.get(role, ()) for role in roles):
            return True
        principal = self._enforcer._provider.get_principal(self._principal_id)
        attributes = principal.attributes if principal is not None else {}
        for grant in self._enforcer._provider.get_direct_access(self._principal_id):
            if grant.scope_path_prefix is None and self._enforcer._grant_matches(
                grant, "list", scope, None, attributes
            ):
                return True
        return False
