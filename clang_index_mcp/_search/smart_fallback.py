"""
Smart fallback suggestions for empty search results.

When MCP search tools return no results, this module analyzes the original pattern
to detect common LLM mistakes and generate actionable suggestions:
- Signature/prototype used as pattern instead of name
- Regex anchoring issues (fullmatch semantics)
- Qualified name with wrong namespace
- File name case mismatch

Design: Fallback cascade runs in priority order, first match wins.
Performance: Only called when results are empty. Uses O(1) index lookups, not full scans.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypeAlias, TypedDict
from typing_extensions import NotRequired

if TYPE_CHECKING:
    from .._symbols.symbol_index_store import SymbolIndexStore


class IndexEntry(Protocol):
    """Attributes of indexed symbols accessed by the fallback cascade."""

    name: str
    file: str
    line: int


IndexMap: TypeAlias = Mapping[str, Sequence[IndexEntry]]


class SymbolAlternative(TypedDict):
    """A candidate symbol suggested as an alternative match."""

    name: str
    qualified_name: str
    file: str
    line: int


class FileAlternative(TypedDict):
    """A corrected file_name suggestion."""

    suggested_file_name: str


Alternative: TypeAlias = SymbolAlternative | FileAlternative


class FallbackMetadata(TypedDict):
    """Metadata dict returned for EnhancedQueryResult."""

    reason: str
    searched_for: str
    hint: str
    suggested_pattern: NotRequired[str]
    alternatives: NotRequired[list[Alternative]]


@dataclass
class FallbackResult:
    """Structured result from smart fallback analysis."""

    reason: str  # e.g. "signature_detected", "regex_hint", "qualified_fallback"
    searched_for: str  # Original pattern
    hint: str  # Human-readable explanation
    alternatives: list[Alternative] = field(default_factory=lambda: [])  # Max 10
    suggested_pattern: str | None = None  # Corrected pattern to try

    def to_metadata(self) -> FallbackMetadata:
        """Convert to metadata dict for EnhancedQueryResult."""
        result: FallbackMetadata = {
            "reason": self.reason,
            "searched_for": self.searched_for,
            "hint": self.hint,
        }
        if self.suggested_pattern:
            result["suggested_pattern"] = self.suggested_pattern
        if self.alternatives:
            result["alternatives"] = self.alternatives[:10]
        return result


# Regex patterns that indicate a C++ signature/prototype, not a symbol name
_SIGNATURE_INDICATORS = [
    re.compile(r"\("),  # parentheses
    re.compile(r"\bvoid\b"),
    re.compile(r"\bbool\b"),
    re.compile(r"\bint\b"),
    re.compile(r"\bfloat\b"),
    re.compile(r"\bdouble\b"),
    re.compile(r"\bchar\b"),
    re.compile(r"\bconst\b"),
    re.compile(r"\bstruct\b\s"),  # "struct " as type prefix, not as search filter
    re.compile(r"\bclass\b\s"),  # "class " as type prefix
    re.compile(r"\bauto\b"),
    re.compile(r"\btypename\b"),
    re.compile(r"\bunsigned\b"),
    re.compile(r"\blong\b"),
    re.compile(r"\bshort\b"),
]

# Additional indicators: pattern has spaces + identifiers (looks like type + name)
PROTOTYPE_PATTERN = re.compile(r"^[a-zA-Z_][\w:]*\s+[a-zA-Z_][\w:]*\s*\(", re.ASCII)

# C++ identifier pattern
_IDENTIFIER_RE = re.compile(r"[a-zA-Z_]\w*(?:::[a-zA-Z_]\w*)*")


def looks_like_signature(pattern: str) -> bool:
    """Check if pattern looks like a C++ function signature rather than a name."""
    # Must have at least one space (type + name) or parentheses
    if "(" in pattern:
        return True
    # Check for type keyword indicators
    for indicator in _SIGNATURE_INDICATORS:
        if indicator.search(pattern):
            # Additional check: must have space-separated tokens (type + name)
            tokens = pattern.split()
            if len(tokens) >= 2:
                return True
    return False


def _extract_identifier_from_signature(pattern: str) -> str | None:
    """Extract the most likely function/class name from a signature-like pattern.

    Heuristic: the last identifier before '(' is usually the function name.
    For type-only patterns (e.g., "IConfig &"), extract identifiers.
    """
    if "(" in pattern:
        before_paren = pattern[: pattern.index("(")]
        # Find identifiers in the part before parentheses
        identifiers: list[str] = _IDENTIFIER_RE.findall(before_paren)
        if identifiers:
            # Last identifier before ( is usually the function name
            return str(identifiers[-1])
    # No parens — extract all identifiers, return the longest/most specific
    identifiers = _IDENTIFIER_RE.findall(pattern)
    if identifiers:
        # Filter out type keywords
        type_keywords = {
            "void",
            "bool",
            "int",
            "float",
            "double",
            "char",
            "const",
            "struct",
            "class",
            "auto",
            "typename",
            "unsigned",
            "long",
            "short",
            "static",
            "virtual",
            "inline",
            "extern",
            "volatile",
            "mutable",
            "explicit",
            "template",
        }
        non_keywords: list[str] = [i for i in identifiers if i.lower() not in type_keywords]
        if non_keywords:
            # Return the longest one (most specific)
            return str(max(non_keywords, key=len))
        # All keywords — return longest anyway
        return str(max(identifiers, key=len))
    return None


def _has_double_escapes(pattern: str) -> bool:
    """Check if pattern has double-escaped regex metacharacters."""
    return "\\\\" in pattern or "\\." in pattern and "\\.*" not in pattern


def _has_unnecessary_anchors(pattern: str) -> bool:
    """Check if pattern has ^ or $ anchors (redundant with fullmatch)."""
    # Ignore ^ inside character classes [^...]
    has_caret = "^" in pattern and not re.search(r"\[\^", pattern)
    has_dollar = pattern.endswith("$")
    return has_caret or has_dollar


def _strip_anchors(pattern: str) -> str:
    """Remove unnecessary ^ and $ anchors."""
    result = pattern
    result = result.removeprefix("^")
    result = result.removesuffix("$")
    return result


def _looks_like_short_regex(pattern: str) -> bool:
    """Check if pattern is a short regex that probably needs .* suffix.

    E.g., "I[A-Z]" only matches 2-char names. User probably wants "I[A-Z].*".
    """
    # Check if pattern has regex metacharacters but is very short when expanded
    try:
        # Estimate minimum match length by removing regex syntax
        stripped = re.sub(r"\[.*?\]", "X", pattern)  # Replace char classes
        stripped = re.sub(r"[.*+?{}()|\\^$]", "", stripped)  # Remove metacharacters
        return len(stripped) <= 3 and len(pattern) <= 10
    except Exception:
        return False


def _index_lookup_simple(index: IndexMap, name: str, max_results: int = 10) -> list[Alternative]:
    """Look up a simple name in an index, return formatted alternatives."""
    name_lower = name.lower()
    candidates = index.get(name, [])
    # Also try case-insensitive
    if not candidates:
        for key, infos in index.items():
            if key.lower() == name_lower:
                candidates = infos
                break
    results: list[Alternative] = []
    for info in candidates[:max_results]:
        results.append(
            {
                "name": info.name,
                "qualified_name": getattr(info, "qualified_name", info.name),
                "file": info.file,
                "line": info.line,
            }
        )
    return results


def _sample_regex_matches(
    index: IndexMap,
    pattern: str,
    max_sample: int = 200,
    max_results: int = 10,
) -> list[Alternative]:
    """Test a regex pattern against a sample of index entries.

    Returns matching alternatives. Bounded to max_sample entries for performance.
    """
    try:
        compiled = re.compile(pattern, re.IGNORECASE)
    except re.error:
        return []

    results: list[Alternative] = []
    checked = 0
    for infos in index.values():
        if checked >= max_sample:
            break
        for info in infos:
            checked += 1
            if checked >= max_sample:
                break
            qualified = getattr(info, "qualified_name", info.name)
            if compiled.fullmatch(qualified) or compiled.fullmatch(info.name):
                results.append(
                    {
                        "name": info.name,
                        "qualified_name": qualified,
                        "file": info.file,
                        "line": info.line,
                    }
                )
                if len(results) >= max_results:
                    return results
    return results


class SmartFallback:
    """Analyzes failed search patterns and generates smart suggestions.

    Called only when search results are empty. Runs a priority-ordered
    fallback cascade to detect common LLM mistakes and suggest corrections.
    """

    def analyze_empty_result(
        self,
        pattern: str,
        tool_name: str,
        class_index: IndexMap | None = None,
        function_index: IndexMap | None = None,
        file_index: IndexMap | None = None,
        file_name: str | None = None,
        namespace: str | None = None,
        class_name: str | None = None,
        symbol_store: "SymbolIndexStore | None" = None,
    ) -> FallbackResult | None:
        """Run fallback cascade and return first useful suggestion.

        Args:
            pattern: The original search pattern that returned no results
            tool_name: Which MCP tool was called
            class_index: Dict[simple_name, List[SymbolInfo]]
            function_index: Dict[simple_name, List[SymbolInfo]]
            file_index: Dict[file_path, List[SymbolInfo]] (for file suggestions)
            file_name: Original file_name filter (if any)
            namespace: Original namespace filter (if any)
            class_name: Original class_name filter (search_functions only)
            symbol_store: Optional SymbolIndexStore to source indexes from

        Returns:
            FallbackResult if a useful suggestion was generated, None otherwise.
        """
        if symbol_store is not None:
            class_index = symbol_store.class_index
            function_index = symbol_store.function_index
            file_index = symbol_store.file_index

        assert class_index is not None
        assert function_index is not None

        if not pattern:
            return None

        # Select the appropriate index for the tool
        if tool_name == "search_classes":
            primary_index = class_index
        elif tool_name == "search_functions":
            primary_index = function_index
        else:
            # search_symbols uses both — merge for lookup purposes
            primary_index = {**class_index, **function_index}

        # Cascade: try each detector in priority order
        result = self._detect_signature(pattern, primary_index, function_index)
        if result:
            return result

        result = self._detect_regex_issues(pattern, primary_index)
        if result:
            return result

        result = self._detect_qualified_fallback(pattern, primary_index)
        if result:
            return result

        if file_name and file_index:
            result = self._detect_file_case_mismatch(pattern, file_name, file_index, primary_index)
            if result:
                return result

        return None

    def _detect_signature(
        self,
        pattern: str,
        primary_index: IndexMap,
        function_index: IndexMap,
    ) -> FallbackResult | None:
        """Detect signature/prototype used as pattern instead of symbol name."""
        if not looks_like_signature(pattern):
            return None

        extracted = _extract_identifier_from_signature(pattern)
        if not extracted:
            return FallbackResult(
                reason="signature_detected",
                searched_for=pattern,
                hint=(
                    "Pattern looks like a C++ function signature or type expression, "
                    "not a symbol name. "
                    "Use just the function/class name as the pattern."
                ),
            )

        # Try to find the extracted name in the index
        alternatives = _index_lookup_simple(function_index, extracted)
        if not alternatives:
            alternatives = _index_lookup_simple(primary_index, extracted)

        return FallbackResult(
            reason="signature_detected",
            searched_for=pattern,
            hint=(
                f"Pattern looks like a C++ function signature, not a symbol name. "
                f"Use just the name '{extracted}' as the pattern."
            ),
            suggested_pattern=extracted,
            alternatives=alternatives,
        )

    def _detect_regex_issues(self, pattern: str, primary_index: IndexMap) -> FallbackResult | None:
        """Detect regex anchoring issues, double escapes, etc."""
        regex_chars = set(".*+?[]{}()|\\^$")
        if not any(c in pattern for c in regex_chars):
            return None

        result = self._check_double_escapes(pattern, primary_index)
        if result:
            return result

        result = self._check_unnecessary_anchors(pattern, primary_index)
        if result:
            return result

        result = self._check_short_regex(pattern, primary_index)
        if result:
            return result

        return self._check_generic_broadening(pattern, primary_index)

    def _check_double_escapes(self, pattern: str, primary_index: IndexMap) -> FallbackResult | None:
        """Check for double-escaped regex characters."""
        if not _has_double_escapes(pattern):
            return None

        fixed = pattern.replace("\\\\", "\\")
        alternatives = _sample_regex_matches(primary_index, fixed)
        if alternatives:
            return FallbackResult(
                reason="regex_hint",
                searched_for=pattern,
                hint=(
                    "Pattern appears to have double-escaped characters. "
                    "Regex patterns are passed directly — no extra escaping needed."
                ),
                suggested_pattern=fixed,
                alternatives=alternatives,
            )
        return None

    def _check_unnecessary_anchors(
        self, pattern: str, primary_index: IndexMap
    ) -> FallbackResult | None:
        """Check for unnecessary ^ and $ anchors in regex patterns."""
        if not _has_unnecessary_anchors(pattern):
            return None

        stripped = _strip_anchors(pattern)
        suggested = stripped
        if pattern.endswith("$") and not stripped.startswith(".*"):
            suggested = ".*" + stripped
        if pattern.startswith("^") and not stripped.endswith(".*"):
            suggested = suggested + ".*"

        alternatives = _sample_regex_matches(primary_index, suggested)
        if not alternatives:
            alternatives = _sample_regex_matches(primary_index, stripped)
            if alternatives:
                suggested = stripped

        if alternatives:
            return FallbackResult(
                reason="regex_hint",
                searched_for=pattern,
                hint=(
                    "Patterns use fullmatch (anchored at both ends), "
                    "so ^ and $ anchors are redundant. "
                    f"Try '{suggested}' instead."
                ),
                suggested_pattern=suggested,
                alternatives=alternatives,
            )
        return None

    def _check_short_regex(self, pattern: str, primary_index: IndexMap) -> FallbackResult | None:
        """Check for short regex patterns that may need broadening."""
        if not _looks_like_short_regex(pattern):
            return None

        broadened = pattern + ".*"
        alternatives = _sample_regex_matches(primary_index, broadened)
        if alternatives:
            return FallbackResult(
                reason="regex_hint",
                searched_for=pattern,
                hint=(
                    f"Patterns use fullmatch (anchored at both ends). "
                    f"'{pattern}' only matches very short names. "
                    f"Try '{broadened}' to match names starting with this pattern."
                ),
                suggested_pattern=broadened,
                alternatives=alternatives,
            )
        return None

    def _check_generic_broadening(
        self, pattern: str, primary_index: IndexMap
    ) -> FallbackResult | None:
        """Generic fallback: try broadening with .* prefix/suffix."""
        if pattern.startswith(".*"):
            return None

        broadened = ".*" + pattern
        if not broadened.endswith(".*"):
            broadened = broadened + ".*"

        alternatives = _sample_regex_matches(primary_index, broadened)
        if alternatives:
            return FallbackResult(
                reason="regex_hint",
                searched_for=pattern,
                hint=(
                    "Patterns use fullmatch (anchored at both ends). "
                    f"'{pattern}' requires an exact full match. "
                    f"Try '{broadened}' for partial matching."
                ),
                suggested_pattern=broadened,
                alternatives=alternatives,
            )
        return None

    def _detect_qualified_fallback(
        self, pattern: str, primary_index: IndexMap
    ) -> FallbackResult | None:
        """Detect wrong namespace in qualified name and suggest alternatives."""
        if "::" not in pattern:
            return None

        # Don't apply to regex patterns
        regex_chars = set(".*+?[]{}()|\\^$")
        if any(c in pattern for c in regex_chars):
            return None

        simple_name = pattern.split("::")[-1]
        if not simple_name:
            return None

        alternatives = _index_lookup_simple(primary_index, simple_name)
        if not alternatives:
            return None

        return FallbackResult(
            reason="qualified_fallback",
            searched_for=pattern,
            hint=(
                f"No match for '{pattern}'. "
                f"Found '{simple_name}' in {len(alternatives)} location(s). "
                f"Use the qualified_name from alternatives for exact match."
            ),
            suggested_pattern=simple_name,
            alternatives=alternatives,
        )

    def _detect_file_case_mismatch(
        self,
        pattern: str,
        file_name: str,
        file_index: IndexMap,
        primary_index: IndexMap,
    ) -> FallbackResult | None:
        """Detect file_name filter with wrong case."""
        file_name_lower = file_name.lower()
        matching_files: list[str] = []
        for indexed_file in file_index:
            indexed_basename = Path(indexed_file).name
            if indexed_basename.lower() == file_name_lower and indexed_basename != file_name:
                matching_files.append(indexed_basename)

        if not matching_files:
            return None

        correct_name = matching_files[0]
        return FallbackResult(
            reason="file_case_mismatch",
            searched_for=pattern,
            hint=(
                f"No file matching '{file_name}' (case-sensitive). "
                f"Did you mean '{correct_name}'? "
                f"Use file_name='{correct_name}' for exact match."
            ),
            suggested_pattern=pattern,
            alternatives=[{"suggested_file_name": f} for f in matching_files[:5]],
        )
