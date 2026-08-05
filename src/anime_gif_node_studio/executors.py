from __future__ import annotations

from typing import Any

from .backend import MediaBackend
from .nodes import NODE_CLASSES_BY_KIND


def execute_node(kind: str, inputs: list[Any], params: dict[str, Any], backend: MediaBackend) -> Any:
    """Compatibility adapter for callers that still persist or transmit a node kind."""
    try:
        node_class = NODE_CLASSES_BY_KIND[kind]
    except KeyError:
        raise KeyError(kind) from None
    return node_class.execute(inputs, params, backend)
