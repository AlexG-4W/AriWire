"""Preview of a library type: a connector as on the schematic, a cable as a table."""

from ariwire.core.drawing import Drawing
from ariwire.core.model import Connector, DrawingOptions, Harness, Node
from ariwire.core.parts import CableType, ConnectorType
from ariwire.core.units import number_text
from ariwire.render.schematic import build_schematic
from ariwire.render.tables import Table, below
from ariwire.render.texts import Words


def draw_part(part: ConnectorType | CableType, language: str = "en") -> Drawing:
    """Return a small drawing of a type."""
    if isinstance(part, ConnectorType):
        return build_schematic(
            Harness(
                name=part.part_number,
                connector_types=(part,),
                nodes=(Node(id="N1"),),
                connectors=(Connector(id="X", type=part.part_number, node="N1"),),
                drawing=DrawingOptions.model_validate({"look": 2, "language": language}),
            )
        )
    words = Words(language)
    rows = tuple(((), (core.id, core.color, number_text(core.area_mm2))) for core in part.cores)
    header = tuple(words(name) for name in ("core", "color", "area_mm2"))
    title = f"{part.part_number} · {words('shield')}" if part.shielded else part.part_number
    return below(Drawing(part.part_number, 60, 5, ()), [Table(title, header, rows)])
