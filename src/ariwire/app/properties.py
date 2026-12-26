"""The property panel, where the selected object is edited in place."""

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QFormLayout, QGroupBox, QLabel, QScrollArea, QVBoxLayout, QWidget

from ariwire import services
from ariwire.app.document import Change, Document
from ariwire.app.fields import (
    Choice,
    ChoiceEditor,
    Editor,
    FlagEditor,
    LinesEditor,
    TextEditor,
    parse_date,
    show_date,
)
from ariwire.app.grid import Grid
from ariwire.app.messages import say
from ariwire.app.pinout import Pinout
from ariwire.app.revisions import Revisions
from ariwire.app.selection import Selection
from ariwire.app.settings_dialog import extra_places, unit_word
from ariwire.core import assemble, edit
from ariwire.core.base import DataError
from ariwire.core.compare import differences, lost_contacts
from ariwire.core.cutting import DEFAULT_LABEL, check_label, cut_length_mm
from ariwire.core.diff import place_word
from ariwire.core.edit import Kind
from ariwire.core.index import HarnessIndex, label_of
from ariwire.core.model import (
    CableRef,
    ConnectorRef,
    CoreRef,
    Harness,
    PartPlace,
    PinRef,
    SegmentRef,
    SpliceRef,
    WireRef,
)
from ariwire.core.parts import AccessoryKind, Unit
from ariwire.core.pinout import change_type, lost_signals
from ariwire.core.tables import end_name
from ariwire.core.topology import NoRouteError
from ariwire.core.units import LengthUnit, number_text, parse_area, parse_length

SHOWN = {kind for kind in edit.KINDS if not kind.endswith("_types")}


@dataclass(slots=True)
class Row:
    """One value: its editor and the functions that read and write it in the harness."""

    name: str
    editor: Editor
    read: Callable[[Harness], object]
    write: Callable[[object], Change]
    message: QLabel
    prepare: Callable[[Harness], None] | None = None  # updates the choices


MOST_CHANGES = 3  # shown for a type that differs from the library


@dataclass(slots=True)
class Section:
    """A group of rows about one object, including read-only lines."""

    title: Callable[[], str]
    box: QGroupBox
    form: QFormLayout
    rows: list[Row] = field(default_factory=list)
    facts: list[tuple[QLabel, Callable[[Harness], str]]] = field(default_factory=list)
    tables: list[Callable[[Harness], None]] = field(default_factory=list)


class PropertyPanel(QScrollArea):
    """Shows the selected object, or the harness itself if nothing is selected."""

    told = Signal(str)  # text for the status bar

    def __init__(
        self,
        document: Document,
        selection: Selection,
        workspace: Callable[[], services.Workspace],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._document = document
        self._selection = selection
        self._workspace = workspace
        # Confirmation before data is lost: title, text, button label.
        self.confirm: Callable[[str, str, str], bool] = lambda *_: True
        self._unit = LengthUnit()
        self._kinds: tuple[Kind, ...] | None = None
        self._objects: list[_ObjectSection] = []
        self.sections: list[Section] = []
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def set_unit(self, unit: LengthUnit) -> None:
        """Show lengths in another unit; this rebuilds all fields."""
        self._unit = unit
        self._kinds = None
        self.refresh()

    # --- displayed values --------------------------------------------------------------

    def refresh(self) -> None:
        """Update the values; the fields are rebuilt only if the kind of object changes."""
        harness = self._document.harness
        objects = self._selected(harness)
        kinds = tuple(kind for kind, _ in objects)
        if kinds != self._kinds:
            self._kinds = kinds
            self._build(kinds)
        for part, (_, name) in zip(self._objects, objects, strict=True):
            part.name = name
        for section in self.sections:
            section.box.setTitle(section.title())
            for row in section.rows:
                if row.prepare is not None:
                    row.prepare(harness)
                row.editor.put(row.read(harness))
                self._tell(row, "")
            for label, fact in section.facts:
                label.setText(fact(harness))
            for table in section.tables:
                table(harness)

    def _selected(self, harness: Harness) -> tuple[tuple[Kind, str], ...]:
        """Return the objects shown for the current selection."""
        owner = self._selection.owner
        if len(owner) < len(("kind", "id")) or owner[0] not in SHOWN:
            return ()
        kind, name = owner[0], owner[1]
        if not any(edit.id_of(kind, item) == name for item in edit.items(harness, kind)):
            return ()
        objects: list[tuple[Kind, str]] = [(kind, name)]
        if kind == "connections":
            # On the drawing a wire and its connection are the same line.
            conductor = edit.get(harness, "connections", name).conductor
            if isinstance(conductor, WireRef):
                objects.append(("wires", conductor.wire))
        return tuple(objects)

    def grids(self) -> list[Grid]:
        """Return all tables of the current page."""
        return [grid for section in self.sections for grid in section.box.findChildren(Grid)]

    def finish(self) -> bool:
        """Commit all pending input; return False if a value is rejected."""
        done = [row.editor.finish() for section in self.sections for row in section.rows]
        done += [grid.finish() for grid in self.grids()]
        return all(done)

    def _build(self, kinds: tuple[Kind, ...]) -> None:
        # The old fields lose the focus here and must not change the harness, because this may run
        # inside another change. Pending input has already been committed.
        for section in self.sections:
            for row in section.rows:
                row.editor.blockSignals(True)
        for grid in self.grids():
            grid.drop_cell()
        old = self.takeWidget()
        if old is not None:
            old.hide()
            old.deleteLater()  # not deleted directly: this call may come from one of its fields
        page = QWidget(self)
        self._layout = QVBoxLayout(page)
        self.sections, self._objects = [], []
        makers: dict[Kind, tuple[str, Callable[[_ObjectSection], None]]] = {
            "connectors": (self.tr("Connector"), self._connector),
            "splices": (self.tr("Splice"), self._splice),
            "cables": (self.tr("Cable"), self._cable),
            "wires": (self.tr("Wire"), self._wire),
            "nodes": (self.tr("Node"), self._node),
            "segments": (self.tr("Segment"), self._segment),
            "connections": (self.tr("Connection"), self._connection),
            "accessories": (self.tr("Part"), self._accessory),
        }
        for kind in kinds:
            word, maker = makers[kind]
            part = _ObjectSection(self, kind, word)
            self._objects.append(part)
            part.identifier()
            maker(part)
        if not kinds:
            self._harness()
            self._drawing()
            self._cutting()
            self._changes()
        with_table = [section.box for section in self.sections if section.tables]
        for box in with_table:  # tables take the remaining height
            self._layout.setStretchFactor(box, 1)
        if not with_table:
            self._layout.addStretch()
        self.setWidget(page)

    def start_rename(self) -> None:
        """Move the focus to the name field."""
        self.start_edit("id")

    def start_edit(self, name: str) -> None:
        """Move the focus to a field, or to the name if the object has no such field."""
        rows = [row for section in self.sections for row in section.rows]
        editor = next((row.editor for row in rows if row.name == name), rows[0].editor)
        self.ensureWidgetVisible(editor)
        if isinstance(editor, TextEditor):
            editor.line.setFocus()
            editor.line.selectAll()

    # --- building blocks ---------------------------------------------------------------

    def section(self, title: Callable[[], str]) -> Section:
        """Add a group of rows."""
        box = QGroupBox(self)
        form = QFormLayout(box)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._layout.addWidget(box)
        section = Section(title, box, form)
        self.sections.append(section)
        return section

    def add(  # noqa: PLR0917 (one call describes one row)
        self,
        section: Section,
        title: str,
        name: str,
        editor: Editor,
        read: Callable[[Harness], object],
        write: Callable[[object], Change],
        prepare: Callable[[Harness], None] | None = None,
    ) -> None:
        """Add a row with space for an error message below the field."""
        message = QLabel(section.box)
        message.setObjectName("message")
        message.setWordWrap(True)
        message.hide()
        cell = QWidget(section.box)
        layout = QVBoxLayout(cell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(editor)
        layout.addWidget(message)
        cell.setFocusProxy(editor)
        label = QLabel(title, section.box)
        label.setBuddy(editor.focusProxy() or editor)
        editor.setAccessibleName(title)
        section.form.addRow(label, cell)
        row = Row(name, editor, read, write, message, prepare)
        section.rows.append(row)
        editor.edited.connect(lambda: self._apply(row, title))

    def fact(self, section: Section, title: str, text: Callable[[Harness], str]) -> None:
        """Add a read-only line."""
        label = QLabel(section.box)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        section.form.addRow(QLabel(title, section.box), label)
        section.facts.append((label, text))

    def _apply(self, row: Row, title: str) -> None:
        """Write a value to the harness, or show the error next to the field."""
        try:
            change = row.write(row.editor.take())
            text = self.tr("Change: {}").format(title)
            if not self._document.do(text, change):
                row.editor.put(row.read(self._document.harness))
                self._tell(row, "")
        except DataError as exc:
            text = say(_readable(str(exc), row.name))
            self._tell(row, text)
            self.told.emit(f"{title}: {text}")

    def _tell(self, row: Row, text: str) -> None:
        row.message.setText(f"⚠ {text}" if text else "")
        row.message.setVisible(bool(text))

    def rename(self, kind: Kind, old: str, new: str) -> Change:
        """Return the change that renames an object and keeps it selected."""

        def change(harness: Harness) -> Harness:
            renamed = edit.rename(harness, kind, old, new)
            owner = self._selection.owner
            if owner[:2] == (kind, old):
                self._selection.follow((kind, new, *owner[2:]))
            return renamed

        return change

    # --- the harness itself ------------------------------------------------------------

    def _harness(self) -> None:
        section = self.section(lambda: self.tr("Harness"))

        def line(title: str, name: str, editor: Editor | None = None) -> None:
            self.add(
                section,
                title,
                name,
                editor or TextEditor(),
                lambda harness: getattr(harness, name),
                lambda value: lambda harness: edit.change_harness(harness, **{name: value}),
            )

        line(self.tr("Name"), "name")
        line(self.tr("Number"), "number")
        line(self.tr("Revision"), "revision")
        line(self.tr("Description"), "description")
        line(self.tr("Customer"), "customer")
        line(self.tr("Drawn by"), "author")
        line(self.tr("Checked by"), "checked_by")
        line(self.tr("Date"), "date", TextEditor(None, parse_date, show_date))
        # Placed last: a long title would take the width of all other fields.
        line(self.tr("Notes"), "notes", LinesEditor(None, self.tr("One per line")))

    def _cutting(self) -> None:
        section = self.section(lambda: self.tr("For the workshop"))

        def slack(title: str, name: str, editor: Editor) -> None:
            self.add(
                section,
                title,
                name,
                editor,
                lambda harness: getattr(harness.slack, name),
                lambda value: lambda harness: edit.change_slack(harness, **{name: value}),
            )

        word = unit_word(self._unit.name)
        length = TextEditor(
            None,
            self._unit.parse_extra,
            lambda value: self._unit.text(value or None),
        )
        slack(self.tr("Extra for every wire, {}").format(word), "extra_mm", length)
        percent = TextEditor(
            None,
            lambda text: _number(text) if text.strip() else 0.0,
            lambda value: number_text(value or None),
        )
        slack(self.tr("Extra for every wire, %"), "percent", percent)
        place = ChoiceEditor()
        place.offer(extra_places())
        slack(self.tr("Extra of a connection is"), "extra_length_place", place)
        label = TextEditor(None, _label)
        label.line.setPlaceholderText(DEFAULT_LABEL)
        self.add(
            section,
            self.tr("Text of the labels"),
            "label_template",
            label,
            lambda harness: harness.label_template,
            lambda value: lambda harness: edit.change_harness(harness, label_template=value),
        )

    def _changes(self) -> None:
        section = self.section(lambda: self.tr("List of changes"))
        self.revisions = Revisions(self._document, section.box)
        section.form.addRow(self.revisions.grid)
        section.tables.append(self.revisions.refresh)

    def _drawing(self) -> None:
        section = self.section(lambda: self.tr("Drawing"))

        def line(
            title: str,
            name: str,
            editor: Editor,
            prepare: Callable[[Harness], None] | None = None,
        ) -> None:
            self.add(
                section,
                title,
                name,
                editor,
                lambda harness: getattr(harness.drawing, name),
                lambda value: lambda harness: edit.change_drawing(harness, **{name: value}),
                prepare,
            )

        look = ChoiceEditor()
        look.offer(((2, self.tr("New")), (1, self.tr("Old (look 1)"))))
        line(self.tr("Look"), "look", look)
        styles: list[Choice] = [("", self.tr("Without a sheet"))]
        styles += [
            (item.id, say(item.title)) for item in self._workspace().registry.styles.values()
        ]
        style = ChoiceEditor()
        style.offer(styles)
        line(self.tr("Style"), "style", style)
        sheet = ChoiceEditor()
        sheet.offer(
            [(None, self.tr("The smallest that fits"))]
            + [(name, name) for name in ("A4", "A3", "A2", "A1", "A0")]
        )
        line(self.tr("Sheet"), "sheet", sheet)
        language = ChoiceEditor()
        language.offer((("en", "English"), ("ru", "Русский")))
        line(self.tr("Language of the drawing"), "language", language)
        for name, text in (
            ("hide_unused_pins", self.tr("Hide contacts without wires")),
            ("pinout_table", self.tr("Table of contacts")),
            ("connection_table", self.tr("Table of connections")),
        ):
            line("", name, FlagEditor(text))

    # --- objects -----------------------------------------------------------------------

    def _connector(self, section: "_ObjectSection") -> None:
        def change(harness: Harness, number: str) -> Harness:
            if not self._may_change_type(harness, "connector_types", section.name, number):
                return harness
            changed = edit.change(harness, "connectors", section.name, type=number)
            if lost := lost_signals(changed, section.name):
                names = ", ".join(f"{section.name}.{item.pin}: {item.name}" for item in lost)
                self.told.emit(self.tr("These signals are removed: {}").format(names))
            return change_type(harness, section.name, number)

        section.text(self.tr("Label"), "label")
        section.choice(self.tr("Type"), "type", _types("connector_types"), change)
        section.choice(self.tr("Node"), "node", _nodes)

        def about(harness: Harness) -> str:
            connector = edit.get(harness, "connectors", section.name)
            part = _part_of(harness, "connector_types", connector.type)
            if part is None:
                return ""
            texts = (
                part.manufacturer,
                part.description,
                self.tr("contacts: {}").format(len(part.pins)),
            )
            return " · ".join(filter(None, texts))

        section.fact(self.tr("Part"), about)
        self._library_fact(section, "connector_types", "connectors")
        # The group box is the parent, so both are deleted together.
        self.pinout = Pinout(self._document, self._selection, section, section.section.box)
        section.table(self.pinout.grid, self.pinout.refresh)

    def _library_fact(self, section: "_ObjectSection", types: Kind, kind: Kind) -> None:
        """Add a line that shows how the type differs from the one in the library."""

        def text(harness: Harness) -> str:
            part = _part_of(harness, types, edit.get(harness, kind, section.name).type)
            found = services.find_part(self._workspace(), part) if part is not None else None
            changes = differences(part, found) if part is not None and found is not None else []
            lines = [say(change) for change in changes[:MOST_CHANGES]]
            if len(changes) > MOST_CHANGES:
                lines.append(self.tr("and {} more").format(len(changes) - MOST_CHANGES))
            if not lines:
                return self.tr("the same type") if found is not None else self.tr("no such type")
            return "\n".join(lines)

        section.fact(self.tr("In the library"), text)

    def _splice(self, section: "_ObjectSection") -> None:
        section.text(self.tr("Label"), "label")
        section.choice(self.tr("Node"), "node", _nodes)

        def joined(harness: Harness) -> str:
            index = HarnessIndex(harness)
            found = [label_of(item.conductor) for item in index.connections_of(section.name)]
            return ", ".join(found) or self.tr("nothing")

        section.fact(self.tr("Joins"), joined)

    def _may_change_type(self, harness: Harness, kind: Kind, name: str, number: str) -> bool:
        """Ask for confirmation if wires or accessories would lose their pin or core."""
        lost = lost_contacts(harness, edit.get(harness, kind, number), only=name)
        if not lost:
            return True
        title = self.tr("Change the type of {} to {}?").format(name, number)
        text = self.tr("These wires and parts lose their contact: {}").format(", ".join(lost))
        return self.confirm(title, text, self.tr("Change"))

    def _cable(self, section: "_ObjectSection") -> None:
        def change(harness: Harness, number: str) -> Harness:
            if not self._may_change_type(harness, "cable_types", section.name, number):
                return harness
            return edit.change(harness, "cables", section.name, type=number)

        section.choice(self.tr("Type"), "type", _types("cable_types"), change)

        def cores(harness: Harness) -> str:
            part = _part_of(harness, "cable_types", edit.get(harness, "cables", section.name).type)
            if part is None:
                return ""
            used = sum(
                isinstance(reference, CoreRef) and reference.cable == section.name
                for reference in assemble.users_of_conductors(harness)
            )
            return self.tr("{} of {} are used").format(used, len(part.cores))

        section.fact(self.tr("Cores"), cores)
        self._library_fact(section, "cable_types", "cables")

    def _wire(self, section: "_ObjectSection") -> None:
        section.text(self.tr("Colour code"), "color")
        section.text(
            self.tr("Area, mm² or AWG"),
            "area_mm2",
            TextEditor(None, parse_area, number_text),
        )
        section.text(
            self.tr("Outer diameter, mm"),
            "outer_diameter_mm",
            TextEditor(None, parse_length, number_text),
        )
        section.text(self.tr("Part number"), "part_number")

    def _node(self, section: "_ObjectSection") -> None:
        section.text(self.tr("Label"), "label")

        def here(harness: Harness) -> str:
            found = [item.id for item in harness.connectors if item.node == section.name]
            found += [item.id for item in harness.splices if item.node == section.name]
            return ", ".join(found) or self.tr("nothing")

        section.fact(self.tr("At this node"), here)

    def _segment(self, section: "_ObjectSection") -> None:
        section.choice(self.tr("From"), "start", _nodes)
        section.choice(self.tr("To"), "end", _nodes)
        section.text(
            self.tr("Length, {}").format(unit_word(self._unit.name)),
            "length_mm",
            TextEditor(None, self._unit.parse, self._unit.text),
        )

    def _connection(self, section: "_ObjectSection") -> None:
        free = self.tr("free")
        for title, field_name in ((self.tr("From"), "start"), (self.tr("To"), "end")):
            section.reference(
                title,
                field_name,
                lambda harness: assemble.all_ends(harness, free),
                lambda end: end_name(end, free),
                self.tr("contact"),
            )
        conductor = ChoiceEditor()

        def offer(harness: Harness) -> None:
            users = assemble.users_of_conductors(harness)
            choices: list[Choice] = []
            busy = []
            for text, reference in assemble.all_conductors(harness).items():
                user = users.get(reference)
                is_busy = user is not None and user != section.name
                used = self.tr("{} (used by {})").format(text, user)
                choices.append((reference, used if is_busy else text))
                if is_busy:
                    busy.append(reference)
            present = edit.get(harness, "connections", section.name).conductor
            if present not in [reference for reference, _ in choices]:
                choices.append((present, label_of(present)))  # missing in its type
            conductor.offer(choices, busy)

        section.field(self.tr("Conductor"), "conductor", conductor, offer)
        section.text(
            self.tr("Extra length, {}").format(unit_word(self._unit.name)),
            "extra_length_mm",
            TextEditor(
                None,
                self._unit.parse_extra,
                lambda value: self._unit.text(value or None),
            ),
        )

        def length(harness: Harness) -> str:
            index = HarnessIndex(harness)
            try:
                value = cut_length_mm(index, edit.get(harness, "connections", section.name))
            except (KeyError, NoRouteError):
                return "?"
            word = unit_word(self._unit.name)
            return "?" if value is None else f"{self._unit.text(value)} {word}"

        section.fact(self.tr("Cut length"), length)

    def _accessory(self, section: "_ObjectSection") -> None:
        kinds = ChoiceEditor()
        kinds.offer([(kind, text) for kind, text in part_kinds().items()])
        section.field(self.tr("Kind"), "kind", kinds)
        section.text(self.tr("Part number"), "part_number")
        section.text(self.tr("Manufacturer"), "manufacturer")
        section.text(self.tr("Description"), "description")
        section.text(self.tr("Quantity"), "quantity", TextEditor(None, _number, number_text))
        unit = ChoiceEditor()
        unit.offer(((Unit.PIECES, self.tr("pieces")), (Unit.MILLIMETRES, self.tr("mm"))))
        section.field(self.tr("Unit"), "unit", unit)
        section.reference(self.tr("Belongs to"), "target", _targets, _target_name, self.tr("place"))
        for title, field_name in (
            (self.tr("Wires from, mm²"), "area_min_mm2"),
            (self.tr("Wires up to, mm²"), "area_max_mm2"),
        ):
            section.text(title, field_name, TextEditor(None, parse_area, number_text))


class _ObjectSection:
    """Adds rows about one object of the harness; ``name`` follows renames."""

    def __init__(self, panel: PropertyPanel, kind: Kind, word: str) -> None:
        self.panel, self.kind = panel, kind
        self.name = ""
        self.section = panel.section(lambda: f"{word} {self.name}")

    def identifier(self) -> None:
        self.panel.add(
            self.section,
            QCoreApplication.translate("PropertyPanel", "Name"),
            edit.id_field(self.kind),
            TextEditor(),
            lambda _: self.name,
            lambda value: self.panel.rename(self.kind, self.name, str(value).strip()),
        )

    def field(
        self,
        title: str,
        name: str,
        editor: Editor,
        prepare: Callable[[Harness], None] | None = None,
        change: Callable[[Harness, Any], Harness] | None = None,
    ) -> None:
        def plain(harness: Harness, value: Any) -> Harness:
            return edit.change(harness, self.kind, self.name, **{name: value})

        self.panel.add(
            self.section,
            title,
            name,
            editor,
            lambda harness: getattr(edit.get(harness, self.kind, self.name), name),
            lambda value: lambda harness: (change or plain)(harness, value),
            prepare,
        )

    def text(self, title: str, name: str, editor: TextEditor | None = None) -> None:
        self.field(title, name, editor or TextEditor())

    def choice(
        self,
        title: str,
        name: str,
        choices: Callable[[Harness], list[Choice]],
        change: Callable[[Harness, Any], Harness] | None = None,
    ) -> None:
        editor = ChoiceEditor()
        self.field(title, name, editor, lambda harness: editor.offer(choices(harness)), change)

    def reference(
        self,
        title: str,
        name: str,
        choices: Callable[[Harness], dict[str, Any]],
        show: Callable[[Any], str],
        what: str,
    ) -> None:
        """Add a field that refers to another object by name."""
        known: dict[str, Any] = {}

        def name_of(value: Any) -> str:
            """Return the listed name, which is unique even if objects share a label."""
            return next((text for text, item in known.items() if item == value), show(value))

        editor = TextEditor(None, lambda text: assemble.pick(known, text, what), name_of)

        def prepare(harness: Harness) -> None:
            known.clear()
            known.update(choices(harness))
            editor.suggest([text for text in known if text])

        self.field(title, name, editor, prepare)

    def fact(self, title: str, text: Callable[[Harness], str]) -> None:
        self.panel.fact(self.section, title, text)

    def table(self, widget: QWidget, refresh: Callable[[Harness], None]) -> None:
        self.section.form.addRow(widget)
        self.section.tables.append(refresh)


def part_kinds() -> dict[AccessoryKind, str]:
    """Return the display names of the accessory kinds."""
    return {
        AccessoryKind.TERMINAL: QCoreApplication.translate("PartKinds", "Terminal"),
        AccessoryKind.SEAL: QCoreApplication.translate("PartKinds", "Seal"),
        AccessoryKind.BACKSHELL: QCoreApplication.translate("PartKinds", "Backshell"),
        AccessoryKind.CONDUIT: QCoreApplication.translate("PartKinds", "Conduit"),
        AccessoryKind.LABEL: QCoreApplication.translate("PartKinds", "Label for the cable"),
        AccessoryKind.TIE: QCoreApplication.translate("PartKinds", "Cable tie"),
        AccessoryKind.OTHER: QCoreApplication.translate("PartKinds", "Other"),
    }


def _nodes(harness: Harness) -> list[Choice]:
    return [(item.id, f"{item.id} {item.label}".rstrip()) for item in harness.nodes]


def _types(kind: Kind) -> Callable[[Harness], list[Choice]]:
    def choices(harness: Harness) -> list[Choice]:
        names = [edit.id_of(kind, item) for item in edit.items(harness, kind)]
        return [(name, name) for name in names]

    return choices


def _part_of(harness: Harness, kind: Kind, number: str) -> Any:
    return next((item for item in edit.items(harness, kind) if item.part_number == number), None)


def _targets(harness: Harness) -> dict[str, Any]:
    """Return all objects that an accessory can belong to; None stands for the whole harness."""
    found: dict[str, Any] = {"": None}
    places = [ConnectorRef(connector=item.id) for item in harness.connectors]
    splices = [SpliceRef(splice=item.id) for item in harness.splices]
    segments = [SegmentRef(segment=item.id) for item in harness.segments]
    cables = [CableRef(cable=item.id) for item in harness.cables]
    pins = [end for end in assemble.all_ends(harness).values() if isinstance(end, PinRef)]
    targets: list[PartPlace] = [*places, *splices, *segments, *cables, *pins]
    count = Counter(map(_target_name, targets))
    for target in targets:
        name = _target_name(target)
        found[name if count[name] == 1 else f"{name} ({say(place_word(target))})"] = target
    return found


def _target_name(target: PartPlace | None) -> str:
    match target:
        case PinRef():
            return end_name(target)
        case ConnectorRef():
            return target.connector
        case SegmentRef():
            return target.segment
        case SpliceRef():
            return target.splice
        case CableRef():
            return target.cable
    return ""


def _label(text: str) -> str:
    check_label(text)
    return text.strip()


def _number(text: str) -> float:
    try:
        return float(text.strip().replace(",", "."))
    except ValueError:
        raise DataError(f"{text.strip()} is not a number") from None


def _readable(text: str, name: str) -> str:
    """Remove the field name, because the message is shown directly below the field."""
    return text.removeprefix(f"{name}: ")
