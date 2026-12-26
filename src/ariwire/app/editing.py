"""Editing commands of the menus, the tables and the mouse.

Every method is one undoable step; the operations themselves are in ``core/assemble.py``.
"""

from collections.abc import Callable
from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtWidgets import QMenu

from ariwire.app.canvas import Drag, DrawingView, Grip
from ariwire.app.document import Change
from ariwire.app.messages import say
from ariwire.app.range_dialog import Pairs, RangeDialog
from ariwire.core import assemble
from ariwire.core.base import DataError
from ariwire.core.connections import end_of, free_conductors
from ariwire.core.drawing import Owner
from ariwire.core.edit import KINDS, Kind, id_of, items
from ariwire.core.model import FreeEnd, Harness, PinRef, SpliceRef, Wire
from ariwire.render.arrange import moved
from ariwire.render.schematic import places

if TYPE_CHECKING:
    from ariwire.app.main_window import MainWindow

MESSAGE_TIME = 10_000


class Editing(QObject):
    """Applies changes to the project of the main window."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window
        self.document = window.document
        self.selection = window.selection

    def do(self, text: str, change: Change) -> bool:
        """Apply a change; report a rejected one in the status bar."""
        self.window.finish_typing()  # a typed value becomes its own step before this one
        try:
            return self.document.do(text, change)
        except DataError as exc:
            self.window.statusBar().showMessage(say(str(exc)), MESSAGE_TIME)
            return False

    def build(self, text: str, step: Callable[[Harness], tuple[Harness, str]], kind: Kind) -> str:
        """Add an object as one step and select it; return its id, or an empty string on failure."""
        made = ""

        def change(harness: Harness) -> Harness:
            nonlocal made
            harness, made = step(harness)
            self.selection.follow((kind, made))
            return harness

        before = self.selection.owner
        if not self.do(text, change):
            self.selection.follow(before)
            return ""
        self.selection.changed.emit()
        return made

    def selected(self) -> tuple[Kind, str] | None:
        """Return the selected object if it is a top-level object of the harness."""
        owner = self.selection.owner
        if len(owner) != len(("kind", "id")) or owner[0] not in KINDS:
            return None
        kind, name = owner[0], owner[1]
        found = any(id_of(kind, item) == name for item in items(self.document.harness, kind))
        return (kind, name) if found else None

    def start_rename(self) -> None:
        """Start editing the name of the selected object."""
        self.window.docks["properties"].show()
        self.window.properties.start_rename()

    def duplicate_selected(self) -> None:
        """Add a copy of the selected object and select it."""
        if (selected := self.selected()) is None:
            return
        kind, name = selected
        self.build(
            self.tr("Duplicate {}").format(name),
            lambda harness: assemble.duplicate(harness, kind, name),
            kind,
        )

    def delete_selected(self) -> None:
        """Delete the selected object; ask first if other objects are deleted with it."""
        if (selected := self.selected()) is None:
            return
        kind, name = selected
        lost = assemble.losses(self.document.harness, kind, name)
        others = [item for item in lost if kind != "connections" or item[0] != "wires"]
        if others:
            titles = self.window.tree.all_titles()
            groups: dict[str, list[str]] = {}
            for other, other_name in lost:
                groups.setdefault(titles.get(other, other), []).append(other_name)
            listed = "\n".join(f"{title}: {', '.join(names)}" for title, names in groups.items())
            text = self.tr("These objects will be deleted together with {}:").format(name)
            title = self.tr("Delete {}?").format(name)
            if not self.window.questions.confirm(title, f"{text}\n\n{listed}", self.tr("Delete")):
                return
        self.do(
            self.tr("Delete {}").format(name),
            lambda harness: assemble.discard(harness, kind, name),
        )

    # --- adding --------------------------------------------------------------------------

    def add_splice(self) -> None:
        """Add a splice at the node of the selection, or at the first node."""
        node = self.node_of(self.selection.owner)
        text = self.tr("Add a splice")
        self.build(text, lambda harness: assemble.add_splice(harness, node), "splices")

    def add_node(self) -> None:
        """Add a node next to the selected one."""
        near = self.node_of(self.selection.owner)
        self.build(self.tr("Add a node"), lambda harness: assemble.add_node(harness, near), "nodes")

    def add_accessory(self) -> None:
        """Add an accessory to the selected connector or segment."""
        owner = self.selection.owner
        self.build(
            self.tr("Add a part"),
            lambda harness: assemble.add_accessory(harness, owner),
            "accessories",
        )

    def node_of(self, owner: Owner) -> str:
        if len(owner) < len(("kind", "id")):
            return ""
        if owner[0] == "nodes":
            return owner[1]
        harness = self.document.harness
        places = {item.id: item.node for item in harness.connectors}
        places |= {item.id: item.node for item in harness.splices}
        return places.get(owner[1], "") if owner[0] in {"connectors", "splices"} else ""

    # --- the schematic -------------------------------------------------------------------

    def grip(self, owner: Owner) -> Grip | None:
        """Return the drag mode on the schematic: pins start a wire, blocks are moved."""
        end = end_of(owner)
        is_wiring = self.window.actions_["wire"].isChecked()
        if isinstance(end, PinRef) or (is_wiring and isinstance(end, SpliceRef)):
            return Grip.LINE
        is_block = owner[0] in {"connectors", "splices"}
        return Grip.MOVE if is_block and self.document.harness.drawing.look > 1 else None

    def _is_seen(self, view: DrawingView) -> bool:
        """Return False and show a message if the view does not show the current harness."""
        if self.window.is_up_to_date(view):
            return True
        text = self.tr("The drawing is older than the project, so it cannot be changed here now")
        self.window.show_message(text)
        return False

    def finish_drag(self, drag: Drag) -> None:
        if not self._is_seen(self.window.view):
            return
        if drag.grip is Grip.MOVE:
            self.move_block(drag)
        elif isinstance(end_of(drag.target), PinRef | SpliceRef):
            if drag.target != drag.owner:
                self.join(drag.owner, drag.target)
        else:
            self.offer_ends(drag.owner, drag.place)

    def move_block(self, drag: Drag) -> None:
        """Move a connector or a splice on the schematic."""
        name = drag.owner[1]
        harness = self.window.shown(self.window.view)
        # The view may be scaled to the sheet: derive the factor from the width of the block.
        scale = drag.width / places(harness)[name].width or 1.0
        step = drag.end - drag.start
        positions = moved(harness, name, step.x() / scale, step.y() / scale)
        self.do(
            self.tr("Move {}").format(name),
            lambda harness: assemble.set_positions(harness, positions),
        )

    def arrange(self) -> None:
        """Remove all manual block positions."""
        self.do(
            self.tr("Arrange automatically"), lambda harness: assemble.set_positions(harness, {})
        )

    def is_arranged(self) -> bool:
        harness = self.document.harness
        found = [item.position for item in harness.connectors]
        return not any((*found, *(item.position for item in harness.splices)))

    # --- the topology --------------------------------------------------------------------

    def topology_grip(self, owner: Owner) -> Grip | None:
        if owner[0] == "nodes":
            return Grip.LINE
        return Grip.MOVE if owner[0] in {"connectors", "splices"} else None

    def finish_topology_drag(self, drag: Drag) -> None:
        if not self._is_seen(self.window.topology):
            return
        name = drag.owner[1]
        node = self.node_of(drag.target)
        if drag.grip is Grip.MOVE:
            if not node:
                self.window.statusBar().showMessage(self.tr("Drop it on a node"), MESSAGE_TIME)
            elif node != self.node_of(drag.owner):
                self.do(
                    self.tr("Move {} to {}").format(name, node),
                    lambda harness: assemble.move_to_node(harness, name, node),
                )
        elif not node:
            text = self.tr("Add a node")
            self.build(text, lambda harness: assemble.add_node(harness, name), "nodes")
        elif node != name:
            text = self.tr("Join {} and {}").format(name, node)
            self.build(text, lambda harness: assemble.join_nodes(harness, name, node), "segments")

    def split_segment(self) -> None:
        """Insert a node into the selected segment."""
        owner = self.selection.owner
        if owner[:1] == ("segments",):
            self.build(
                self.tr("Split {}").format(owner[1]),
                lambda harness: assemble.split_segment(harness, owner[1]),
                "nodes",
            )

    # --- wires ---------------------------------------------------------------------------

    def offer_conductors(self) -> None:
        """Update the list of conductors for new wires and keep the current choice."""
        chosen = self.window.conductor.take() if self.window.conductor.box.count() else ""
        choices: list[tuple[object, str]] = [("", self.tr("New wire"))]
        busy = []
        for key, (text, reference) in free_conductors(self.document.harness).items():
            used = self.tr("{}: all is used").format(text)
            choices.append((key, used if reference is None else text))
            if reference is None:
                busy.append(key)
        self.window.conductor.offer(choices, busy)
        self.window.conductor.put(chosen if chosen in [key for key, _ in choices] else "")

    def join(self, start: Owner, end: Owner, place: str = "") -> str:
        """Connect two objects of the drawing.

        ``place`` applies if ``end`` is empty: "splice" creates a splice, "free" a free end at a new
        node, and a node id a free end at that node.
        """
        first = end_of(start)
        if first is None:
            return ""
        key = str(self.window.conductor.take())
        near = self.node_of(start)

        def step(harness: Harness) -> tuple[Harness, str]:
            reference = None
            if key:
                text, reference = free_conductors(harness).get(key, (key, None))
                if reference is None:
                    raise DataError(self.tr("{}: all is used").format(text))
            second = end_of(end)
            if place == "splice":
                harness, name = assemble.add_splice(harness, near)
                second = SpliceRef(splice=name)
            elif place:
                node = place
                if place == "free":
                    harness, node = assemble.add_node(harness, near)
                second = FreeEnd(node=node)
            if second is None:
                raise DataError(self.tr("A wire ends at a contact, a splice or a free end"))
            return assemble.connect(harness, first, second, reference)

        return self.build(self.tr("Join with a wire"), step, "connections")

    def offer_ends(self, start: Owner, place: QPoint) -> None:
        """Ask what to create where a wire was dropped on an empty area."""
        self.ends_menu = QMenu(self.window)
        self.ends_menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        add = self.ends_menu.addAction
        add(self.tr("Free end"), partial(self.join, start, (), "free"))
        add(self.tr("New splice"), partial(self.join, start, (), "splice"))
        nodes = self.ends_menu.addMenu(self.tr("Free end at a node"))
        for item in self.document.harness.nodes:
            text = f"{item.id} {item.label}".rstrip()
            nodes.addAction(text, partial(self.join, start, (), item.id))
        self.ends_menu.popup(place)

    def join_range(self) -> RangeDialog:
        """Ask for two ranges of pins and connect them as one step."""
        owner = self.selection.owner
        first = owner[1] if owner[:1] == ("connectors",) else ""
        self.range_dialog = RangeDialog(self.document.harness, self._join_pairs, first, self.window)
        self.range_dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.range_dialog.open()
        return self.range_dialog

    def _join_pairs(self, pairs: Pairs, cable: str, wire: Wire) -> bool:
        return self.document.do(
            self.tr("Join contacts in a row"),
            lambda harness: assemble.connect_range(harness, pairs, cable, wire)[0],
        )

    def why_no_range(self) -> str:
        enough = len(self.document.harness.connectors) > 1
        return "" if enough else self.tr("Add two connectors first")
