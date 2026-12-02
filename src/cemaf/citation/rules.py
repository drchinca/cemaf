"""
Citation validation rules.

Provides rules for validating citations in content.
These rules implement the Rule protocol from the validation module.
"""

import ast
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, fields, is_dataclass
from typing import Any, cast

from cemaf.citation.registry import SourceRegistry
from cemaf.core.types import JSON
from cemaf.validation.protocols import (
    ValidationError,
    ValidationResult,
    ValidationWarning,
)

_CITATION_ID_REPR_RE = re.compile(r"(?<![a-z_])id=['\"]([^'\"]*)['\"]")
_SOURCE_ID_REPR_RE = re.compile(r"source_id=['\"]([^'\"]*)['\"]")

# The tag CEMAF's own synthesis prompts ask a model to cite with: `[SOURCE: <id>]`.
SOURCE_TAG_RE = re.compile(r"\[SOURCE:\s*([^\]]+)\]")
_SOURCE_TAG_CITATION_ID = "<source tag>"
NO_CITATIONS_FOUND = "NO_CITATIONS_FOUND"
UNINSPECTABLE_OUTPUT = "UNINSPECTABLE_OUTPUT"


class _Uninspectable(Exception):
    """A value could not be turned into data to look for citations in."""


def cited_source_ids_in_text(text: str) -> frozenset[str]:
    """Every source id cited in the text with a `[SOURCE: <id>]` tag."""
    return frozenset(match.strip() for match in SOURCE_TAG_RE.findall(text))


@dataclass(frozen=True)
class _CitationRef:
    citation_id: str
    source_id: object


def _looks_like_citation_mapping(data: Mapping[str, object]) -> bool:
    if "source_id" not in data:
        return False
    citation_keys = {
        "id",
        "source_type",
        "title",
        "url",
        "author",
        "date",
        "page",
        "section",
        "quote",
        "confidence",
        "retrieved_at",
        "agent_id",
        "node_id",
        "context_path",
        "provenance_link_id",
    }
    return any(key in data for key in citation_keys)


def _source_refs_from_string(data: str) -> list[_CitationRef]:
    source_ids = _SOURCE_ID_REPR_RE.findall(data)
    citation_ids = _CITATION_ID_REPR_RE.findall(data)
    refs: list[_CitationRef] = []
    for idx, source_id in enumerate(source_ids):
        citation_id = citation_ids[idx] if idx < len(citation_ids) else "<unknown>"
        refs.append(_CitationRef(citation_id=citation_id, source_id=source_id))
    refs.extend(
        _CitationRef(citation_id=_SOURCE_TAG_CITATION_ID, source_id=source_id)
        for source_id in sorted(cited_source_ids_in_text(data))
    )
    return refs


def _literal_payload_from_string(data: str) -> object | None:
    stripped = data.strip()
    if not stripped or stripped[0] not in "[{":
        return None

    try:
        return cast(object, json.loads(stripped))
    except json.JSONDecodeError:
        pass

    try:
        return cast(object, ast.literal_eval(stripped))
    except (MemoryError, RecursionError, SyntaxError, TypeError, ValueError):
        return None


class CitationRequiredRule:
    """
    Validate that content has citations.

    IMPORTANT: This rule always returns WARNINGS, never errors.
    Per design decision, missing citations should warn but not block.

    Implements the Rule protocol from validation module.
    """

    def __init__(
        self,
        min_citations: int = 1,
        name: str = "citation_required",
    ) -> None:
        """
        Initialize citation required rule.

        Args:
            min_citations: Minimum number of citations required.
            name: Rule name.
        """
        self._min_citations = min_citations
        self._name = name

    @property
    def name(self) -> str:
        """Unique identifier for this rule."""
        return self._name

    async def check(self, data: Any, context: JSON | None = None) -> ValidationResult:
        """
        Check that data has required citations.

        Accepts:
        - CitedFact: checks citation count
        - CitationRegistry: checks total citations
        - list[CitedFact]: checks each fact
        - dict with "citations" key

        Returns ValidationResult with warnings (never errors).

        Args:
            data: The data to validate.
            context: Optional context for validation.

        Returns:
            ValidationResult with warnings only (always passes).
        """
        # Import here to avoid circular imports
        from cemaf.citation.models import CitationRegistry, CitedFact

        warnings: list[ValidationWarning] = []

        if isinstance(data, CitedFact):
            if data.citation_count < self._min_citations:
                warnings.append(
                    ValidationWarning(
                        code="INSUFFICIENT_CITATIONS",
                        message=(
                            f"Fact has {data.citation_count} citations, minimum is {self._min_citations}"
                        ),
                        field="citations",
                        suggestion=(
                            f"Add at least {self._min_citations - data.citation_count} more citation(s)"
                        ),
                    )
                )

        elif isinstance(data, CitationRegistry):
            uncited = data.get_uncited_facts()
            if uncited:
                for fact in uncited:
                    fact_preview = fact[:50] + "..." if len(fact) > 50 else fact
                    warnings.append(
                        ValidationWarning(
                            code="UNCITED_FACT",
                            message=f"Fact lacks citation: {fact_preview}",
                            suggestion="Add citation for this fact",
                        )
                    )

        elif isinstance(data, list):
            for i, item in enumerate(data):
                if isinstance(item, CitedFact) and item.citation_count < self._min_citations:
                    warnings.append(
                        ValidationWarning(
                            code="INSUFFICIENT_CITATIONS",
                            message=f"Fact {i} has {item.citation_count} citations",
                            field=f"facts[{i}]",
                        )
                    )

        elif isinstance(data, dict) and "citations" in data:
            citations = data.get("citations", [])
            if len(citations) < self._min_citations:
                warnings.append(
                    ValidationWarning(
                        code="INSUFFICIENT_CITATIONS",
                        message=f"Content has {len(citations)} citations, minimum is {self._min_citations}",
                    )
                )

        # Always pass (warnings only, never blocks)
        return ValidationResult.success(warnings=tuple(warnings))


class CitationFormatRule:
    """
    Validate citation format and completeness.

    Checks that citations have required fields like title and URL.
    Implements the Rule protocol from validation module.
    """

    def __init__(
        self,
        require_url: bool = False,
        require_title: bool = True,
        name: str = "citation_format",
    ) -> None:
        """
        Initialize citation format rule.

        Args:
            require_url: Whether URL is required.
            require_title: Whether title is required.
            name: Rule name.
        """
        self._require_url = require_url
        self._require_title = require_title
        self._name = name

    @property
    def name(self) -> str:
        """Unique identifier for this rule."""
        return self._name

    async def check(self, data: Any, context: JSON | None = None) -> ValidationResult:
        """
        Validate citation format.

        Accepts Citation, list[Citation], or CitedFact.
        Returns warnings for format issues.

        Args:
            data: The data to validate.
            context: Optional context for validation.

        Returns:
            ValidationResult with warnings for format issues.
        """
        # Import here to avoid circular imports
        from cemaf.citation.models import Citation, CitedFact

        warnings: list[ValidationWarning] = []

        citations_to_check: list[Citation] = []

        if isinstance(data, Citation):
            citations_to_check = [data]
        elif isinstance(data, CitedFact):
            citations_to_check = list(data.citations)
        elif isinstance(data, (list, tuple)):
            citations_to_check = [c for c in data if isinstance(c, Citation)]
        elif isinstance(data, dict):
            raw_citations = data.get("citations", ())
            if isinstance(raw_citations, (list, tuple)):
                for raw in raw_citations:
                    if isinstance(raw, Citation):
                        citations_to_check.append(raw)
                    elif isinstance(raw, dict):
                        try:
                            citations_to_check.append(Citation.from_dict(raw))
                        except Exception:
                            warnings.append(
                                ValidationWarning(
                                    code="INVALID_CITATION_FORMAT",
                                    message="Citation payload could not be parsed",
                                    field="citations",
                                )
                            )

        for citation in citations_to_check:
            if self._require_title and not citation.title:
                warnings.append(
                    ValidationWarning(
                        code="MISSING_TITLE",
                        message=f"Citation {citation.id} is missing title",
                        field="title",
                    )
                )
            if self._require_url and not citation.url:
                warnings.append(
                    ValidationWarning(
                        code="MISSING_URL",
                        message=f"Citation {citation.id} is missing URL",
                        field="url",
                    )
                )
            if citation.confidence < 0 or citation.confidence > 1:
                warnings.append(
                    ValidationWarning(
                        code="INVALID_CONFIDENCE",
                        message=f"Citation {citation.id} has invalid confidence: {citation.confidence}",
                        field="confidence",
                    )
                )

        return ValidationResult.success(warnings=tuple(warnings))


class CitationMembershipRule:
    """
    Reject citations whose source_id is not a recognized source.

    Unlike CitationRequiredRule and CitationFormatRule, this rule BLOCKS —
    it returns errors, not warnings. A citation pointing at a fabricated
    source_id is not a formatting nit, it's a hallucinated citation.

    Implements the Rule protocol from the validation module.
    """

    def __init__(
        self,
        registry: SourceRegistry,
        name: str = "citation_membership",
    ) -> None:
        """
        Initialize the membership rule.

        Args:
            registry: SourceRegistry to check source_id membership against.
            name: Rule name.
        """
        self._registry = registry
        self._name = name

    @property
    def name(self) -> str:
        """Unique identifier for this rule."""
        return self._name

    async def check(self, data: Any, context: JSON | None = None) -> ValidationResult:
        """
        Check that every cited source_id is known to the registry.

        Accepts:
        - Citation: checks its source_id
        - CitedFact: checks each citation's source_id
        - CitationRegistry: checks all registered citations
        - list/tuple/set: recursively checks nested citations
        - dict / JSON payloads: recursively checks citation-shaped mappings
        - Pydantic/dataclass payloads: recursively checks serialized fields
        - str: extracts source_id=... from dataclass-style reprs as a fallback

        Returns ValidationResult with errors (blocking) for unknown sources.

        Args:
            data: The data to validate.
            context: Optional context for validation.

        Returns:
            ValidationResult that fails when any source_id is unrecognized.
        """
        errors: list[ValidationError] = []
        try:
            citation_refs = self._collect_source_refs(data)
        except _Uninspectable as error:
            return ValidationResult.failure(
                errors=(
                    ValidationError(
                        code=UNINSPECTABLE_OUTPUT,
                        message=f"The output could not be inspected for citations: {error}",
                        field="output",
                        value=None,
                        suggestion="Return data the gate can read: text, a mapping, a list or a model",
                    ),
                )
            )
        for citation_ref in citation_refs:
            source_id = citation_ref.source_id
            if not isinstance(source_id, str) or not source_id or not self._registry.is_known(source_id):
                errors.append(
                    ValidationError(
                        code="UNKNOWN_SOURCE",
                        message=(f"Citation {citation_ref.citation_id} cites unknown source_id: {source_id}"),
                        field="source_id",
                        value=source_id,
                        suggestion="Cite a source_id present in the configured SourceRegistry",
                    )
                )

        if errors:
            return ValidationResult.failure(errors=tuple(errors))
        if not citation_refs:
            return ValidationResult.success(
                warnings=(
                    ValidationWarning(
                        code=NO_CITATIONS_FOUND,
                        message="No citations were found, so there was nothing to check",
                    ),
                )
            )
        return ValidationResult.success()

    def _collect_source_refs(self, data: Any, seen: set[int] | None = None) -> list[_CitationRef]:
        from cemaf.citation.models import Citation, CitationRegistry, CitedFact

        if seen is None:
            seen = set()

        if isinstance(data, Citation):
            return [_CitationRef(citation_id=data.id, source_id=data.source_id)]

        if isinstance(data, CitedFact):
            refs: list[_CitationRef] = []
            for citation in data.citations:
                refs.extend(self._collect_source_refs(citation, seen))
            return refs

        if isinstance(data, CitationRegistry):
            refs = []
            for citation in data.get_all_citations():
                refs.extend(self._collect_source_refs(citation, seen))
            return refs

        if isinstance(data, str):
            payload = _literal_payload_from_string(data)
            if payload is not None:
                return self._collect_source_refs(payload, seen)
            return _source_refs_from_string(data)

        if isinstance(data, Mapping):
            data_id = id(data)
            if data_id in seen:
                return []
            seen.add(data_id)

            refs = []
            if _looks_like_citation_mapping(data):
                refs.append(
                    _CitationRef(
                        citation_id=str(data.get("id", "<unknown>")),
                        source_id=data.get("source_id"),
                    )
                )
            for value in data.values():
                refs.extend(self._collect_source_refs(value, seen))
            return refs

        if isinstance(data, list | tuple | set | frozenset):
            data_id = id(data)
            if data_id in seen:
                return []
            seen.add(data_id)

            refs = []
            for item in data:
                refs.extend(self._collect_source_refs(item, seen))
            return refs

        model_dump = getattr(data, "model_dump", None)
        if callable(model_dump):
            data_id = id(data)
            if data_id in seen:
                return []
            seen.add(data_id)

            try:
                dumped = model_dump()
            except Exception as error:
                raise _Uninspectable(
                    f"{type(data).__name__}.model_dump() raised {type(error).__name__}"
                ) from error
            return self._collect_source_refs(dumped, seen)

        if is_dataclass(data) and not isinstance(data, type):
            data_id = id(data)
            if data_id in seen:
                return []
            seen.add(data_id)

            refs = []
            for field in fields(data):
                refs.extend(self._collect_source_refs(getattr(data, field.name), seen))
            return refs

        return []
