"""Parser for SVG path data."""

import re
from collections.abc import Iterator

from ariwire.core.curves import Curve, ImageError
from ariwire.core.drawing import Point

LARGEST = 1e6
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
SPACE = re.compile(r"[\s,]*")
FLAG = re.compile(r"[01]")
# Number of values per command.
SIZES = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
FLAGS = (3, 4)  # indexes of the two flags of an arc


def number(text: str) -> float:
    """Parse a number; OverflowError if it is unreasonably large."""
    value = float(text)
    if abs(value) > LARGEST:
        raise OverflowError
    return value


class SvgPath(Curve):
    """A curve that can be built from SVG path data."""

    def path(self, text: str) -> None:
        """Add the content of a ``d`` attribute."""
        command, control = "", (0.0, 0.0)
        previous = ""
        for command, values in _commands(text):
            if command in "Zz":
                if not self.parts:
                    raise ImageError("a path starts without M")
                self.close()
                previous = "Z"
                continue
            control = self.step(command, values, control, previous)
            previous = command.upper()

    def step(self, command: str, values: list[float], control: Point, previous: str) -> Point:
        """Execute one command and return the control point that S and T may reflect."""
        kind = command.upper()
        if not self.parts and kind != "M":
            raise ImageError("a path starts without M")
        if previous == "Z" and kind != "M":
            self.move(*self.here)
        values = self.absolute(command, values)
        if kind in "CSQT":
            return self.curve(kind, values, control, previous)
        end = (values[-2], values[-1])
        if kind == "M":
            self.move(*end)
        elif kind == "A":
            large, clockwise = values[3] != 0, values[4] != 0
            self.arc(*values[:3], large=large, clockwise=clockwise, x=end[0], y=end[1])
        else:
            self.line(*end)
        return self.here

    def absolute(self, command: str, values: list[float]) -> list[float]:
        """Convert to absolute coordinates; H and V are extended to a full point."""
        x, y = self.here
        kind = command.upper()
        dx, dy = (x, y) if command.islower() else (0.0, 0.0)
        if kind == "H":
            return [values[0] + dx, y]
        if kind == "V":
            return [x, values[0] + dy]
        if kind == "A":
            return [*values[:5], values[5] + dx, values[6] + dy]
        return [value + (dy if odd % 2 else dx) for odd, value in enumerate(values)]

    def curve(self, kind: str, values: list[float], control: Point, previous: str) -> Point:
        points = list(zip(values[::2], values[1::2], strict=True))
        if kind in "ST":
            # Without a preceding curve of the same kind the first control point is the current
            # point.
            x, y = self.here
            similar = previous in ({"C", "S"} if kind == "S" else {"Q", "T"})
            points.insert(0, (2 * x - control[0], 2 * y - control[1]) if similar else (x, y))
        self.bezier(*points)
        return points[-2]


def _commands(text: str) -> Iterator[tuple[str, list[float]]]:
    """Split path data into commands; the flags of an arc may be written without separators."""
    place, command = _skip(text, 0), ""
    while place < len(text):
        if text[place].upper() in SIZES:
            command = text[place]
            place = _skip(text, place + 1)
            if command in "Zz":
                yield command, []
                command = ""
                continue
        elif not command:
            raise ImageError("a number stands without a command in a path")
        values: list[float] = []
        while len(values) < SIZES[command.upper()]:
            is_flag = command in "Aa" and len(values) in FLAGS
            found = (FLAG if is_flag else NUMBER).match(text, place)
            if found is None:
                raise ImageError("a path ends in the middle of a command")
            values.append(number(found[0]))
            place = _skip(text, found.end())
        yield command, values
        command = {"M": "L", "m": "l"}.get(command, command)


def _skip(text: str, place: int) -> int:
    found = SPACE.match(text, place)
    return found.end() if found else place
