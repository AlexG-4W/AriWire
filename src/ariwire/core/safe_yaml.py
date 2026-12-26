"""Reading of untrusted text files: UTF-8, limited size, restricted YAML.

This is the only module that parses YAML. ruamel.yaml implements YAML 1.2 and must not be replaced
by PyYAML, which implements 1.1: a pin named NO (normally open) would become False and 010 would
become 8.
"""

import warnings
from collections.abc import Iterable

from ruamel.yaml import YAML
from ruamel.yaml.constructor import SafeConstructor
from ruamel.yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from ruamel.yaml.tokens import (
    AliasToken,
    BlockEndToken,
    BlockMappingStartToken,
    BlockSequenceStartToken,
    FlowMappingEndToken,
    FlowMappingStartToken,
    FlowSequenceEndToken,
    FlowSequenceStartToken,
    Token,
)

from ariwire.core.base import DataError

MAX_TEXT_BYTES = 500_000  # a connector with 1000 described pins takes 80 KB
MAX_TOKENS = 60_000  # such a connector takes 22 000; more would take seconds to parse
MAX_DEPTH = 20
MAX_MERGED = 10_000
MERGE = "tag:yaml.org,2002:merge"
_OPENING = (
    BlockMappingStartToken,
    BlockSequenceStartToken,
    FlowMappingStartToken,
    FlowSequenceStartToken,
)
_CLOSING = (BlockEndToken, FlowMappingEndToken, FlowSequenceEndToken)


def decode_text(data: bytes, source: str) -> str:
    """Decode a text file; ``source`` names it in error messages."""
    if len(data) > MAX_TEXT_BYTES:
        raise DataError(f"{source}: the file is too large")
    try:
        return data.decode("utf-8-sig")  # Windows editors may add a BOM
    except UnicodeDecodeError as exc:
        raise DataError(f"{source}: not UTF-8 text") from exc


def load_yaml(text: str, source: str) -> object:
    """Parse YAML to dictionaries, lists and scalars; aliases are rejected."""
    return _load(text, source, aliases=False)


def load_yaml_texts(text: str, source: str) -> object:
    """Parse YAML of other programs: aliases are allowed, and scalars stay strings.

    ``+5`` and ``010`` are strings here, not the numbers 5 and 10. The same object can occur in many
    places, so recursive traversal of nested lists must be limited.
    """
    return _load(text, source, aliases=True)


def _load(text: str, source: str, *, aliases: bool) -> object:
    try:
        # pure=True selects the same parser whether or not the C extension is installed.
        _check_tokens(YAML(typ="safe", pure=True).scan(text), aliases=aliases)
        parser = YAML(typ="safe", pure=True)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # duplicate anchors are irrelevant for the user
            if aliases:
                _check_merges(YAML(typ="safe", pure=True).compose(text))
                parser.Constructor = _TextConstructor
            data: object = parser.load(text)
    except _NotSupportedError as exc:
        raise DataError(f"{source}: {exc}") from None
    except Exception as exc:  # not only YAMLError: a date such as 2024-13-45 raises ValueError
        raise DataError(f"{source}: {exc}") from exc
    return data


class _TextConstructor(SafeConstructor):
    """Keeps numbers, dates and booleans as strings.

    A mapping may have several ``<<`` keys, as YAML 1.1 parsers allow; the last one wins.
    """

    def flatten_mapping(self, node: MappingNode) -> None:
        """Merge several ``<<`` keys into one with a list, in which the first entry wins."""
        merges = [(key, value) for key, value in node.value if key.tag == MERGE]
        if len(merges) > 1:
            parts = [
                part
                for _, value in reversed(merges)
                for part in (value.value if isinstance(value, SequenceNode) else [value])
            ]
            key, first = merges[0]
            joined = SequenceNode("tag:yaml.org,2002:seq", parts, first.start_mark, first.end_mark)
            others = [(key, value) for key, value in node.value if key.tag != MERGE]
            node.value = [(key, joined), *others]
        super().flatten_mapping(node)


def _as_written(constructor: SafeConstructor, node: ScalarNode) -> str:
    return str(constructor.construct_scalar(node))


for _kind in ("int", "float", "bool", "timestamp"):
    _TextConstructor.add_constructor(f"tag:yaml.org,2002:{_kind}", _as_written)


class _NotSupportedError(Exception):
    """Valid YAML that could exhaust memory or time."""


def _check_tokens(tokens: Iterable[Token], *, aliases: bool) -> None:
    depth = 0
    for count, token in enumerate(tokens):
        if count > MAX_TOKENS:
            raise _NotSupportedError("the file has too many values")
        if isinstance(token, AliasToken) and not aliases:
            raise _NotSupportedError("YAML aliases (*name) are not supported")
        # The parsing time grows with the nesting depth.
        depth += isinstance(token, _OPENING) - isinstance(token, _CLOSING)
        if depth > MAX_DEPTH:
            raise _NotSupportedError("nested too deeply")


def _check_merges(root: Node | None) -> None:
    """Reject nested ``<<: [*a, *a]``, which can expand to millions of values."""
    sizes: dict[int, int] = {}

    def size(node: Node) -> int:
        if id(node) in sizes:
            return sizes[id(node)]
        sizes[id(node)] = 1  # prevents endless recursion for a self-referencing alias
        total = 1
        if isinstance(node, SequenceNode):
            for item in node.value:
                size(item)
        elif isinstance(node, MappingNode):
            for key, value in node.value:
                own = size(value)
                if key.tag == MERGE:
                    parts = value.value if isinstance(value, SequenceNode) else [value]
                    own = sum(size(part) for part in parts)
                total += own if key.tag == MERGE else 1
        if total > MAX_MERGED:
            raise _NotSupportedError("the file has too many values")
        sizes[id(node)] = total
        return total

    if root is not None:
        size(root)
