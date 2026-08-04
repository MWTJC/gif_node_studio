from pathlib import Path

from anime_gif_node_studio.nodes import NODE_DEFINITIONS, NodeCategory, PortType


def test_requested_node_catalog_is_complete_and_typed():
    kinds = {definition.kind for definition in NODE_DEFINITIONS}
    assert {"video_input", "image_sequence_input", "gif_input", "trim", "crop", "format",
            "brightness", "saturation", "hue", "color_balance", "ping_pong", "gif_export", "png_export"} <= kinds
    format_node = next(item for item in NODE_DEFINITIONS if item.kind == "format")
    assert format_node.category is NodeCategory.FORMAT
    assert format_node.inputs[0].type is PortType.MANIFEST
    assert format_node.outputs[0].type is PortType.SEQUENCE


def test_node_definition_defaults_are_independent():
    first = NODE_DEFINITIONS[0].default_params()
    second = NODE_DEFINITIONS[0].default_params()
    first["path"] = "changed"
    assert second["path"] == ""
