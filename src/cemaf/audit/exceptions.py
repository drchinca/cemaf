"""Errors raised by the audit log when a record cannot be signed or stored truthfully."""

from __future__ import annotations


class UnsignablePayload(ValueError):
    """An audit entry holds a value that has no single JSON form, so it cannot be signed."""


class AuditEntryConflict(ValueError):
    """An audit entry with this id is already stored with different content."""


class MalformedAuditRow(ValueError):
    """A stored audit row cannot be read back as an audit entry, for example a damaged actor."""
