"""Transfer of types between the libraries and the project."""

from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt

from ariwire import services
from ariwire.app.language import chosen_language
from ariwire.app.messages import say
from ariwire.app.type_editor import TypeEditor
from ariwire.core import assemble
from ariwire.core.base import DataError
from ariwire.core.compare import (
    PartType,
    differences,
    lost_contacts,
    lost_signals,
    update_type,
)
from ariwire.core.edit import Kind, items
from ariwire.core.parts import CableType, ConnectorType

if TYPE_CHECKING:
    from ariwire.app.main_window import MainWindow

MOST_LINES = 20


class LibraryActions(QObject):
    """Actions of the library panel and its menu."""

    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.window = window
        self.document = window.document
        self.selection = window.selection

    def start_adding(self) -> None:
        """Show the connectors of the library; Enter in the search field adds the selected one."""
        self._show_library(ConnectorType)

    def start_adding_cable(self) -> None:
        """Show the cables of the library."""
        self._show_library(CableType)

    def _show_library(self, kind: type[PartType]) -> None:
        self.window.docks["left"].show()
        self.window.left.setCurrentWidget(self.window.library)
        self.window.library.search.clear()
        self.window.library.choose(kind)
        self.window.library.search.setFocus()

    def add_part(self, part: PartType) -> str:
        """Add a connector or cable of a type; starts a new project if none is open."""
        if not self.window.is_open:
            self.window.new_project()
        text = self.tr("Add {}").format(part.part_number)
        build = self.window.editing.build
        if isinstance(part, ConnectorType):
            name = build(text, lambda harness: assemble.add_connector(harness, part), "connectors")
        else:
            name = build(text, lambda harness: assemble.add_cable(harness, part), "cables")
        present = self._project_type(part)
        if name and present is not None and differences(present, part):
            text = self.tr(
                "The project has another {}, and it is used here too. "
                '"Update from the library" brings the one from the library.'
            )
            self.window.show_message(text.format(part.part_number))
        return name

    def new_part(self, kind: str) -> TypeEditor:
        """Open the editor for a new type."""
        return self._open_editor(None, is_connector=kind == "connector")

    def edit_part(self, part: PartType) -> TypeEditor:
        """Edit a type; the result is saved to the user library."""
        return self._open_editor(part, is_connector=isinstance(part, ConnectorType))

    def _open_editor(self, part: PartType | None, *, is_connector: bool) -> TypeEditor:
        self.editor = TypeEditor(
            part,
            is_connector=is_connector,
            save=partial(self._save_part, opened=part),
            questions=self.window.questions,
            language=chosen_language(self.window.workspace.settings.language),
            is_used=part is not None and self._project_type(part) is not None,
            parent=self.window,
        )
        self.editor.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.editor.open()  # does not block, unlike exec()
        return self.editor

    def _save_part(
        self, part: PartType, in_project: bool, *, opened: PartType | None = None
    ) -> None:
        """Save a type; ``opened`` is its state before editing, or None for a new type."""
        window = self.window
        number = part.part_number
        is_other = opened is None or opened.part_number != number
        if is_other and services.find_part(window.workspace, part) is not None:
            title = self.tr("Replace {} in the library?").format(number)
            text = self.tr("The library has a type with this number already.")
            if not window.questions.confirm(title, text, self.tr("Replace")):
                raise DataError(self.tr("Nothing has been saved"))
        present = self._project_type(part)
        if in_project and present is not None:
            texts = [self._losses(part)]
            if opened is None or differences(present, opened):
                # The project uses a different version of the type, so the user must see all
                # changes.
                texts.insert(0, self._differences(present, part))
            text = "\n\n".join(filter(None, texts))
            title = self.tr("Change {} in the project?").format(number)
            if text and not window.questions.confirm(title, text, self.tr("Change")):
                raise DataError(self.tr("Nothing has been saved"))
        window.workspace, saved = services.save_part(window.workspace, window.home, part)
        self.window.library.refresh()
        if in_project and self._project_type(saved) is not None:
            self.window.editing.do(
                self.tr("Change the type {}").format(saved.part_number),
                lambda harness: update_type(harness, saved),
            )
        self.window.refresh_state()
        self.window.properties.refresh()

    def _differences(self, old: PartType, new: PartType) -> str:
        changes = differences(old, new)
        text = "\n".join(say(change) for change in changes[:MOST_LINES])
        if len(changes) > MOST_LINES:
            text += "\n" + self.tr("and {} more").format(len(changes) - MOST_LINES)
        return text

    def _losses(self, new: PartType) -> str:
        """Describe what the project loses with the changed type; empty if nothing."""
        harness = self.document.harness
        texts = []
        if wires := lost_contacts(harness, new):
            text = self.tr("These wires and parts lose their contact: {}")
            texts.append(text.format(", ".join(wires)))
        if signals := lost_signals(harness, new):
            texts.append(self.tr("These signals are removed: {}").format(", ".join(signals)))
        return "\n".join(texts)

    def _project_type(self, part: PartType) -> PartType | None:
        """Return the project's type with the same part number."""
        harness = self.document.harness
        if isinstance(part, ConnectorType):
            found = (item for item in harness.connector_types)
            return next((item for item in found if item.part_number == part.part_number), None)
        cables = (item for item in harness.cable_types)
        return next((item for item in cables if item.part_number == part.part_number), None)

    def _selected_type(self) -> PartType | None:
        """Return the type of the selected connector or cable as stored in the project."""
        owner = self.selection.owner
        kinds: dict[str, Kind] = {"connectors": "connector_types", "cables": "cable_types"}
        if len(owner) < len(("kind", "id")) or owner[0] not in kinds:
            return None
        harness = self.document.harness
        uses = harness.connectors if owner[0] == "connectors" else harness.cables
        number = next((item.type for item in uses if item.id == owner[1]), None)
        found = items(harness, kinds[owner[0]])
        return next((item for item in found if item.part_number == number), None)

    def update_type(self) -> None:
        """Show how the library type differs and update the project after confirmation."""
        old = self._selected_type()
        new = services.find_part(self.window.workspace, old) if old is not None else None
        if old is None or new is None or not (text := self._differences(old, new)):
            return
        if lost := self._losses(new):
            text += f"\n\n{lost}"
        title = self.tr("Update {} from the library?").format(new.part_number)
        if self.window.questions.confirm(title, text, self.tr("Update")):
            self.window.editing.do(
                self.tr("Update {}").format(new.part_number),
                lambda harness: update_type(harness, new),
            )

    def why_no_update(self) -> str:
        old = self._selected_type()
        if old is None:
            return self.tr("Select a connector or a cable")
        new = services.find_part(self.window.workspace, old)
        if new is None:
            return self.tr("{} is in no library").format(old.part_number)
        same = self.tr("The library has the same type")
        return "" if differences(old, new) else same
