"""Discovery of plugins through the ``ariwire.plugins`` entry point group."""

import logging
import sys
from importlib.metadata import EntryPoint, distributions
from pathlib import Path

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name

from ariwire.plugins.api import PLUGIN_API_VERSION, Plugin
from ariwire.plugins.registry import PluginError, PluginRegistry

ENTRY_POINT_GROUP = "ariwire.plugins"
PROJECT = "ariwire"

log = logging.getLogger(__name__)


def load_plugins(user_folder: Path | None = None) -> tuple[PluginRegistry, list[str]]:
    """Load built-in and external plugins.

    The frozen build has no pip, so external plugins are installed in ``user_folder`` with ``pip
    install --target``. Plugins that fail to load are reported and skipped.
    """
    if user_folder is not None and user_folder.is_dir() and str(user_folder) not in sys.path:
        sys.path.append(str(user_folder))
    registry = PluginRegistry()
    found, problems = _entry_points()
    # Built-in plugins are loaded first, so external ones cannot take over their ids.
    for entry_point in sorted(found, key=lambda item: (not _is_built_in(item), item.name)):
        try:
            registry.merge(_load_one(entry_point))
        # Any failure inside a plugin, even sys.exit(), must not stop the program.
        except (Exception, SystemExit) as exc:
            # Debug level, because without a log configuration Python prints warnings to stderr.
            log.debug("plugin %s is skipped", entry_point.name, exc_info=True)
            problems.append(f"plugin {entry_point.name} is skipped: {_reason(exc)}")
    return registry, problems + registry.shared_suffixes()


def _is_built_in(entry_point: EntryPoint) -> bool:
    return entry_point.dist is not None and entry_point.dist.name == PROJECT


def _entry_points() -> tuple[list[EntryPoint], list[str]]:
    """Collect the entry points per package, so that one broken package does not hide the others."""
    found: list[EntryPoint] = []
    problems = []
    seen: set[str] = set()
    for package in distributions():
        try:
            name = package.metadata.get("Name")
            if isinstance(name, str):  # pip may leave folders without a name after a failed update
                if canonicalize_name(name) in seen:
                    continue  # as with import, the first copy on the path wins
                seen.add(canonicalize_name(name))
            found += package.entry_points.select(group=ENTRY_POINT_GROUP)
        except Exception as exc:  # package metadata can be damaged in many ways
            place = getattr(package, "_path", "?")
            log.debug("package %s is skipped", place, exc_info=True)
            problems.append(f"plugins of the package {place} are skipped: {_reason(exc)}")
    return found, problems


def _reason(exc: BaseException) -> str:
    if isinstance(exc, SystemExit):
        return "it tried to close the program"
    return str(exc) or type(exc).__name__


def _load_one(entry_point: EntryPoint) -> PluginRegistry:
    try:
        plugin: Plugin = entry_point.load()
    except ImportError as exc:
        if (exc.name or "").partition(".")[0] != PROJECT:
            raise
        # The import fails before ``requires_api`` can be checked.
        raise PluginError(f"it is for another version of AriWire: {exc}") from exc
    check_api(plugin.requires_api)
    # A separate registry, so that a plugin that fails halfway leaves nothing behind.
    own = PluginRegistry(plugin.name)
    plugin.register(own)
    return own


def check_api(requires: str) -> None:
    """Raise PluginError if the plugin requires a different API version."""
    current = ".".join(str(part) for part in PLUGIN_API_VERSION)
    try:
        supported = SpecifierSet(requires).contains(current)
    except (InvalidSpecifier, TypeError) as exc:  # TypeError: not a string
        raise PluginError(f"wrong requires_api {requires!r}") from exc
    if not supported:
        raise PluginError(f"needs plugin API {requires}, this AriWire has {current}")
