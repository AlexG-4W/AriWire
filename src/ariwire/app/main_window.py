"""The main window: drawing views with the tree, properties and problems docked around them."""

import datetime
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QLabel,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ariwire import services
from ariwire.app import icons
from ariwire.app.about_dialog import AboutDialog
from ariwire.app.autosave import Autosave
from ariwire.app.background import Background
from ariwire.app.canvas import DrawingView
from ariwire.app.connections import ConnectionPanel
from ariwire.app.diff_dialog import DiffDialog
from ariwire.app.document import Change, Document
from ariwire.app.editing import MESSAGE_TIME, Editing
from ariwire.app.fields import ChoiceEditor
from ariwire.app.language import chosen_language, set_theme
from ariwire.app.library_actions import LibraryActions
from ariwire.app.library_panel import LibraryPanel, dragged_part
from ariwire.app.messages import say
from ariwire.app.output import Output
from ariwire.app.problems import ProblemPanel
from ariwire.app.properties import PropertyPanel
from ariwire.app.questions import Answer, Questions
from ariwire.app.selection import Selection
from ariwire.app.settings_dialog import SettingsDialog, unit_word
from ariwire.app.tree import HarnessTree
from ariwire.core import assemble
from ariwire.core.base import DataError
from ariwire.core.diff import diff
from ariwire.core.drawing import Drawing, Owner
from ariwire.core.edit import disable_check, enable_check, exists, successor
from ariwire.core.fixes import apply_all, lost_parts
from ariwire.core.model import Harness
from ariwire.core.search import owner_of
from ariwire.core.units import LengthUnit
from ariwire.core.validation import Issue, Severity

PROJECT = ".ariwire"
# ONLY_VIEW commands do not touch the harness; ALWAYS commands run even if a field holds an invalid
# value.
ONLY_VIEW = {"fit", "zoom_100", "zoom_in", "zoom_out", "find", "reset_layout", "about"}
ALWAYS = {"undo", "redo", "exit"}
MOST_LINES = 20  # lines in a message box
LARGE = 400  # connections; larger harnesses are drawn in a background thread
FILE_MENU = "new open recent example import | save save_as | export preview print | settings | exit"
TOOLBAR = "new open save | undo redo | connector cable splice | wire conductor | fit | export print"
HARNESS_MENU = (
    "connector cable splice node part | wire range | split arrange | update_type"
    " | diff_saved diff_file"
)
# Property field that a double click on the drawing opens.
MAIN_FIELDS = {"segments": "length_mm", "connections": "color", "cables": "type"}
LEFT_WIDTH, RIGHT_WIDTH, PROBLEMS_HEIGHT = 250, 300, 110
STATE_VERSION = 1
SHEETS = {(297, 210): "A4", (420, 297): "A3", (594, 420): "A2", (841, 594): "A1", (1189, 841): "A0"}


class MainWindow(QMainWindow):
    """Shows one project and provides all editing commands."""

    def __init__(self, workspace: services.Workspace, home: Path | None = None) -> None:
        super().__init__()
        self.workspace = workspace
        self.home = home or services.user_folder()
        self.questions = Questions(self)
        self.selection = Selection(self)
        self.document = Document(Harness(name="-"), self)
        self.issues: list[Issue] = []
        self.actions_: dict[str, QAction] = {}
        self.is_ready = False
        self.is_open = False
        self._is_asking = False
        self.setAcceptDrops(True)
        self.setMinimumSize(1024, 640)
        QApplication.setWindowIcon(icons.program_icon())

        self.autosave = Autosave(self.document, self.home)
        self.background = Background(self)
        self._drawn: dict[DrawingView, Harness] = {}  # harness shown by each view
        self._seen = self.document.harness  # harness shown by the other panels
        self.exports = Background(self, drops_old=False)  # exports are never discarded
        self.editing = Editing(self)
        self.parts = LibraryActions(self)
        self.output = Output(self)
        self._make_center()
        self._make_docks()
        self._make_actions()
        self._make_menus()
        self._make_status_bar()
        self._connect()
        self.resize(1366, 768)
        sides = [self.docks["left"], self.docks["properties"]]
        self.resizeDocks(sides, [LEFT_WIDTH, RIGHT_WIDTH], Qt.Orientation.Horizontal)
        self.resizeDocks([self.docks["problems"]], [PROBLEMS_HEIGHT], Qt.Orientation.Vertical)
        self._plain_state = self.saveState(STATE_VERSION)
        self._restore_window()
        self.is_ready = True
        self._apply_settings()
        self.refresh_state()
        if workspace.problems:
            self.statusBar().showMessage("; ".join(map(say, workspace.problems)))

    # --- parts of the window -----------------------------------------------------------

    def _make_center(self) -> None:
        self.view = DrawingView(self)
        self.view.grip = self.editing.grip
        self.topology = DrawingView(self)
        self.topology.grip = self.editing.topology_grip
        self.banner = QLabel(self)
        self.banner.setObjectName("banner")
        self.banner.setWordWrap(True)
        self.banner.setMargin(6)
        self.banner.hide()
        self.tabs = QTabWidget(self)
        self.tabs.addTab(self.view, self.tr("Schematic"))
        self.connections = ConnectionPanel(self.document, self.selection, self)
        self.tabs.addTab(self.connections, self.tr("Connections"))
        self.tabs.addTab(self.topology, self.tr("Topology"))
        self.pages = QStackedWidget(self)
        self.pages.addWidget(self._welcome_page())
        self.pages.addWidget(self._project_page())
        self.setCentralWidget(self.pages)

    def _make_docks(self) -> None:
        self.tree = HarnessTree(self.selection, self)
        self.problems = ProblemPanel(self)
        self.properties = PropertyPanel(self.document, self.selection, lambda: self.workspace, self)
        self.properties.confirm = self._confirm
        nothing = QLabel(self.tr("The properties of the harness will be here"), self)
        nothing.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nothing.setWordWrap(True)
        # A stacked page instead of hiding the panel: an empty dock would lose its width.
        self.side = QStackedWidget(self)
        self.side.addWidget(nothing)
        self.side.addWidget(self.properties)
        self.left = QTabWidget(self)
        self.library = LibraryPanel(lambda: self.workspace, self)
        self.left.addTab(self.tree, self.tr("Harness"))
        self.left.addTab(self.library, self.tr("Library"))
        self.docks = {
            "left": self._dock(
                "left", self.tr("Harness"), self.left, Qt.DockWidgetArea.LeftDockWidgetArea
            ),
            "properties": self._dock(
                "properties",
                self.tr("Properties"),
                self.side,
                Qt.DockWidgetArea.RightDockWidgetArea,
            ),
            "problems": self._dock(
                "problems",
                self.tr("Problems"),
                self.problems,
                Qt.DockWidgetArea.BottomDockWidgetArea,
            ),
        }

    def _dock(self, name: str, title: str, widget: QWidget, area: Qt.DockWidgetArea) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(f"dock-{name}")
        dock.setWidget(widget)
        self.addDockWidget(area, dock)
        return dock

    def _welcome_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)
        title = QLabel(self.tr("AriWire: cable and harness drawings"), page)
        title.setObjectName("title")
        text = QLabel(
            self.tr("Start with a new project, open a file or look at the example."), page
        )
        layout.addWidget(title, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(text, alignment=Qt.AlignmentFlag.AlignCenter)
        self.welcome_buttons = {
            "new": QPushButton(self.tr("New project"), page),
            "open": QPushButton(self.tr("Open a file…"), page),
            "example": QPushButton(self.tr("Open the example"), page),
        }
        for name, button in self.welcome_buttons.items():
            button.setMinimumWidth(240)
            button.clicked.connect(partial(self._trigger, name))
            layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        self.recent_box = QVBoxLayout()
        layout.addLayout(self.recent_box)
        return page

    def _project_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs)
        return page

    def _action(
        self,
        name: str,
        text: str,
        slot: Callable[[], object],
        shortcut: QKeySequence.StandardKey | str | None = None,
        tip: str = "",
    ) -> QAction:
        action = QAction(text, self)
        if name in icons.SHAPES:
            action.setIcon(icons.icon(name, self.palette().windowText().color()))
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        plain = text.replace("&", "").rstrip("…")
        keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        action.setToolTip(f"{tip or plain} ({keys})" if keys else tip or plain)
        action.setData(action.toolTip())
        action.triggered.connect(lambda _=False: self._run(name, slot))
        self.actions_[name] = action
        return action

    def finish_typing(self) -> bool:
        """Commit pending input in fields and cells; return False if a value is rejected."""
        done = [self.properties.finish(), self.connections.finish()]
        return all(done)

    def _run(self, name: str, slot: Callable[[], object]) -> None:
        """Run a command after committing pending input."""
        if name in ONLY_VIEW or self.finish_typing() or name in ALWAYS:
            slot()
        else:
            text = self.tr("Correct the marked value first, or press Esc in its field")
            self.statusBar().showMessage(text, MESSAGE_TIME)

    def _make_actions(self) -> None:
        keys = QKeySequence.StandardKey
        editing, parts = self.editing, self.parts
        self._action("new", self.tr("&New"), self.new_project, keys.New)
        self._action("open", self.tr("&Open…"), self.choose_project, keys.Open)
        self._action("example", self.tr("Open the &example"), self.open_example)
        self._action("import", self.tr("&Import…"), self.choose_foreign, "Ctrl+I")
        self._action("save", self.tr("&Save"), self.save, keys.Save)
        self._action("save_as", self.tr("Save &as…"), self.save_as, "Ctrl+Shift+S")
        self._action("export", self.tr("&Export…"), self.output.export, "Ctrl+E")
        self._action("preview", self.tr("Print pre&view…"), self.output.preview)
        self._action("print", self.tr("&Print…"), self.output.print, keys.Print)
        self._action("settings", self.tr("Se&ttings…"), self.open_settings, "Ctrl+,")
        self._action("exit", self.tr("E&xit"), self.close, "Ctrl+Q")
        self._action("about", self.tr("&About AriWire"), self.open_about)
        self._action("find", self.tr("&Find"), self.start_search, keys.Find)
        self._action("rename", self.tr("&Rename"), editing.start_rename, "F2")
        self._action("duplicate", self.tr("D&uplicate"), editing.duplicate_selected, "Ctrl+D")
        self._action("delete", self.tr("&Delete"), editing.delete_selected, keys.Delete)
        self._action("fit", self.tr("&Fit to the window"), self.fit, "Ctrl+0")
        self._action("zoom_100", self.tr("&Real size"), lambda: self.zoom_to(1.0), "Ctrl+1")
        self._action("zoom_in", self.tr("Zoom &in"), lambda: self.zoom_by(1.25), keys.ZoomIn)
        self._action("zoom_out", self.tr("Zoom &out"), lambda: self.zoom_by(0.8), keys.ZoomOut)
        self._action("reset_layout", self.tr("&Default arrangement of panels"), self.reset_layout)
        self._action("connector", self.tr("Add a &connector…"), parts.start_adding, "Ctrl+Shift+C")
        self._action("cable", self.tr("Add a ca&ble…"), parts.start_adding_cable, "Ctrl+Shift+B")
        self._action("splice", self.tr("Add a &splice"), editing.add_splice, "Ctrl+Shift+P")
        self._action("wire", self.tr("Draw a &wire"), self.toggle_wiring, "W").setCheckable(True)
        self._action("range", self.tr("&Join contacts in a row…"), editing.join_range, "Ctrl+J")
        self._action("split", self.tr("Put a node into the se&gment"), editing.split_segment)
        self._action("arrange", self.tr("&Arrange automatically"), editing.arrange)
        self._action("diff_saved", self.tr("Compare with the sa&ved file"), self.compare_saved)
        self._action("diff_file", self.tr("Compare with a fi&le…"), self.compare_file)
        self._action("node", self.tr("Add a &node"), editing.add_node, "Ctrl+Shift+N")
        self._action("part", self.tr("Add a &part without contacts"), editing.add_accessory)
        self._action(
            "update_type", self.tr("&Update the type from the library…"), parts.update_type
        )
        stack = self.document.stack
        self._action("undo", self.tr("&Undo"), stack.undo, keys.Undo)
        self._action("redo", self.tr("&Redo"), stack.redo, keys.Redo)
        # Bound methods instead of lambdas: Qt disconnects them before the undo stack is destroyed,
        # which emits these signals once more.
        for signal in (stack.undoTextChanged, stack.redoTextChanged):
            signal.connect(self._name_steps)
        for signal in (stack.canUndoChanged, stack.canRedoChanged):
            signal.connect(self.refresh_state)

    def _name_steps(self) -> None:
        stack = self.document.stack
        self.actions_["undo"].setText(f"{self.tr('&Undo')} {stack.undoText()}".strip())
        self.actions_["redo"].setText(f"{self.tr('&Redo')} {stack.redoText()}".strip())

    def _make_menus(self) -> None:
        self.menus: dict[str, QMenu] = {}
        for name, title, entries in (
            ("file", self.tr("&File"), FILE_MENU),
            ("edit", self.tr("&Edit"), "undo redo | rename duplicate delete | find"),
            ("view", self.tr("&View"), "fit zoom_100 zoom_in zoom_out | panels reset_layout"),
            ("harness", self.tr("&Harness"), HARNESS_MENU),
            ("help", self.tr("&Help"), "about"),
        ):
            menu = self.menuBar().addMenu(title)
            menu.setToolTipsVisible(True)
            self.menus[name] = menu
            for entry in entries.split():
                if entry == "|":
                    menu.addSeparator()
                elif entry == "recent":
                    self.recent_menu = menu.addMenu(self.tr("Open &recent"))
                elif entry == "panels":
                    for dock in self.docks.values():
                        menu.addAction(dock.toggleViewAction())
                else:
                    menu.addAction(self.actions_[entry])
        self.conductor = ChoiceEditor(self)
        self.conductor.setToolTip(self.tr("What a new wire on the drawing is made of"))
        self.conductor.box.setMinimumContentsLength(14)
        self.toolbar = QToolBar(self.tr("Main toolbar"), self)
        self.toolbar.setObjectName("toolbar-main")
        self.addToolBar(self.toolbar)
        for entry in TOOLBAR.split():
            if entry == "|":
                self.toolbar.addSeparator()
            elif entry == "conductor":
                self.toolbar.addWidget(self.conductor)
            else:
                self.toolbar.addAction(self.actions_[entry])

    def _make_status_bar(self) -> None:
        self.saved_label = QLabel(self)
        self.sheet_label = QLabel(self)
        self.issues_label = QLabel(self)
        self.zoom_label = QLabel(self)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)  # indeterminate, the duration is unknown
        self.progress.setMaximumWidth(120)
        self.progress.setToolTip(self.tr("Working…"))
        self.progress.hide()
        self.background.busy.connect(self.progress.setVisible)
        self.exports.busy.connect(self.progress.setVisible)
        bar = self.statusBar()
        bar.addPermanentWidget(self.progress)
        for label in (self.saved_label, self.sheet_label, self.issues_label):
            bar.addPermanentWidget(label)
        for name, sign in (("zoom_out", "−"), ("zoom_in", "+")):
            button = QToolButton(self)
            button.setText(sign)
            button.setAutoRaise(True)
            button.setToolTip(self.actions_[name].toolTip())
            button.clicked.connect(partial(self._trigger, name))
            bar.addPermanentWidget(button)
            if name == "zoom_out":
                bar.addPermanentWidget(self.zoom_label)

    def _connect(self) -> None:
        self.document.changed.connect(self._refresh)
        self.document.state_changed.connect(self.refresh_state)
        self.selection.changed.connect(self._show_selection)
        self.tabs.currentChanged.connect(self._show_tab)
        self.tree.activated.connect(self.reveal)
        self.autosave.failed.connect(self._tell_no_copy)
        self.properties.told.connect(self.show_message)
        self.problems.activated.connect(self.show_issue)
        self.problems.fix_wanted.connect(self.fix)
        self.problems.off_wanted.connect(self.turn_rule_off)
        self.problems.on_wanted.connect(self.turn_rule_on)
        self.library.chosen.connect(self.parts.add_part)
        self.view.dragged.connect(self.editing.finish_drag)
        self.topology.dragged.connect(self.editing.finish_topology_drag)
        for view in (self.view, self.topology):
            view.activated.connect(self.open_object)
            view.disturbed.connect(self._tell_disturbed)
        self.library.edit_wanted.connect(self.parts.edit_part)
        self.library.new_wanted.connect(self.parts.new_part)
        for widget in (self.view, self.topology, self.tree.tree, self.connections.grid.view):
            widget.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
            widget.addActions([self.actions_[name] for name in ("rename", "duplicate", "delete")])
        for view in (self.view, self.topology):
            view.picked.connect(self.selection.set)
            view.zoomed.connect(self._show_zoom)
        application = QGuiApplication.instance()
        if isinstance(application, QGuiApplication):
            application.commitDataRequest.connect(self._keep_work)

    def _keep_work(self) -> None:
        """Write the recovery copy when Windows ends the session or an installer closes the program.

        No question can be asked at this point; the copy is offered at the next start.
        """
        self.finish_typing()
        self.autosave.save()

    def _trigger(self, name: str) -> None:
        self.actions_[name].trigger()

    # --- files -------------------------------------------------------------------------

    def new_project(self) -> None:
        """Start an empty project."""
        if self.may_close():
            settings = self.workspace.settings
            language = chosen_language(settings.language)
            harness = services.new_project(settings, self.tr("New harness"), language)
            self._show_project(harness, None)

    def open_example(self) -> None:
        """Open the example as a new, unsaved project."""
        if self.may_close():
            self._show_project(services.example_project(), None)

    def choose_project(self) -> None:
        """Ask for a file and open it."""
        filters = self.tr("AriWire projects (*.ariwire)")
        if path := self.questions.file_to_open(self.tr("Open project"), self.folder(), filters):
            self.open_project(path)

    def open_project(self, path: Path) -> bool:
        """Open a project; on failure show a message and keep the current one."""
        path = path.absolute()  # the recovery copy is opened from a different working directory
        if not self.may_close():
            return False
        try:
            harness = services.open_project(path)
        except (DataError, OSError) as exc:
            self.questions.failure(self.tr("Cannot open the project"), say(str(exc)))
            return False
        self._show_project(harness, path)
        self._remember(path)
        return True

    def choose_foreign(self) -> None:
        """Ask for a file of another program and import it."""
        importers = self.workspace.registry.importers.values()
        filters = ";;".join(
            f"{item.title} ({' '.join(f'*{suffix}' for suffix in item.suffixes)})"
            for item in importers
        )
        if path := self.questions.file_to_open(self.tr("Import a file"), self.folder(), filters):
            self.import_file(path)

    def import_file(self, path: Path) -> bool:
        """Import a file of another program as a new, unsaved project."""
        if not self.may_close():
            return False
        try:
            language = chosen_language(self.workspace.settings.language)
            harness, issues = services.read_foreign(self.workspace, path, language)
        except (DataError, OSError) as exc:
            self.questions.failure(self.tr("Cannot import the file"), say(str(exc)))
            return False
        self._show_project(harness, None, saved=False)
        if issues:
            # Missing pictures go last; lengths and similar data to be checked are more important.
            ordered = sorted(issues, key=lambda issue: issue.code.endswith("not-imported"))
            lines = [say(issue.message) for issue in ordered]
            text = "\n".join(lines[:MOST_LINES])
            if len(lines) > MOST_LINES:
                text += "\n" + self.tr("and {} more").format(len(lines) - MOST_LINES)
            title = self.tr("Not everything was imported")
            self.questions.failure(title, text, "\n".join(lines))
        return True

    def open_any(self, path: Path) -> bool:
        """Open a project or import another file, depending on the suffix."""
        if path.suffix.lower() == PROJECT:
            return self.open_project(path)
        return self.import_file(path)

    def _show_project(self, harness: Harness, path: Path | None, *, saved: bool = True) -> None:
        self.is_open = True
        self.pages.setCurrentIndex(1)
        self.selection.set(())
        self.sheet_label.clear()
        for view in (self.view, self.topology):
            view.clear()  # an invalid harness must not leave the previous project's drawing
            view.fits = True
        self.connections.forget()
        self.side.setCurrentWidget(self.properties)
        self.document.replace(harness, path, saved=saved)

    def save(self) -> bool:
        """Save to the current file, or ask for a name."""
        with self._questions_asked():
            return self._save_present()

    def _save_present(self) -> bool:
        if self.document.path is None:
            return self.save_as()
        has_other = self.document.path.exists() and self.document.is_changed_on_disk()
        if has_other and not self.questions.confirm(
            self.tr("The file has changed"),
            self.tr("Another program has changed the file. Replace it with your version?"),
            self.tr("Replace"),
        ):
            return False
        return self._save(self.document.path)

    def save_as(self) -> bool:
        """Ask for a file name and save."""
        name = self.document.path or Path(self.folder()) / f"{self.file_name()}{PROJECT}"
        filters = self.tr("AriWire projects (*.ariwire)")
        path = self.questions.file_to_save(self.tr("Save project"), str(name), filters)
        if path is None:
            return False
        if path.suffix.lower() != PROJECT:
            path = path.with_name(path.name + PROJECT)  # append: "Harness 1.5" has no real suffix
            if path.exists() and not self.questions.confirm(
                self.tr("The file exists"),
                self.tr("{} exists already. Replace it?").format(path.name),
                self.tr("Replace"),
            ):
                return False
        return self._save(path)

    def _save(self, path: Path) -> bool:
        try:
            self.document.save(path)
        except (DataError, OSError) as exc:
            self.questions.failure(self.tr("Cannot save the project"), say(str(exc)))
            return False
        self._remember(path)
        if self.connections.has_draft():
            text = self.tr("Saved without the new row of the table: it needs both ends")
            self.show_message(text)
        return True

    def may_close(self) -> bool:
        """Ask about unsaved changes; return False if the user cancels."""
        with self._questions_asked():
            return self._ask_to_close()

    def _ask_to_close(self) -> bool:
        if not self.finish_typing() and not self.questions.confirm(
            self.tr("A typed value is not accepted"),
            self.tr("It is marked in the window and will be lost. Go on?"),
            self.tr("Go on"),
        ):
            return False
        if self.connections.has_draft() and not self.questions.confirm(
            self.tr("The new row of the table is not finished"),
            self.tr("It needs both ends to become a connection and will be lost. Go on?"),
            self.tr("Go on"),
        ):
            return False
        if not self.document.is_modified:
            return True
        answer = self.questions.unsaved(self._name())
        return self.save() if answer is Answer.SAVE else answer is Answer.DISCARD

    def offer_recovery(self) -> bool:
        """Offer recovery copies left by a crash and show the first one that is accepted.

        Return True if a project was restored; it must not be replaced by another file.
        """
        for copy in self.autosave.found():
            answer = self.questions.recover(copy.name, _readable_time(copy.time))
            if answer is Answer.CANCEL:
                continue
            if answer is Answer.SAVE:
                try:
                    harness = services.open_project(copy.file)
                except (DataError, OSError) as exc:
                    self.questions.failure(self.tr("Cannot open the project"), say(str(exc)))
                    continue
                self._show_project(harness, copy.path, saved=False)
                self.document.stamp = copy.stamp  # the project file may be newer than the copy
                if not self.autosave.save():
                    return True  # keep the old copy, there is no other
            self.autosave.forget(copy)
            if answer is Answer.SAVE:
                return True
        return False

    def tell_not_opened(self, path: Path) -> None:
        """Explain why the file from the command line was not opened after a recovery."""
        if self.document.path is None or self.document.path != path.absolute():
            text = self.tr("The restored project is shown. Save it, then open {}")
            self.show_message(text.format(path.name))

    def _tell_no_copy(self) -> None:
        text = self.tr("The copy of your project could not be written. Save it now.")
        self.statusBar().showMessage(text, MESSAGE_TIME)

    def rescue(self, error: str) -> None:
        """Save a recovery copy after an unhandled error and tell the user where it is."""
        is_safe = self.autosave.save()
        text = self.tr("The program has made a mistake: {}").format(error)
        if self.document.is_modified:
            text += "\n\n" + (
                self.tr("A copy of your project is here: {}").format(self.autosave.file)
                if is_safe
                else self.tr("The copy of your project could not be written. Save it now.")
            )
        log = self.home / "logs" / "ariwire.log"
        text += "\n\n" + self.tr("You can go on. The details are in {}").format(log)
        self.questions.trouble(self.tr("Something went wrong"), text)

    def check_disk(self) -> None:
        """Offer to reload the file if another program has changed it."""
        if self._is_asking or not self.document.is_news():
            return
        with self._questions_asked():
            self._ask_about_disk()

    @contextmanager
    def _questions_asked(self) -> Iterator[None]:
        """Suppress the file check while a dialog is open; closing it reactivates the window."""
        before, self._is_asking = self._is_asking, True
        try:
            yield
        finally:
            self._is_asking = before

    def _ask_about_disk(self) -> None:
        try:
            wanted = self.questions.confirm(
                self.tr("The file has changed"),
                self.tr(
                    "Another program has changed the file. Read it again? "
                    "Your own changes can be brought back with Undo."
                ),
                self.tr("Read again"),
            )
            if wanted:
                self.document.reload(self.tr("Read the file again"))
            else:
                self.document.keep_own()
        except (DataError, OSError) as exc:
            self.document.keep_own()
            self.questions.failure(self.tr("Cannot open the project"), say(str(exc)))

    def _remember(self, path: Path) -> None:
        try:
            self.workspace = services.remember_project(self.workspace, self.home, path)
        except (DataError, OSError) as exc:
            self.statusBar().showMessage(say(str(exc)), MESSAGE_TIME)
        self._show_recent()

    def _show_recent(self) -> None:
        recent = [Path(name) for name in self.workspace.settings.recent]
        self.recent_menu.clear()
        self.recent_menu.setEnabled(bool(recent))
        while item := self.recent_box.takeAt(0):
            if widget := item.widget():
                widget.deleteLater()
        for path in recent:
            self.recent_menu.addAction(str(path), partial(self.open_project, path))
            button = QPushButton(path.name, self.pages.widget(0))
            button.setFlat(True)
            button.setToolTip(str(path))
            button.clicked.connect(partial(self.open_project, path))
            self.recent_box.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)

    def folder(self) -> str:
        """Return the folder of the open project, or the default project folder."""
        if self.document.path:
            return str(self.document.path.parent)
        return self.workspace.settings.project_folder

    def _name(self) -> str:
        return self.document.path.name if self.document.path else self.document.harness.name

    def file_name(self) -> str:
        """Return the base name for new files: from the project file, else from the harness name.

        Characters that Windows forbids in file names are replaced.
        """
        if self.document.path:
            return self.document.path.stem
        name = "".join("_" if sign in '<>:"/\\|?*' else sign for sign in self.document.harness.name)
        return name.strip(" .") or "harness"

    # --- changes -----------------------------------------------------------------------

    def do(self, text: str, change: Change) -> bool:
        """Apply a change as one step; report a rejected one in the status bar."""
        return self.editing.do(text, change)

    def toggle_wiring(self) -> None:
        """Toggle wiring mode: wires also start at splices, and unused pins are shown."""
        self.tabs.setCurrentWidget(self.view)
        self.refresh_drawing()

    def open_object(self, owner: Owner) -> None:
        """Edit the most important field of an object."""
        if owner:
            self.docks["properties"].show()
            self.properties.start_edit(MAIN_FIELDS.get(owner[0], "label"))

    def _refresh(self) -> None:
        """Update all panels for the current harness."""
        harness = self.document.harness
        try:
            self.issues = services.check(self.workspace, harness)
        except DataError as exc:  # raised by a validator plugin
            self.issues = [Issue(Severity.ERROR, "plugin", "", str(exc))]
        # The selected object may have been deleted, or renamed by undo.
        self.selection.set(successor(self._seen, harness, self.selection.owner))
        self._seen = harness
        self.tree.show_harness(harness)
        self.properties.refresh()
        self.problems.show_issues(harness, self.issues)
        self.editing.offer_conductors()
        self.refresh_drawing()
        self.refresh_state()

    def _show_tab(self) -> None:
        self.refresh_drawing()
        self._show_zoom()

    def refresh_drawing(self) -> None:
        """Draw the visible view; an invalid harness keeps the last valid drawing."""
        if not self.is_open:
            return
        if self.tabs.currentWidget() is self.connections:
            self.connections.refresh()
        errors = [issue for issue in self.issues if issue.severity is Severity.ERROR]
        self.banner.setVisible(bool(errors))
        view = self.tabs.currentWidget()
        if errors:
            is_empty = isinstance(view, DrawingView) and view.scene() is None
            text = (
                self.tr("There is no drawing until this is corrected: {}")
                if is_empty
                else self.tr("The drawing shows the state before the error: {}")
            )
            self.banner.setText(text.format(say(errors[0].message)))
        if errors or not isinstance(view, DrawingView):
            self.background.cancel()  # pending work may belong to the previous project
            return
        harness = self.shown(view)
        if len(harness.connections) > LARGE:
            work = partial(services.draw, self.workspace, harness, checked=True)
            then = partial(self._show_drawing, view, self.document.harness)
            self.background.run(work, then, self._show_failure)
            return
        self.background.cancel()
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            drawing = services.draw(self.workspace, harness, checked=True)
            self._show_drawing(view, self.document.harness, drawing)
        except DataError as exc:
            self._show_failure(exc)
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _show_drawing(self, view: DrawingView, harness: Harness, drawing: Drawing) -> None:
        view.show_drawing(drawing)
        self._drawn[view] = harness
        others = [issue for issue in self.issues if issue.code != services.SMALL_TEXT]
        issues = [*others, *services.sheet_issues(harness, drawing)]
        if issues != self.issues:
            self.issues = issues
            self.problems.show_issues(harness, issues)
            self.refresh_state()
        view.set_selected(self.selection.owner)
        self.sheet_label.setText(_sheet_name(drawing))

    def is_up_to_date(self, view: DrawingView) -> bool:
        """Return True if a view shows the current harness, not an older valid state."""
        return self._drawn.get(view) is self.document.harness

    def _show_failure(self, error: Exception) -> None:
        if not isinstance(error, DataError):
            raise error
        self.banner.setText(say(str(error)))
        self.banner.show()

    def shown(self, view: DrawingView) -> Harness:
        """Return the harness with the drawing options of a tab."""
        harness = self.document.harness
        if view is self.topology:
            return services.with_options(harness, look=2, view="topology")
        # Wiring mode needs the unused pins as targets.
        hide = False if self.actions_["wire"].isChecked() else None
        return services.with_options(harness, view="schematic", hide_unused_pins=hide)

    def refresh_state(self) -> None:
        """Update the title, the status bar and the enabled actions."""
        document = self.document
        mark = "*" if document.is_modified else ""
        self.setWindowTitle(f"{mark}{self._name()} — AriWire" if self.is_open else "AriWire")
        errors = sum(issue.severity is Severity.ERROR for issue in self.issues)
        warnings = len(self.issues) - errors
        self.issues_label.setText(
            self.tr("{} error(s), {} warning(s)").format(errors, warnings) if self.is_open else ""
        )
        saved = self.tr("Saved") if document.path else self.tr("New project")
        saved = self.tr("Not saved") if document.is_modified else saved
        self.saved_label.setText(saved if self.is_open else "")
        nothing = self.tr("Open or create a project first")
        no_segment = self.tr("Select a segment first")
        selected = self.editing.selected()
        choose = "" if selected else self.tr("Select an object first")
        is_copied = selected is not None and selected[0] in assemble.COPIED
        no_copy = "" if is_copied else self.tr("Select a connector, a cable, a wire or a splice")
        reasons = {
            "diff_saved": "" if document.path else self.tr("The project has no file yet"),
            "split": "" if self.selection.owner[:1] == ("segments",) else no_segment,
            "arrange": self.tr("Nothing has been moved") if self.editing.is_arranged() else "",
            "range": self.editing.why_no_range() if self.is_open else nothing,
            "save": nothing if not self.is_open else "",
            "save_as": nothing if not self.is_open else "",
            "update_type": self.parts.why_no_update() if self.is_open else nothing,
            "rename": choose,
            "delete": choose,
            "duplicate": no_copy,
            "undo": "" if document.stack.canUndo() else self.tr("Nothing to undo"),
            "redo": "" if document.stack.canRedo() else self.tr("Nothing to redo"),
        }
        errors_first = self.tr("Correct the errors first") if errors else ""
        for name in ("export", "preview", "print"):
            reasons[name] = errors_first if self.is_open else nothing
        always = "find fit zoom_100 zoom_in zoom_out splice node part wire diff_file"
        for name in always.split():
            reasons[name] = "" if self.is_open else nothing
        for name, reason in reasons.items():
            self._allow(name, reason)
        self._show_recent()

    def _allow(self, name: str, reason: str) -> None:
        """Enable an action, or disable it and show the reason in its tooltip."""
        action = self.actions_[name]
        action.setEnabled(not reason)
        action.setToolTip(f"{action.data()}: {reason}" if reason else action.data())

    # --- selection and view ------------------------------------------------------------

    def _show_selection(self) -> None:
        owner = self.selection.owner
        for view in (self.view, self.topology):
            view.set_selected(owner)
        self.properties.refresh()
        self.refresh_state()

    def reveal(self, owner: Owner) -> None:
        """Scroll the drawing to an object."""
        view = self.tabs.currentWidget()
        if isinstance(view, DrawingView):
            view.reveal(owner)

    def show_issue(self, issue: Issue) -> None:
        """Go to the object that an issue refers to."""
        if owner := owner_of(self.document.harness, issue.where):
            self.selection.set(owner)
            self.reveal(owner)

    def fix(self, issues: list[Issue]) -> None:
        """Apply automatic fixes as one step; ask first if accessories are deleted with them."""
        if lost := lost_parts(self.document.harness, issues):
            title = self.tr("Delete the parts too?")
            text = self.tr("These parts belong to what the repair deletes: {}")
            if not self.questions.confirm(title, text.format(", ".join(lost)), self.tr("Delete")):
                return
        self.do(self.tr("Repair"), lambda harness: apply_all(harness, issues))

    def turn_rule_off(self, code: str) -> None:
        """Ask for a reason and disable a rule in this project."""
        reason = self.questions.text(
            self.tr("Turn the rule {} off").format(code),
            self.tr("Why? The reason stays in the project."),
        )
        if reason is not None:
            text = self.tr("Turn the rule {} off").format(code)
            self.do(text, lambda harness: disable_check(harness, code, reason))

    def turn_rule_on(self, code: str) -> None:
        """Enable a rule again."""
        text = self.tr("Turn the rule {} on").format(code)
        self.do(text, lambda harness: enable_check(harness, code))

    def _tell_disturbed(self) -> None:
        self.show_message(self.tr("The drawing has changed under the mouse. Begin again"))

    def _confirm(self, title: str, text: str, action: str) -> bool:
        return self.questions.confirm(title, text, action)

    def show_message(self, text: str) -> None:
        self.statusBar().showMessage(text, MESSAGE_TIME)

    def start_search(self) -> None:
        """Move the focus to the search field."""
        self.docks["left"].show()
        self.left.setCurrentWidget(self.tree)
        self.tree.search.setFocus()
        self.tree.search.selectAll()

    def seen_view(self) -> DrawingView:
        view = self.tabs.currentWidget()
        return view if isinstance(view, DrawingView) else self.view

    def fit(self) -> None:
        """Fit the whole sheet."""
        self.seen_view().fit()

    def zoom_to(self, zoom: float) -> None:
        """Set the zoom factor; 1 is the real size of the sheet."""
        self.seen_view().set_zoom(zoom)

    def zoom_by(self, factor: float) -> None:
        """Zoom in or out by a factor."""
        view = self.seen_view()
        view.set_zoom(view.zoom * factor)

    def _show_zoom(self) -> None:
        self.zoom_label.setText(f"{self.seen_view().zoom:.0%}" if self.is_open else "")

    # --- comparing ---------------------------------------------------------------------

    def compare_saved(self) -> DiffDialog | None:
        """Show the changes since the project was last saved."""
        return self._compare(self.document.path) if self.document.path else None

    def compare_file(self) -> DiffDialog | None:
        """Ask for another revision and show the changes from it to the current one."""
        filters = self.tr("AriWire projects (*.ariwire)")
        title = self.tr("Compare with a file")
        path = self.questions.file_to_open(title, self.folder(), filters)
        return self._compare(path) if path else None

    def _compare(self, path: Path) -> DiffDialog | None:
        try:
            other = services.open_project(path)
        except (DataError, OSError) as exc:
            self.questions.failure(self.tr("Cannot open the project"), say(str(exc)))
            return None
        dialog = DiffDialog(path.name, diff(other, self.document.harness), self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.activated.connect(self._go_to)
        self.diff_dialog = dialog
        dialog.show()  # modeless
        return dialog

    def _go_to(self, owner: Owner) -> None:
        if not exists(self.document.harness, owner):
            text = self.tr("{} is not in the project any more").format(owner[1])
            self.statusBar().showMessage(text, MESSAGE_TIME)
            return
        self.selection.set(owner)
        self.reveal(owner)

    # --- settings ----------------------------------------------------------------------

    def open_settings(self) -> SettingsDialog:
        """Open the settings dialog."""
        dialog = SettingsDialog(
            self.workspace.settings, self._change_settings, self.questions, self
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.settings_dialog = dialog
        dialog.open()
        return dialog

    def open_about(self) -> AboutDialog:
        """Open the About dialog."""
        dialog = AboutDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.about_dialog = dialog
        dialog.open()
        return dialog

    def _change_settings(self, values: dict[str, object]) -> None:
        if values:
            self.workspace = services.change_settings(self.workspace, self.home, values)
            self._apply_settings()
            self._refresh()

    def _apply_settings(self) -> None:
        settings = self.workspace.settings
        set_theme(settings.theme)
        unit = LengthUnit(settings.length_unit)
        self.properties.set_unit(unit)
        self.connections.set_unit(unit)
        self.tree.unit = unit

    def _color_icons(self) -> None:
        for name, action in self.actions_.items():
            if name in icons.SHAPES:
                action.setIcon(icons.icon(name, self.palette().windowText().color()))

    # --- the window itself -------------------------------------------------------------

    def _store(self) -> QSettings:
        return QSettings(str(self.home / "window.ini"), QSettings.Format.IniFormat)

    def _restore_window(self) -> None:
        store = self._store()
        if geometry := store.value("geometry"):
            self.restoreGeometry(geometry)
        if state := store.value("state"):
            self.restoreState(state, STATE_VERSION)

    def reset_layout(self) -> None:
        """Restore the default arrangement of the panels."""
        self.restoreState(self._plain_state, STATE_VERSION)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Ask about unsaved changes and store the window layout."""
        if not self.may_close():
            event.ignore()
            return
        self.background.cancel()
        self.background.wait()
        self.exports.wait()  # export errors are reported while the window still exists
        self.autosave.clear()
        store = self._store()
        store.setValue("geometry", self.saveGeometry())
        store.setValue("state", self.saveState(STATE_VERSION))
        event.accept()

    def changeEvent(self, event: QEvent) -> None:
        """Check the project file when the window is activated."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and self.is_ready:
            self._color_icons()
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.check_disk()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        """Accept a type from the library or a single supported file."""
        is_part = dragged_part(event.mimeData(), self.workspace) is not None
        if is_part or self._dropped(event) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        """Add the dropped type or open the dropped file."""
        if part := dragged_part(event.mimeData(), self.workspace):
            event.acceptProposedAction()
            self.parts.add_part(part)
            return
        if path := self._dropped(event):
            event.acceptProposedAction()
            self.open_any(path)

    def _dropped(self, event: QDropEvent) -> Path | None:
        urls = event.mimeData().urls()
        if len(urls) != 1 or not urls[0].isLocalFile():
            return None
        path = Path(urls[0].toLocalFile())
        importers = self.workspace.registry.importers.values()
        known = {PROJECT, *(suffix for item in importers for suffix in item.suffixes)}
        return path if path.suffix.lower() in known else None


def _readable_time(text: str) -> str:
    """Format an ISO time for display; an invalid one is returned unchanged."""
    try:
        return f"{datetime.datetime.fromisoformat(text):%Y-%m-%d %H:%M}"
    except ValueError:
        return text


def _sheet_name(drawing: Drawing) -> str:
    """Return the name of the sheet format, or its size if it is not a standard one."""
    size = (round(drawing.width), round(drawing.height))
    return SHEETS.get(size, f"{size[0]} × {size[1]} {unit_word('mm')}")
