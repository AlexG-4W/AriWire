"""Text widths from a built-in table, independent of the installed fonts."""

import re
import unicodedata
from collections.abc import Iterator

ELLIPSIS = "…"
SMALLEST_TEXT = 1.8  # mm on paper; the smallest legible text
_BREAKS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def one_line(text: str) -> str:
    """Replace line breaks and other control characters with a space."""
    return _BREAKS.sub(" ", text)


def text_width(text: str, size: float) -> float:
    """Return an upper bound for the width of a text, plain or bold."""
    return sum(_letter_width(letter) for letter in text) * size


def fit(text: str, size: float, width: float) -> str:
    """Return the text, truncated with an ellipsis if it is too wide."""
    text = one_line(text)
    if text_width(text, size) <= width:
        return text
    room = width / size - _letter_width(ELLIPSIS)
    end = 0
    while end < len(text) and (room := room - _letter_width(text[end])) >= 0:
        end += 1
    return text[:end].rstrip() + ELLIPSIS


def wrap(
    text: str, size: float, width: float, most: int, *, inside_words: bool = False
) -> list[str]:
    """Break a text into lines between words; the last allowed line is truncated if needed.

    A word that is wider than a line is truncated as well, or continues on the next line if
    ``inside_words`` is set.
    """
    words = one_line(text).split()
    if inside_words:
        words = [part for word in words for part in _pieces(word, size, width)]
    lines = [""]
    for word in words:
        longer = f"{lines[-1]} {word}".strip()
        if text_width(longer, size) <= width or not lines[-1] or len(lines) == most:
            lines[-1] = longer
        else:
            lines.append(word)
    return [fit(line, size, width) for line in lines if line]


def _pieces(word: str, size: float, width: float) -> Iterator[str]:
    """Split a word into pieces that fit into a line, preferably after a separator."""
    while text_width(word, size) > width:
        room, end = width / size, 0
        while (room := room - _letter_width(word[end])) >= 0:
            end += 1
        end = max(end, 1)  # at least one character per line
        dash = max(word.rfind(sign, 0, end) for sign in "-_/.:") + 1
        end = dash if dash > end / 2 else end
        yield word[:end]
        word = word[end:]
    yield word


def _letter_width(letter: str) -> float:
    if unicodedata.combining(letter):
        return 0.0  # combining marks, e.g. accents and Hebrew vowel points, have no width
    return _WIDTH_OF.get(letter, _OTHER_WIDTH) / 1000


# Glyph widths of Arial in 1/1000 of the font size: the larger of regular and bold, rounded up. A
# fixed table makes the drawing identical on every computer.
_WIDTHS = {
    250: "'",
    275: "וין",
    300: " ,./I\\ijl|\xa0¦ÌÍÎÏìíîïĨĩĪīĬĭĮįİıĵĺļłſІЇіїј׳‘’‚",
    350: "!()-:;[]`ft¡¨\xad²³´·¸¹ţŧ•‹›",
    375: "ªº",
    400: "*r{}°ľŕŗřנ",
    425: "гѓז",
    450: "ґ",
    475: '"ג',
    500: "zŀťźżžзктќҐכלץ“”„↑↓",
    525: "ךצר״",
    550: "±÷דע≈≠≤≥",
    575: ("#$0123456789J_aceksvxy¢£¤¥§«¯¶»àáâãäåçèéêëýÿāăąćĉċčēĕėęěĳĴķĸśŝşšŷЈГаесухэѐёєѕўק–†€"),
    600: "+<=>^~¬µ×чяאבףפ−",
    625: ("?FLTZbdghnopqu¿ßðñòóôõöøùúûüþđĝğġģĥħĹĻĽĿŁńņňŋōŏőŢŤŦũūŭůűųŹŻŽЃЌКТбвийнопрцьђћѝџהחםס□"),
    650: "ЎЗУдлטמ",
    675: "EPSVXYÈÉÊËÝÞĒĔĖĘĚŚŜŞŠŶŸЀЁЅЕРХת",
    725: "&ABCDHKNRUÀÁÂÃÄÅÇÐÑÙÚÛÜĀĂĄĆĈĊČĎďĐĤĦĶŃŅŇŉŊŔŖŘŨŪŬŮŰŲЄЍЏАБВДИЙЛНПСЧЬЭЯжש∞",
    750: "©®Цмъ",
    800: "GOQwÒÓÔÕÖØĜĞĠĢĲŌŎŐŵО",
    825: "₪Ω",
    850: "M¼½¾Мшщ",
    875: "ЋФЪфыю",
    900: "%mæЂ",
    925: "Жњ",
    950: "WœŴ",
    975: "љ",
    1000: "ÆŒЫ—…‰™←→",
    1025: "@ШЩ",
    1050: "Ю",
    1075: "Њ",
    1100: "Љ",
    1125: "№",
}
_WIDTH_OF = {letter: width for width, letters in _WIDTHS.items() for letter in letters}
_OTHER_WIDTH = 1000
