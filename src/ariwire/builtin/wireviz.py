"""Import of harnesses in the YAML format of WireViz.

Implemented from the public description of the format; contains no WireViz code or examples. Content
without an equivalent in the AriWire model is reported as an issue. Errors in the file itself raise
DataError with the name of the element.
"""

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from itertools import groupby, pairwise
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ariwire.core.base import DataError, describe_errors
from ariwire.core.colors import WIRE_COLORS, split_code
from ariwire.core.model import (
    Cable,
    ConductorRef,
    Connection,
    Connector,
    CoreRef,
    EndPoint,
    FreeEnd,
    Harness,
    Node,
    PinRef,
    PinSignal,
    Segment,
    ShieldRef,
    Wire,
    WireRef,
)
from ariwire.core.parts import CableType, ConnectorType, Core, Pin
from ariwire.core.safe_yaml import decode_text, load_yaml_texts
from ariwire.core.topology import Routes
from ariwire.core.units import MM_PER_UNIT, awg_to_mm2, parse_awg
from ariwire.core.validation import Issue, Severity
from ariwire.plugins.api import Registry

SHIELD = "s"
ARROW = re.compile(r"<?(-+|=+)>?")
RANGE = re.compile(r"(\d+)\s*-\s*(\d+)")
NUMBER_AND_UNIT = re.compile(r"(\d+(?:[.,]\d+)?)\s*(.*)")
MM2 = {"", "mm2", "mm²", "mm^2"}
MAX_COUNT = 5_000  # pins or wires per element
MAX_AWG = 60

# Slate (SL) of the North American telephone colour code is grey (GY) in IEC 60757.
COLORS = {code: code for code in WIRE_COLORS} | {"SL": "GY"}
# Colour sequences of DIN 47100, IEC 60757 and TIA-568.
COLOR_CODES = {
    "DIN": (
        "WH BN GN YE GY PK BU RD BK VT GYPK RDBU WHGN BNGN WHYE YEBN WHGY GYBN WHPK PKBN WHBU "
        "BNBU WHRD BNRD WHBK BNBK GYGN YEGY PKGN YEPK GNBU YEBU GNRD YERD GNBK YEBK GYBU PKBU "
        "GYRD PKRD GYBK PKBK BUBK RDBK"
    ),
    "IEC": "BN RD OG YE GN BU VT GY WH BK",
    "BW": "BK WH",
    "T568A": "WHGN GN WHOG BU WHBU OG WHBN BN",
    "T568B": "WHOG OG WHGN BU WHBU GN WHBN BN",
}

CONNECTOR_KEYS = {"type", "subtype", "pn", "mpn", "manufacturer", "pincount", "pins"}
CONNECTOR_KEYS |= {"pinlabels", "notes", "loops"}
CABLE_KEYS = {"category", "type", "gauge", "length", "shield", "wirecount", "colors"}
CABLE_KEYS |= {"color_code", "pn", "mpn", "manufacturer", "notes", "gauge_unit", "length_unit"}


class WireVizImporter:
    """Reads ``connectors``, ``cables`` and ``connections``."""

    id = "wireviz"
    title = "WireViz (.yml)"
    suffixes = (".yml", ".yaml")

    def load(self, path: Path) -> tuple[Harness, list[Issue]]:
        """Convert a file to a harness and a list of issues."""
        text = decode_text(path.read_bytes(), path.name)
        try:
            reader = _Reader(load_yaml_texts(text, path.name))
            return reader.harness(path.stem), reader.issues
        except _FormatError as exc:
            raise DataError(f"{path.name}: {exc}") from None
        except ValidationError as exc:
            raise DataError(f"{path.name}: {describe_errors(exc)}") from exc


class WireVizPlugin:
    """Registers the WireViz importer."""

    name = "WireViz"
    requires_api = ">=0.1,<0.2"

    def register(self, registry: Registry) -> None:
        """Register the importer; called once at program start."""
        registry.add_importer(WireVizImporter())


plugin = WireVizPlugin()


class _FormatError(Exception):
    """An error in the file; the file name is added by ``load``."""


_Neighbours = tuple[tuple[list[str], list[str]], dict[str, dict[str, None]]]


@dataclass(slots=True)
class _Cable:
    """A cable or a bundle of loose wires, with the ends of its cores from the connections."""

    colors: list[str]
    # Lookup of core numbers by number, by written colour and by label.
    names: list[dict[str, list[str]]]
    area_mm2: float | None
    length_mm: float | None
    is_bundle: bool
    shielded: bool
    type: str = ""
    part_numbers: list[str] = field(default_factory=list)
    # Left and right end of every core, in the order of the connections.
    ends: dict[str, list[PinRef | None]] = field(default_factory=dict)
    _neighbours: _Neighbours | None = None

    @property
    def neighbours(self) -> _Neighbours:
        """Return the connectors on each side and the directly connected pairs."""
        if self._neighbours is None:
            sides: tuple[dict[str, None], dict[str, None]] = ({}, {})
            partners: dict[str, dict[str, None]] = {}
            for ends in self.ends.values():
                for side, end in enumerate(ends):
                    other = ends[1 - side]
                    if end:
                        sides[side][end.connector] = None
                    if end and other:
                        partners.setdefault(end.connector, {})[other.connector] = None
            self._neighbours = (list(sides[0]), list(sides[1])), partners
        return self._neighbours


@dataclass(frozen=True, slots=True)
class _Column:
    """One element of a connection set with its values for every row."""

    cells: tuple[tuple[str, str], ...]  # element and its pin or core
    is_cable: bool = False
    is_arrow: bool = False


class _Reader:
    def __init__(self, data: object) -> None:
        self.issues: list[Issue] = []
        self.data = _mapping(data or {}, "the file")
        self.separator = "."
        self.connector_data: dict[str, dict[str, Any]] = {}
        self.cable_data: dict[str, dict[str, Any]] = {}
        self.made_from: dict[str, str] = {}  # element -> template it was created from
        self.unnamed: dict[str, int] = {}
        self.mentioned: set[str] = set()
        self.wire_names: set[str] = set()
        self.unknown_colors: set[str] = set()
        self.pins: dict[str, dict[str, list[str]]] = {}  # pin numbers by number and by label
        self.connector_types: dict[str, ConnectorType] = {}
        self.cable_types: dict[str, CableType] = {}
        self.connectors: dict[str, Connector] = {}
        self.cables: dict[str, _Cable] = {}
        self.used_templates: set[str] = set()
        self.wires: list[Wire] = []
        self.connections: list[Connection] = []
        self.notes: list[str] = []
        self.free_nodes: dict[str, None] = {}
        # connection id -> (cable, (start node, end node))
        self.cable_of: dict[str, tuple[str, tuple[str, str]]] = {}

    def warn(self, code: str, where: str, message: str) -> None:
        message = f"{where}: {message}"
        self.issues.append(Issue(Severity.WARNING, f"wireviz.{code}", where, message))

    def not_imported(self, where: str, names: list[str]) -> None:
        if names:
            self.warn("not-imported", where, f"{', '.join(names)}: not imported")

    # --- the whole file ----------------------------------------------------------------

    def harness(self, name: str) -> Harness:
        known = {"connectors", "cables", "connections", "metadata", "options", "templates"}
        self.not_imported("file", [key for key in self.data if key not in known])
        options = _mapping(self.data.get("options") or {}, "options")
        self.separator = _text(options.pop("template_separator", "."), "options") or "."
        self.not_imported("options", list(options))
        metadata = _mapping(self.data.get("metadata") or {}, "metadata")
        title = _text(metadata.pop("title", ""), "metadata: title") or name
        description = _text(metadata.pop("description", ""), "metadata: description")
        number = _text(metadata.pop("pn", ""), "metadata: pn")
        self.not_imported("metadata", list(metadata))

        self.connector_data = self.section("connectors")
        self.cable_data = self.section("cables")
        self.mentioned = self.names_in_connections()
        for both in self.connector_data.keys() & self.cable_data.keys():
            raise _FormatError(f"{both} is both a connector and a cable")
        for position, item in enumerate(_list(self.data.get("connections") or []), 1):
            self.connection_set(item, f"connection set {position}")
        for key in self.connector_data:
            if key not in self.used_templates:
                self.element(key, key)
        for key in self.cable_data:
            if key not in self.used_templates:
                self.element(key, key)

        segments = self.segments_and_connections()
        nodes = [*self.connectors, *self.free_nodes]
        harness = Harness(
            name=title,
            number=number,
            description=description,
            notes=tuple(self.notes),
            connector_types=tuple(self.connector_types.values()),
            cable_types=tuple(self.cable_types.values()),
            nodes=tuple(Node(id=node) for node in nodes),
            segments=tuple(segments),
            connectors=tuple(self.connectors.values()),
            cables=tuple(
                Cable(id=key, type=cable.type)
                for key, cable in self.cables.items()
                if not cable.is_bundle
            ),
            wires=tuple(self.wires),
            connections=tuple(self.connections),
        )
        return self.with_own_lengths(harness)

    def section(self, name: str) -> dict[str, dict[str, Any]]:
        items = _mapping(self.data.get(name) or {}, name)
        return {key: _mapping(value or {}, key) for key, value in items.items()}

    def names_in_connections(self) -> set[str]:
        """Return all strings in the connection sets that may be element names."""
        found: set[str] = set()
        for item in _list(self.data.get("connections") or []):
            for part in _list(item):
                for text in part if isinstance(part, dict) else _list(part):
                    if isinstance(text, str):
                        found |= {text, text.partition(self.separator)[2]}
        return found

    def defines(self, name: str) -> bool:
        return name in self.connector_data or name in self.cable_data

    # --- elements ----------------------------------------------------------------------

    def element(self, name: str, where: str) -> tuple[str, bool]:
        """Find or create the element named in a connection set; the flag is True for a cable."""
        template, instance = name, name
        if name not in self.made_from and not self.defines(name):
            template, dot, instance = name.partition(self.separator)
            if not dot or not self.defines(template):
                raise _FormatError(f"{where}: {name} is not defined")
            self.used_templates.add(template)
            instance = instance or self.next_name(template)
        if instance not in self.made_from:
            if template != instance and self.defines(instance):
                raise _FormatError(f"{where}: {name}: {instance} is already an element itself")
            self.made_from[instance] = template
            make = self.connector if template in self.connector_data else self.cable
            make(template, instance)
        elif name != instance and self.made_from[instance] != template:
            other = self.made_from[instance]
            raise _FormatError(f"{where}: {instance} is made both from {other} and {template}")
        return instance, instance in self.cables

    def next_name(self, template: str) -> str:
        """Return a name for an unnamed element that is not used anywhere in the file."""
        while True:
            number = self.unnamed.get(template, 0) + 1
            self.unnamed[template] = number
            name = f"{template}{number}"
            taken = name in self.mentioned or name in self.made_from or self.defines(name)
            if not taken:
                return name

    def connector(self, template: str, name: str) -> None:
        data = self.connector_data[template]
        pins = [_text(item, f"{template}: pins") for item in _list(data.get("pins") or [])]
        labels = [
            _text(item, f"{template}: pinlabels") for item in _list(data.get("pinlabels") or [])
        ]
        count = _whole(data.get("pincount"), f"{template}: pincount")
        colors = _list(data.get("pincolors") or [])
        count = count or len(pins) or len(labels) or len(colors) or 1
        size = f"{count} pins"
        if pins and len(pins) != count:
            self.warn(
                "not-imported",
                name,
                f"pincount is {count}, but {len(pins)} pins are described: only these are imported",
            )
            count = len(pins)
        pins = pins or [str(number) for number in range(1, count + 1)]
        labels += [""] * (count - len(labels))  # trailing pins may have no labels
        if not len(pins) == len(labels) == count:
            raise _FormatError(f"{template}: pincount, pins and pinlabels do not agree")
        if len(set(pins)) < count or "" in pins:
            raise _FormatError(f"{template}: a pin is repeated or has no number")
        kind = [_text(data.get(key), f"{template}: {key}") for key in ("type", "subtype")]
        number = self.part_number(data, template, [*kind, size] if any(kind) else [])
        part = ConnectorType(
            part_number=number,
            manufacturer=_text(data.get("manufacturer"), template),
            description=", ".join(filter(None, kind)),
            pins=tuple(
                Pin(number=pin, name=label) for pin, label in zip(pins, labels, strict=True)
            ),
        )
        known = self.connector_types.get(number)
        signals: tuple[PinSignal, ...] = ()
        if known is not None and _same_but_labels(known, part):
            # Same part with other labels: they are signals of this harness, not of the part.
            signals = tuple(
                PinSignal(pin=pin.number, name=label)
                for pin, label in zip(known.pins, labels, strict=True)
                if pin.name != label
            )
        else:
            number = self.register(self.connector_types, part, name)
        self.connectors[name] = Connector(id=name, type=number, node=name, signals=signals)
        places: dict[str, list[str]] = {pin: [pin] for pin in pins}
        for pin, label in zip(pins, labels, strict=True):
            if label and pin not in places.setdefault(label, []):
                places[label].append(pin)
        self.pins[name] = places
        self.leftovers(name, data, CONNECTOR_KEYS)
        for position, loop in enumerate(_list(data.get("loops") or []), 1):
            ends = [self.pin(name, _text(item, f"{name}: loops")) for item in _list(loop)]
            if len(ends) != len(("start", "end")):
                raise _FormatError(f"{name}: a loop joins two pins")
            wire = Wire(id=self.free_name(f"{name}-loop{position}"))
            if self.join(name, WireRef(wire=wire.id), ends[0], ends[1]):
                self.wires.append(wire)

    def cable(self, template: str, name: str) -> None:
        data = self.cable_data[template]
        is_bundle = _text(data.get("category"), template) == "bundle"
        shield = _text(data.get("shield"), f"{template}: shield").lower()
        written = self.written_colors(template, data)
        labels = [
            _text(item, f"{template}: wirelabels") for item in _list(data.get("wirelabels") or [])
        ]
        numbers = [str(number) for number in range(1, len(written) + 1)]
        cable = _Cable(
            colors=[self.color(template, code) for code in written],
            names=[{}, {}, {}],
            area_mm2=self.area(template, _with_unit(data, "gauge")),
            length_mm=self.length(template, _with_unit(data, "length")),
            is_bundle=is_bundle,
            shielded=shield not in {"", "false", "no", "off"},
        )
        for names, texts in zip(cable.names, (numbers, written, labels), strict=True):
            for number, text in zip(numbers, texts, strict=False):
                if text:
                    names.setdefault(text.upper(), []).append(number)
        if cable.shielded and shield not in {"true", "yes", "on"}:
            self.not_imported(name, ["the colour of the shield"])
        self.cables[name] = cable
        if is_bundle:
            self.bundle(template, name, cable)
        else:
            kind = _text(data.get("type"), f"{template}: type")
            part = CableType(
                part_number=self.part_number(data, template, [kind] if kind else []),
                manufacturer=_text(data.get("manufacturer"), template),
                description=kind,
                shielded=cable.shielded,
                cores=tuple(
                    Core(id=number, color=color, area_mm2=cable.area_mm2)
                    for number, color in zip(numbers, cable.colors, strict=True)
                ),
            )
            cable.type = self.register(self.cable_types, part, name)
        self.leftovers(name, data, CABLE_KEYS)

    def bundle(self, template: str, name: str, cable: _Cable) -> None:
        """Read the part numbers of loose wires, which a bundle has instead of a cable type."""
        data = self.cable_data[template]
        key = next((key for key in ("mpn", "pn", "type") if data.get(key)), "")
        cable.part_numbers = [_text(item, f"{template}: {key}") for item in _list(data.get(key))]
        if len(cable.part_numbers) not in (1, len(cable.colors)):
            raise _FormatError(f"{template}: one part number for every wire is expected")
        self.not_imported(
            name,
            [
                other
                for other in ("mpn", "pn", "type", "manufacturer")
                if data.get(other) and other != key
            ],
        )
        if cable.shielded:
            self.not_imported(name, ["the shield of a bundle"])
            cable.shielded = False

    def register[T: (ConnectorType, CableType)](
        self, types: dict[str, T], part: T, owner: str
    ) -> str:
        """Store a type; report a warning if one number is used for two different parts."""
        number = part.part_number
        if types.setdefault(number, part) == part:
            return number
        name = f"{number} ({owner})"
        self.warn("different-types", owner, f"{number} is described in two ways, here it is {name}")
        types[name] = part.model_copy(update={"part_number": name})
        return name

    def free_name(self, name: str) -> str:
        """Return a unique name for a wire or a segment."""
        while name in self.wire_names or name in self.cable_data or name in self.mentioned:
            name += "'"
        self.wire_names.add(name)
        return name

    def part_number(self, data: dict[str, Any], template: str, parts: list[str]) -> str:
        """Return the manufacturer's part number, else the internal one, else a description."""
        given = {key: _text(data.get(key), f"{template}: {key}") for key in ("mpn", "pn")}
        if given["mpn"] and given["pn"] and given["mpn"] != given["pn"]:
            self.not_imported(template, [f"pn {given['pn']}"])
        return given["mpn"] or given["pn"] or ", ".join(filter(None, parts)) or template

    def leftovers(self, name: str, data: dict[str, Any], known: set[str]) -> None:
        self.not_imported(name, [key for key in data if key not in known])
        if note := _text(data.get("notes"), f"{name}: notes"):
            self.notes.append(f"{name}: {note}")

    def written_colors(self, where: str, data: dict[str, Any]) -> list[str]:
        """Return the colour of every wire as written, or an empty string if it is unknown."""
        given = [_text(item, f"{where}: colors") for item in _list(data.get("colors") or [])]
        code = _text(data.get("color_code"), f"{where}: color_code").upper()
        count = _whole(data.get("wirecount"), f"{where}: wirecount")
        if code and not given:
            given = COLOR_CODES.get(code, "").split()
            if not given:
                self.warn("unknown-color", where, f"color_code {code} is not supported")
            elif not count:
                raise _FormatError(f"{where}: color_code needs wirecount")
        count = count or len(given)
        if not count:
            raise _FormatError(f"{where}: neither wirecount nor colors")
        return [given[number % len(given)] if given else "" for number in range(count)]

    def color(self, where: str, code: str) -> str:
        """Return the IEC 60757 code of a colour."""
        if not code or code in self.unknown_colors:
            return ""
        base, stripe = split_code(code)
        if base in COLORS and (not stripe or stripe in COLORS):
            return COLORS[base] + COLORS.get(stripe, "")
        self.unknown_colors.add(code)
        self.warn("unknown-color", where, f"colour {code} has no IEC 60757 code")
        return ""

    def area(self, where: str, value: object) -> float | None:
        text = _text(value, f"{where}: gauge")
        if not text:
            return None
        number, unit = _split(text)
        if number and unit.lower() in MM2:
            return number
        if (awg := parse_awg(text)) is not None and awg <= MAX_AWG:
            return float(f"{awg_to_mm2(awg):.3g}")
        self.warn("unknown-unit", where, f"gauge {text} is not understood")
        return None

    def length(self, where: str, value: object) -> float | None:
        text = _text(value, f"{where}: length")
        if not text:
            return None
        number, unit = _split(text)
        if number is None or (unit or "m").lower() not in MM_PER_UNIT:
            self.warn("unknown-unit", where, f"length {text} is not understood")
            return None
        return round(number * MM_PER_UNIT[(unit or "m").lower()], 3) or None

    # --- connections -------------------------------------------------------------------

    def connection_set(self, data: object, where: str) -> None:
        items = [self.entry(item, where) for item in _list(data)]
        size = max((len(entries) for _, entries in items), default=0)
        columns = [self.column(name, entries, size, where) for name, entries in items]
        if any(left.is_cable and right.is_cable for left, right in pairwise(columns)):
            raise _FormatError(f"{where}: two cables follow each other without a connector")
        for is_cable, group in groupby(columns, key=lambda column: column.is_cable):
            names = [
                ", ".join(dict.fromkeys(name for name, _ in column.cells))
                for column in group
                if column.cells
            ]
            if not is_cable and len(names) > 1:
                message = f"{' '.join(names)}: joined without a cable, not imported"
                self.warn("not-imported", where, message)
        for row in range(size):
            for position, column in enumerate(columns):
                if column.is_cable:
                    sides = [
                        self.end(columns[other], row) if 0 <= other < len(columns) else None
                        for other in (position - 1, position + 1)
                    ]
                    self.core_ends(*column.cells[row], sides, where)

    def entry(self, item: object, where: str) -> tuple[str, list[object]]:
        """Return the element name, if pins or wires are given for it, and one entry per row."""
        if not isinstance(item, dict):
            return "", _list(item)
        if len(item) != 1:
            raise _FormatError(f"{where}: one element is expected instead of {len(item)}")
        key, value = next(iter(item.items()))
        name, is_cable = self.element(_text(key, where), where)
        own = self.cables[name].names if is_cable else [self.pins[name]]
        return name, _expanded(value, {text for names in own for text in names})

    def column(self, name: str, entries: list[object], size: int, where: str) -> _Column:
        if len(entries) not in (1, size):
            raise _FormatError(f"{where}: an element has {len(entries)} entries, another {size}")
        if name:
            is_cable = name in self.cables
            find = self.core if is_cable else self.pin_number
            cells = [(name, find(name, _text(entry, where))) for entry in entries]
            return _Column(tuple(cells * (size if len(cells) == 1 else 1)), is_cable)
        texts = [_text(entry, where) for entry in entries]
        if all(ARROW.fullmatch(text) for text in texts):
            return _Column(tuple((text, "") for text in texts), is_arrow=True)
        # "F1." without a name after the separator creates a new element for every row.
        texts *= size if len(texts) == 1 else 1
        elements = [self.element(text, where) for text in texts]
        if any(is_cable for _, is_cable in elements):
            raise _FormatError(f"{where}: tell which wires of {texts[0]} are used")
        # Ambiguous pins are an error only if a cable uses one of them.
        single = {name: next(iter(self.pins[name].values()))[0] for name, _ in elements}
        several = {name for name in single if len(self.types_pins(name)) > 1}
        return _Column(
            tuple((name, "" if name in several else single[name]) for name, _ in elements)
        )

    def end(self, column: _Column, row: int) -> PinRef | None:
        if column.is_arrow or column.is_cable:
            return None
        name, pin = column.cells[row]
        if not pin:
            count = len(self.types_pins(name))
            raise _FormatError(f"{name} has {count} pins, tell which one is used")
        return PinRef(connector=name, pin=pin)

    def core_ends(self, name: str, core: str, sides: list[PinRef | None], where: str) -> None:
        """Store the ends; one set may define the left end of a wire and another the right end."""
        known = self.cables[name].ends.setdefault(core, [None, None])
        for side, end in enumerate(sides):
            if end is None or end == known[side]:
                continue
            if known[side] is None:
                known[side] = end
            else:
                message = (
                    f"{name}:{core} already has an end on this side, {end.connector}.{end.pin}"
                )
                self.warn("not-imported", where, f"{message}: not imported")

    def types_pins(self, name: str) -> tuple[Pin, ...]:
        return self.connector_types[self.connectors[name].type].pins

    def pin(self, name: str, text: str) -> PinRef:
        return PinRef(connector=name, pin=self.pin_number(name, text))

    def pin_number(self, name: str, text: str) -> str:
        """Find a pin by number or label; an ambiguous text is an error."""
        return _single(self.pins[name].get(text, []), f"{name}: pin {text}")

    def core(self, name: str, text: str) -> str:
        """Find a core by number, colour or label."""
        cable = self.cables[name]
        if text == SHIELD:
            if not cable.shielded:
                raise _FormatError(f"{name} has no shield")
            return SHIELD
        found = [number for names in cable.names for number in names.get(text.upper(), [])]
        return _single(list(dict.fromkeys(found)), f"{name}: wire {text}")

    # --- topology ----------------------------------------------------------------------

    def join(self, name: str, conductor: ConductorRef, start: EndPoint, end: EndPoint) -> str:
        """Add a connection; return its id, or an empty string if it is invalid."""
        if isinstance(start, PinRef) and start == end:
            message = f"a wire starts and ends at {start.connector}.{start.pin}: not imported"
            self.warn("not-imported", name, message)
            return ""
        number = f"C{len(self.connections) + 1}"
        self.connections.append(Connection(id=number, conductor=conductor, start=start, end=end))
        return number

    def segments_and_connections(self) -> list[Segment]:
        """Create a segment for every cable and connections for its cores."""
        lengths: dict[tuple[str, str], tuple[str, float | None]] = {}
        used: set[str] = set()
        for name, cable in self.cables.items():
            conductors = self.conductors(name, cable)
            for core, (left, right) in cable.ends.items():
                pair = self.nodes_of(name, cable, left, right)
                start: EndPoint = left or FreeEnd(node=pair[0])
                end: EndPoint = right or FreeEnd(node=pair[1])
                connection = self.join(name, conductors[core], start, end)
                if not connection:
                    continue
                self.cable_of[connection] = (name, pair)
                key = (min(pair), max(pair))
                if pair[0] == pair[1]:
                    continue
                if key in lengths:
                    # Parallel cables share a segment, which gets the shorter length.
                    segment, length = lengths[key]
                    known = [value for value in (length, cable.length_mm) if value is not None]
                    lengths[key] = (segment, min(known, default=None))
                    continue
                segment, number = name, 1
                while segment in used or (segment != name and segment in self.cables):
                    number += 1
                    segment = f"{name}-{number}"
                used.add(segment)
                lengths[key] = (segment, cable.length_mm)
        return [
            Segment(id=name, start=start, end=end, length_mm=length)
            for (start, end), (name, length) in lengths.items()
        ]

    def nodes_of(
        self, name: str, cable: _Cable, left: PinRef | None, right: PinRef | None
    ) -> tuple[str, str]:
        """Return the nodes of both ends; a free end follows the other wires of the cable."""
        if left and right:
            return left.connector, right.connector
        near = left or right
        sides, partners = cable.neighbours
        others = sides[1 if left else 0]
        if near:  # another wire may be written in the opposite direction
            others = [*others[:2], *partners.get(near.connector, ())]
        free = (item for item in others if near is None or item != near.connector)
        far = next(free, None) or self.free_node(f"{name}-end")
        if near is None:
            return self.free_node(f"{name}-start"), far
        return (near.connector, far) if left else (far, near.connector)

    def free_node(self, name: str) -> str:
        while name in self.connectors:
            name += "'"
        self.free_nodes[name] = None
        return name

    def conductors(self, name: str, cable: _Cable) -> dict[str, ConductorRef]:
        """Return the conductor of every core; loose wires of a bundle are created here."""
        result: dict[str, ConductorRef] = {SHIELD: ShieldRef(shield=name)}
        for number, color in enumerate(cable.colors, 1):
            core = str(number)
            if not cable.is_bundle:
                result[core] = CoreRef(cable=name, core=core)
                continue
            wire = Wire(
                id=self.free_name(f"{name}-{number}"),
                color=color,
                area_mm2=cable.area_mm2,
                part_number=cable.part_numbers[(number - 1) % len(cable.part_numbers)],
            )
            self.wires.append(wire)
            result[core] = WireRef(wire=wire.id)
        return result

    def with_own_lengths(self, harness: Harness) -> Harness:
        """Correct connection lengths where a shorter route joins the same connectors."""
        found = Routes(harness)
        routes = {pair: found.length_mm(*pair) for _, pair in self.cable_of.values()}
        connections = []
        unknown: dict[tuple[str, str], None] = {}
        for connection in harness.connections:
            name, pair = self.cable_of.get(connection.id, ("", ("", "")))
            route = routes.get(pair)
            if name and route is not None:
                length = self.cables[name].length_mm
                if length is None:
                    what = "0 mm" if pair[0] == pair[1] else "the length of another way"
                    unknown[name, what] = None
                extra = max(0.0, round((length or 0.0) - route, 3))
                connection = connection.model_copy(update={"extra_length_mm": extra})  # noqa: PLW2901
            connections.append(connection)
        for name, what in unknown:
            self.warn("no-length", name, f"no length is given, {what} is used")
        return harness.model_copy(update={"connections": tuple(connections)})


def _same_but_labels(first: ConnectorType, second: ConnectorType) -> bool:
    """Return True if two types differ at most in the names of their pins."""
    if [pin.number for pin in first.pins] != [pin.number for pin in second.pins]:
        return False
    return first.model_copy(update={"pins": second.pins}) == second


def _mapping(value: object, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise _FormatError(f"{where}: names with values are expected")
    if any(not _text(key, where) for key in value):
        raise _FormatError(f"{where}: a name is empty")
    return {_text(key, where): item for key, item in value.items()}


def _list(value: object) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _text(value: object, where: str) -> str:
    """Return a scalar as one line of text; pin numbers become strings here."""
    if value is None:
        return ""
    if isinstance(value, dict | list | set):
        raise _FormatError(f"{where}: a plain value is expected")
    return " ".join(str(value).split())


def _whole(value: object, where: str) -> int:
    text = _text(value, where)
    if not text:
        return 0
    digits = text.isascii() and text.isdigit() and len(text) <= len(str(MAX_COUNT))
    if not digits or int(text) > MAX_COUNT:
        raise _FormatError(f"{where}: a whole number up to {MAX_COUNT} is expected")
    return int(text)


def _with_unit(data: dict[str, Any], key: str) -> object:
    """Return a value with its unit from a separate field, such as gauge_unit."""
    value, unit = data.get(key), data.get(f"{key}_unit")
    if isinstance(value, str) and isinstance(unit, str) and re.fullmatch(r"[\d.,\s]+", value):
        return f"{value} {unit}"
    return value


def _split(text: str) -> tuple[float | None, str]:
    """Split a number and its unit, e.g. ``0.25 mm2``."""
    found = NUMBER_AND_UNIT.fullmatch(text)
    return (float(found[1].replace(",", ".")), found[2]) if found else (None, "")


def _expanded(value: object, known: Collection[str]) -> list[Any]:
    """Expand ranges in a list: ``2-4`` gives 2, 3, 4 and ``4-2`` gives 4, 3, 2.

    ``known`` contains labels of the element: a pin labelled 2-4 is not a range.
    """
    result: list[Any] = []
    for item in _list(value):
        found = RANGE.fullmatch(item) if isinstance(item, str) else None
        if found is None or item in known or item.upper() in known:
            result.append(item)
            continue
        if any(len(number) > len(str(MAX_COUNT)) for number in found.groups()):
            raise _FormatError(f"{item}: the range is too long")
        first, last = int(found[1]), int(found[2])
        step = 1 if first <= last else -1
        result.extend(range(first, last + step, step))
    return result


def _single(found: list[str], what: str) -> str:
    if len(found) == 1:
        return found[0]
    raise _FormatError(f"{what} is not known" if not found else f"{what} is not unique")
