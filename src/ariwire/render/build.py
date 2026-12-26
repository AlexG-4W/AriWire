"""Selection of the layout according to the drawing options of the project."""

from ariwire.core.drawing import Drawing
from ariwire.core.model import Harness
from ariwire.render import layout, schematic, topology_view
from ariwire.render.tables import with_tables


def build_drawing(harness: Harness) -> Drawing:
    """Draw a harness that has passed validation."""
    if harness.drawing.look == 1:
        return layout.build_drawing(harness)
    if harness.drawing.view == "topology":
        return with_tables(topology_view.build_topology(harness), harness)
    return with_tables(schematic.build_schematic(harness), harness)
