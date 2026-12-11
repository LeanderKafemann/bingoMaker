#!/usr/bin/env python3
"""Themeable 5x5 bingo card generator.

Reads the field texts from a .txt file, separated by ";". The first entry is
always placed in the centre; the other 24 fields are picked at random from the
remaining entries. Every card is different. Cards are saved as PNG images
and/or exported as JSON.

    python3 bingo.py                        # bingoContent.txt, asks how many cards
    python3 bingo.py fields.txt -n 20       # 20 cards from fields.txt
    python3 bingo.py -n 5 -t print          # another theme (see --list-themes)
    python3 bingo.py -n 5 -s 3              # 3x resolution: about 3600 x 4230 px
    python3 bingo.py -n 5 -f both           # PNGs + bingos.json
    python3 bingo.py -t starwars --dump-theme mine.json   # starting point for your own theme
    python3 bingo.py -n 1 --play            # make a card and play it on screen (bingo_app.py)
    python3 bingo.py --play bingos/bingo_01.png           # play an exported card (or a bingos.json)

Themes are JSON files, see README.md. Requires Pillow 10.1+:  python3 -m pip install pillow
"""

import argparse
import copy
import json
import math
import os
import random
import re
import sys
import unicodedata
import warnings
from functools import lru_cache
from pathlib import Path

try:
    from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps, PngImagePlugin
except ImportError:
    sys.exit(f"Pillow is missing for {sys.executable}. Install it with:\n    {sys.executable} -m pip install pillow")

HERE = Path(__file__).resolve().parent
FONT_DIR = HERE / "fonts"
THEME_DIR = HERE / "themes"
DEFAULT_THEME = "starwars"
SCALE_RANGE = (0.25, 8)
MAX_PIXELS = 250_000_000          # bigger cards would need gigabytes of memory
# Tried for characters that a theme's fonts lack, e.g. the Apple logo
FALLBACK_FONTS = [{"file": "Helvetica.ttc", "index": 1}, "DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Unicode.ttf"]
APPLE_LOGO = ""             # a private-use character: only the system fonts draw it as the Apple logo
SOFT_HYPHEN = "­"            # invisible, marks where a long word may be broken
INVISIBLE = dict.fromkeys(map(ord, "​‌‍⁠﻿︎️"))  # zero-width characters
LEGACY_ENCODINGS = {"cp1252": "Windows-1252", "mac_roman": "Mac Roman"}
PNG_KEY = "bingoMaker"            # PNG text chunk that holds the card's fields, so that the app can open card images

# Every theme setting with its default. A theme file only needs the settings it changes.
DEFAULTS = {
    "description": "",
    "layout": {                   # sizes in px at scale 1
        "cell": 216,              # inner size of one field
        "line_width": 4,          # grid lines
        "margin": 48,             # space around the card content
        "header": 210,            # space above the grid for the title
        "padding": 16,            # min. gap between text and field border
    },
    "background": {
        "color": "white",
        "gradient_to": None,      # second colour: vertical gradient from "color" (top) to this (bottom)
        "image": None,            # picture file, cropped to fill the card
        "particles": {            # random dots (or characters) scattered over the card
            "count": 0,
            "sizes": [1, 3, 5],   # dot diameter (font size for chars) in px
            "weights": [85, 13, 2],
            "colors": ["white"],
            "opacity": [0.3, 1.0],
            "chars": "",          # e.g. "01" to scatter characters instead of dots
            "font": "NewsCycle-Bold.ttf",
            "shape": "circle",    # or "square" (pixel look)
        },
    },
    "title": {
        "text": "BINGO",          # "" for no title, "\n" for a line break
        "font": "NewsCycle-Bold.ttf",
        "size": 200,              # max. font size, shrinks to fit
        "color": "black",
        "outline_color": None,
        "outline_width": 0,
        "line_spacing": 1.0,
        "columns": False,         # one letter (or word) above each column, like B-I-N-G-O
        "band_color": None,       # fill the header area behind the title
    },
    "grid": {
        "line_color": "black",
        "cell_color": "white",    # "#RRGGBBAA" for translucent fields
        "center_color": "#FFE08A",
        "cell_radius": 0,         # rounded field corners
    },
    "text": {
        "font": "NewsCycle-Bold.ttf",
        "color": "black",
        "center_color": "black",
        "max_size": 44,
        "min_size": 14,
        "line_spacing": 1.15,
    },
    "center_icon": {              # decoration behind the centre text
        "text": "",               # a character, e.g. from an icon font
        "font": "NewsCycle-Bold.ttf",
        "image": None,            # or a picture file (PNG with transparency)
        "color": "#00000033",
        "size": 0.8,              # relative to the field
        "opacity": 1.0,           # for pictures
    },
}
FONT_SETTINGS = [("title", "font"), ("text", "font"), ("center_icon", "font"), ("background", "particles", "font")]
FILE_SETTINGS = [("background", "image"), ("center_icon", "image")]
TEXT_SETTINGS = {"description", "text", "chars"}
POSITIVE_SETTINGS = {"layout.cell", "title.size", "title.line_spacing", "text.max_size", "text.min_size",
                     "text.line_spacing", "center_icon.size"}


def warn(message):
    print(f"Warning: {message}", file=sys.stderr)


def user_path(value):
    """A path with a leading ~ expanded like the shell does (also when quoted or after --out=)."""
    return Path(os.path.expanduser(value))


# ---------------------------------------------------------------- input ----

# Characters that tell the two legacy encodings apart: typographic punctuation in one of them turns into
# odd letters (ã Ò Ð ì ñ ...) in the other, so umlauts and accents only count inside words.
LETTERS = set("äöüßéèêëàâáçôóûúùœæñïåø")   # count inside a word
CAPITALS = set("ÄÖÜÉÈÀÇÅØ")                 # count before a letter ("Ärger", "ÜBUNG")
SIGNS = set("„“”‚‘’«»‹›–—…€•·°§©®™" + APPLE_LOGO)


def plausibility(text):
    """How much a decoding looks like real text."""
    score, padded = 0, f" {text} "
    for before, char, after in zip(padded, padded[1:], padded[2:]):
        if char in LETTERS:
            score += before.isalpha() or after.isalpha()
        elif char in CAPITALS:
            score += after.isalpha()
        else:
            score += char in SIGNS
    return score


def decode(data, name):
    """The text of a file: UTF-8, UTF-16/32 or an old Windows/Mac encoding."""
    for bom, encoding in ((b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"),
                          (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(encoding, errors="replace")
    half = len(data) // 2
    for zeros, others, encoding in ((data[1::2], data[0::2], "utf-16-le"), (data[0::2], data[1::2], "utf-16-be")):
        if half and zeros.count(0) > 0.4 * half and others.count(0) < 0.1 * half:  # UTF-16 without BOM
            return data.decode(encoding, errors="replace")
    if b"\x00" in data:
        raise ValueError(f"{name} is not a text file")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = {encoding: data.decode(encoding, errors="replace") for encoding in LEGACY_ENCODINGS}
        encoding = max(decoded, key=lambda e: plausibility(decoded[e]))
        print(f"Note: {name} is not UTF-8, reading it as {LEGACY_ENCODINGS[encoding]}.", file=sys.stderr)
        text = decoded[encoding]
    if text.lstrip().startswith("{\\rtf"):
        raise ValueError(f"{name} is a rich-text (RTF) file, please save it as plain text "
                         "(TextEdit: Format > Make Plain Text)")
    return text


def clean(text):
    """Text in composed form (NFC: no detached umlaut dots) without zero-width characters and emoji selectors."""
    return unicodedata.normalize("NFC", text).translate(INVISIBLE)


def read_entries(path):
    """Return the ';'-separated entries of a text file, whitespace-normalised."""
    text = clean(decode(Path(path).read_bytes(), Path(path).name)).replace("&shy;", SOFT_HYPHEN)  # as in HTML
    return [" ".join(part.split()) for part in text.split(";") if part.replace(SOFT_HYPHEN, "").strip()]


def check_entries(entries):
    """(centre, pool): the first entry and the other different entries, of which a card needs 24."""
    if not entries:
        raise ValueError("the file contains no entries")
    center = entries[0]
    pool = [e for e in dict.fromkeys(entries[1:]) if e != center]  # no field twice on one card
    if len(pool) < 24:
        raise ValueError(f"need at least 25 different entries (1 centre + 24 others), found {len(pool) + 1}")
    if len(pool) < len(entries) - 1:
        print(f"Note: ignored {len(entries) - 1 - len(pool)} duplicate entry/entries.", file=sys.stderr)
    return center, pool


def make_cards(center, pool, count, rng):
    """Build `count` different cards: lists of 25 texts, row by row, `center` in the middle."""
    cards, seen = [], set()
    while len(cards) < count:
        fields = rng.sample(pool, 24)
        if tuple(fields) not in seen:  # every card must be different
            seen.add(tuple(fields))
            fields.insert(12, center)  # index 12 = middle of the 5x5 grid
            cards.append(fields)
    return cards


def ask_count():
    while True:
        try:
            answer = input("How many different bingo cards should be generated? ").strip()
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nAborted.")
        if answer.isdecimal() and int(answer) > 0:
            return int(answer)
        print("Please enter a whole number greater than 0.")


# --------------------------------------------------------------- themes ----

def builtin_themes():
    return sorted(p.stem for p in THEME_DIR.glob("*.json"))


def find_theme(ref, base=None):
    """Path of a theme: a built-in name (themes/NAME.json) or a theme file."""
    if "/" not in ref and os.sep not in ref and not Path(ref).suffix:  # a name like "starwars"
        candidates = [THEME_DIR / f"{ref}.json"]
    else:
        path = user_path(ref)
        candidates = ([base / path] if base and not path.is_absolute() else []) + [path]
        if len(path.parts) == 1:
            candidates.append(THEME_DIR / path)
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise ValueError(f"theme '{ref}' not found (built-in themes: {', '.join(builtin_themes()) or 'none'})")


def merge(base, override):
    """Deep-merge two settings dicts; values in `override` win, lists are replaced."""
    result = dict(base)
    for key, value in override.items():
        both_dicts = isinstance(value, dict) and isinstance(result.get(key), dict)
        result[key] = merge(result[key], value) if both_dicts else value
    return result


def anchor_paths(theme, folder):
    """Make paths relative to the theme file absolute: of all pictures, and of fonts that exist there."""
    def fix(name, picture=False):
        if not isinstance(name, str) or not name:
            return name
        path = user_path(name)
        if path.is_absolute():
            return str(path)
        return str(folder / path) if picture or (folder / path).is_file() else name

    for keys in FONT_SETTINGS + FILE_SETTINGS:
        *parents, last = keys
        node = theme
        for key in parents:
            node = node.get(key) if isinstance(node, dict) else None
        if not isinstance(node, dict) or last not in node:
            continue
        value = node[last]
        if keys in FILE_SETTINGS:
            node[last] = fix(value, picture=True)
        else:
            items = [dict(item, file=fix(item.get("file"))) if isinstance(item, dict) else fix(item)
                     for item in (value if isinstance(value, list) else [value])]
            node[last] = items if isinstance(value, list) else items[0]


def read_theme(ref, base=None, chain=()):
    """Settings of a theme file, including those of the theme it "extends"."""
    path = find_theme(ref, base)
    if path in chain:
        raise ValueError(f"theme {chain[-1].name}: 'extends' leads back to {path.name}")
    try:
        theme = json.loads(path.read_text(encoding="utf-8-sig"))
    except UnicodeDecodeError:
        raise ValueError(f"theme {path}: not saved as UTF-8 text") from None
    except json.JSONDecodeError as e:
        raise ValueError(f"theme {path}: invalid JSON ({e})") from None
    if not isinstance(theme, dict):
        raise ValueError(f"theme {path}: must contain a JSON object {{...}}")
    anchor_paths(theme, path.parent)
    parent = theme.pop("extends", None)
    if parent is not None:
        if not isinstance(parent, str):
            raise ValueError(f"theme {path.name}: 'extends' must be a theme name or .json file")
        try:
            find_theme(parent, path.parent)
        except ValueError as e:
            raise ValueError(f"theme {path.name}: 'extends': {e}") from None
        theme = merge(read_theme(parent, path.parent, chain + (path,)), theme)
    return theme


def finite(value):
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large for a float
        return False


def check_settings(theme, defaults=DEFAULTS, prefix=""):
    """Warn about unknown theme settings and reject values of the wrong type."""
    for key, value in theme.items():
        name, default = prefix + key, defaults.get(key)
        if key not in defaults:
            if not key.startswith("_"):  # "_comment" and the like are fine
                warn(f"unknown theme setting '{name}' is ignored")
        elif isinstance(default, dict):
            if not isinstance(value, dict):
                raise ValueError(f"theme setting '{name}' must be an object {{...}}")
            check_settings(value, default, name + ".")
        elif isinstance(default, bool):
            if not isinstance(value, bool):
                raise ValueError(f"theme setting '{name}' must be true or false")
        elif isinstance(default, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not finite(value) or value < 0:
                raise ValueError(f"theme setting '{name}' must be a number >= 0")
            if name in POSITIVE_SETTINGS and value <= 0:
                raise ValueError(f"theme setting '{name}' must be greater than 0")
            if key == "opacity" and value > 1:
                raise ValueError(f"theme setting '{name}' must be between 0 and 1")
        elif key == "image":
            if value is not None and not isinstance(value, str):
                raise ValueError(f"theme setting '{name}' must be a file name in quotes or null")
        elif key in TEXT_SETTINGS and not isinstance(value, str):
            raise ValueError(f"theme setting '{name}' must be a text in quotes")


def load_theme(ref):
    """All settings of a theme (built-in name or .json file), defaults filled in."""
    theme = merge(copy.deepcopy(DEFAULTS), read_theme(ref))
    check_settings(theme)
    return theme


# ---------------------------------------------------------------- fonts ----

def font_stack(value, name):
    """((file, index), ...) for a theme font setting, followed by the fallback fonts."""
    stack = []
    for item in (value if isinstance(value, list) else [value]) + FALLBACK_FONTS:
        file, index = (item.get("file"), item.get("index", 0)) if isinstance(item, dict) else (item, 0)
        if not isinstance(file, str) or not file or type(index) is not int or index < 0:
            raise ValueError(f"theme setting '{name}': invalid font {item!r}")
        stack.append((file, index))
    return tuple(stack)


@lru_cache(maxsize=None)
def resolve_font(file, index=0):
    """(path, index) of a font - a path, a file in fonts/ or an installed font - or None."""
    local = [str(p) for p in (user_path(file), FONT_DIR / file) if p.is_file()]
    for candidate in local + [file]:
        try:
            return ImageFont.truetype(candidate, 10, index=index).path, index
        except OSError:
            pass
    return None


@lru_cache(maxsize=None)
def get_font(found, size):
    """Font object for a resolve_font() result at a size; Pillow's built-in font for None."""
    if found is None:
        return ImageFont.load_default(size)
    return ImageFont.truetype(found[0], size, index=found[1])


@lru_cache(maxsize=None)
def has_glyph(found, char):
    """Whether a font contains `char` (a missing glyph renders like the unassigned U+10FFFD)."""
    font = get_font(found, 40)

    def raster(c):
        left, top, right, bottom = font.getbbox(c)
        img = Image.new("L", (max(right - left, 1), max(bottom - top, 1)))
        ImageDraw.Draw(img).text((-left, -top), c, font=font, fill=255)
        return img.size, img.tobytes()

    return raster(char) != raster("\U0010FFFD")


MISSING = set()  # characters that no font has, warned about once


@lru_cache(maxsize=None)
def font_for(stack, char):
    """The first font of the stack that has `char`, like CSS font-family."""
    if char == APPLE_LOGO:  # a theme font's own glyph at this code point is not the Apple logo that the text means
        stack = stack[-len(FALLBACK_FONTS):] + stack[:-len(FALLBACK_FONTS)]
    first = None
    for spec in stack:
        found = resolve_font(*spec)
        if found is None:
            continue
        first = first or found
        if char.isspace() or has_glyph(found, char):
            return found
    if char not in MISSING:
        MISSING.add(char)
        warn(f"no font has the character {char!r} (U+{ord(char):04X}), it is drawn as a box")
    return first


# --------------------------------------------------------------- layout ----

def runs(stack, text, size):
    """Split text into [piece, font] runs so that every character gets a font that has it."""
    result = []
    for char in text:
        if result and unicodedata.combining(char):  # an accent stays with its letter
            result[-1][0] += char
            continue
        font = get_font(font_for(stack, char), size)
        if result and result[-1][1] is font:
            result[-1][0] += char
        else:
            result.append([char, font])
    return result


@lru_cache(maxsize=None)
def ink(font, piece, stroke=0):
    """Box of the pixels a piece covers when drawn at pen position (0, 0) on the baseline; None if none."""
    mask, (x, y) = font.getmask2(piece, mode="L", anchor="ls", stroke_width=stroke)
    box = mask.getbbox()
    return (x + box[0], y + box[1], x + box[2], y + box[3]) if box else None


@lru_cache(maxsize=None)
def measure_line(stack, text, size, stroke=0):
    """((x, piece, font), ...) for the runs of one line from pen position 0, and the line's ink box (or None)."""
    pieces, x, box = [], 0, None
    for piece, font in runs(stack, text, size):
        b = ink(font, piece, stroke)
        if b:
            b = (x + b[0], b[1], x + b[2], b[3])
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
        pieces.append((x, piece, font))
        x += round(font.getlength(piece))
    return tuple(pieces), box


def ink_width(stack, text, size, stroke=0):
    box = measure_line(stack, text, size, stroke)[1]
    return box[2] - box[0] if box else 0


BREAK_AFTER = re.compile(r"(?<=[^\W\d_][-/])(?=[^\W\d_])")  # inside a word after a hyphen or slash: "Technik-|Fails"


def split_letters(word, keep=2):
    """A word cut between any two letters, `keep` characters away from its ends (last-resort hyphenation)."""
    cuts = [i for i in range(keep, len(word) - keep + 1) if word[i - 1].isalpha() and word[i].isalpha()]
    return [word[a:b] for a, b in zip([0] + cuts, cuts + [len(word)])]


def segments(paragraph, break_words=False):
    """(text, glue) pieces of a paragraph, where glue joins a piece to the one before: " " (a space),
    "" (nothing, after a hyphen or slash inside a word) or SOFT_HYPHEN (nothing, or "-" at a line break)."""
    result = []
    for word in paragraph.split():
        glue = " "
        for part in word.split(SOFT_HYPHEN):
            for chunk in BREAK_AFTER.split(part):
                for i, piece in enumerate((split_letters(chunk) if break_words else [chunk]) if chunk else []):
                    result.append((piece, SOFT_HYPHEN if i else glue))
                    glue = ""
            if glue != " ":
                glue = SOFT_HYPHEN
    return result


def fill(stack, pieces, size, width, stroke=0):
    """Greedy line filling: as many pieces per line as fit into `width`."""
    lines = []
    for i, (text, glue) in enumerate(pieces):
        hyphen = "-" if i + 1 < len(pieces) and pieces[i + 1][1] == SOFT_HYPHEN else ""  # room for a break after it
        if lines:
            joined = lines[-1] + (" " if glue == " " else "") + text
            if ink_width(stack, joined + hyphen, size, stroke) <= width:
                lines[-1] = joined
                continue
            if glue == SOFT_HYPHEN:
                lines[-1] += "-"
        lines.append(text)
    return lines


def wrap(stack, text, size, width, break_words=False, stroke=0):
    """Word wrap into lines no wider than `width` (if possible); line breaks in the text are kept."""
    lines = []
    for paragraph in text.split("\n"):
        lines += fill(stack, segments(paragraph, break_words), size, width, stroke) or [""]
    return lines


def balance(stack, text, size, width, break_words, stroke, count):
    """The wrap at the smallest width that needs no more than `count` lines, so that lines are of even length."""
    low, high = 1, width
    while low < high:
        middle = (low + high) // 2
        if len(wrap(stack, text, size, middle, break_words, stroke)) <= count:
            high = middle
        else:
            low = middle + 1
    return wrap(stack, text, size, low, break_words, stroke)


def arrange(stack, lines, size, spacing, stroke=0):
    """Placements (x, baseline_y, piece, font) of lines centred on x = 0, and the ink box of the whole block."""
    step = round(size * spacing)
    placed, box = [], None
    for row, line in enumerate(lines):
        pieces, line_box = measure_line(stack, line, size, stroke)
        if not line_box:
            continue
        left, top, right, bottom = line_box
        shift, y = -round((left + right) / 2), row * step  # centre each line's ink, in whole pixels
        placed += [(x + shift, y, piece, font) for x, piece, font in pieces]
        line_box = (left + shift, y + top, right + shift, y + bottom)
        box = line_box if box is None else (min(box[0], line_box[0]), min(box[1], line_box[1]),
                                            max(box[2], line_box[2]), max(box[3], line_box[3]))
    return placed, box or (0, 0, 0, 0)


@lru_cache(maxsize=None)
def fit(stack, text, width, height, max_size, min_size, spacing, stroke=0):
    """Text at the largest font size that fits into width x height px: (placements, ink box, size).
    Lines are balanced; words are only broken between letters if nothing fits at min_size otherwise."""
    def attempt(size, break_words):
        lines = wrap(stack, text, size, width, break_words, stroke)
        placed, box = arrange(stack, lines, size, spacing, stroke)
        return (placed, box, lines) if box[2] - box[0] <= width and box[3] - box[1] <= height else None

    max_size = max(max_size, min_size)
    for break_words in (False, True):  # hyphenate long words only as a last resort
        if not attempt(min_size, break_words):
            continue
        low, high = min_size, max_size  # the largest size that fits (smaller text never needs more room)
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if attempt(middle, break_words) else (low, middle - 1)
        placed, box, lines = attempt(low, break_words)
        even = arrange(stack, balance(stack, text, low, width, break_words, stroke, len(lines)), low, spacing, stroke)
        if even[1][2] - even[1][0] <= width and even[1][3] - even[1][1] <= height:
            placed, box = even
        return placed, box, low
    warn(f"'{text}' is too long to fit, please shorten it")
    return (*arrange(stack, wrap(stack, text, min_size, width, True, stroke), min_size, spacing, stroke), min_size)


def column_parts(text):
    """A title split for the 5 columns: its 5 words, or else its 5 characters; None if neither works."""
    words = text.split()
    if len(words) == 5:
        return words
    chars = "".join(words)
    return list(chars) if len(chars) == 5 else None


# -------------------------------------------------------------- drawing ----

def color(value, name):
    """RGBA tuple from "#RRGGBB", "#RRGGBBAA", a colour name or [r, g, b(, a)]."""
    try:
        if isinstance(value, list) and len(value) in (3, 4) and all(type(v) is int and 0 <= v <= 255 for v in value):
            rgba = tuple(value)
        else:
            rgba = ImageColor.getrgb(value)
    except (ValueError, AttributeError, TypeError):
        raise ValueError(f"theme setting '{name}': invalid colour {value!r}") from None
    return rgba if len(rgba) == 4 else (*rgba, 255)


def luminance(rgb):
    """Relative luminance (WCAG) of a colour."""
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two colours: 1 (none) to 21 (black on white)."""
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def blend(rgba, rgb):
    """How a colour with alpha looks on an opaque colour, as an RGB tuple."""
    alpha = rgba[3] / 255 if len(rgba) > 3 else 1
    return tuple(round(b + (f - b) * alpha) for f, b in zip(rgba[:3], rgb[:3]))


def numbers(value, name, length=None):
    """Validate a list of numbers >= 0 (optionally of a given length)."""
    if (not isinstance(value, list) or not value or (length and len(value) != length) or not all(
            type(v) in (int, float) and finite(v) and v >= 0 for v in value)):
        raise ValueError(f"theme setting '{name}' must be a list of {length or 'one or more'} numbers >= 0")
    return value


def load_picture(file, name):
    """A picture file as an upright RGBA image."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # a big picture is fine
            with Image.open(user_path(file)) as img:
                img = ImageOps.exif_transpose(img)  # photos are often stored sideways
                if img.mode in ("I", "I;16", "I;16B", "I;16L", "I;16N"):  # 16-bit greyscale
                    img = img.convert("I").point(lambda v: v / 256).convert("L")
                return img.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError(f"theme setting '{name}': cannot open picture '{file}' ({e})") from None


def paint(card, mask, xy, fill):
    """Blend a colour into the card through a mask (an "L" image) whose top left corner is at xy."""
    if fill[3] < 255:
        mask = mask.point(lambda v, alpha=fill[3]: v * alpha // 255)
    x, y = xy
    card.paste(fill[:3], (x, y, x + mask.width, y + mask.height), mask)


def draw_string(card, draw, xy, text, font, fill, anchor="ls", stroke=0):
    """ImageDraw.text that also blends translucent colours (ImageDraw.text draws text fully opaque)."""
    if fill[3] == 255:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor, stroke_width=stroke)
    elif fill[3]:
        x, y = round(xy[0]), round(xy[1])
        left, top, right, bottom = font.getbbox(text, anchor=anchor, stroke_width=stroke)
        left, top, right, bottom = math.floor(left), math.floor(top), math.ceil(right), math.ceil(bottom)
        mask = Image.new("L", (max(1, right - left), max(1, bottom - top)))
        ImageDraw.Draw(mask).text((-left, -top), text, font=font, fill=255, anchor=anchor, stroke_width=stroke)
        paint(card, mask, (x + left, y + top), fill)


class Renderer:
    """Draws bingo cards in a theme at a resolution scale."""

    def __init__(self, theme, scale=1.0):
        self.theme, self.scale = theme, scale
        layout, title, text, icon = theme["layout"], theme["title"], theme["text"], theme["center_icon"]
        background, particles = theme["background"], theme["background"]["particles"]

        def px(value, visible=False):
            """Pixels at this scale; with `visible`, a setting > 0 stays at least 1 px (thin lines)."""
            return max(1, round(value * scale)) if visible and value > 0 else round(value * scale)

        def col(section, key):
            return color(theme[section][key], f"{section}.{key}")

        self.cell, self.line = px(layout["cell"]), px(layout["line_width"], visible=True)
        self.margin, self.padding = px(layout["margin"]), px(layout["padding"])
        self.title_text = clean(title["text"])
        self.header = px(layout["header"]) if self.title_text.strip() else 0
        if self.cell - 2 * self.padding < 8:
            raise ValueError("theme settings 'layout.cell' and 'layout.padding' leave no room for text")
        self.grid = 5 * self.cell + 6 * self.line
        self.size = (self.grid + 2 * self.margin, self.header + self.grid + 2 * self.margin)
        if self.size[0] * self.size[1] > MAX_PIXELS:
            raise ValueError(f"a card would be {self.size[0]} x {self.size[1]} px, that is too large "
                             "(check the theme's layout settings and --scale)")
        self.text_sizes = (max(1, px(text["min_size"])), max(1, px(text["max_size"])))
        if text["min_size"] > text["max_size"]:
            raise ValueError("theme setting 'text.min_size' is larger than 'text.max_size'")
        self.outline = px(title["outline_width"], visible=True)

        self.background = col("background", "color")
        self.line_color, self.cell_color = col("grid", "line_color"), col("grid", "cell_color")
        self.center_color = col("grid", "center_color")
        self.text_color, self.center_text_color = col("text", "color"), col("text", "center_color")
        self.title_color, self.icon_color = col("title", "color"), col("center_icon", "color")
        self.outline_color = col("title", "outline_color") if title["outline_color"] is not None else None
        self.band_color = col("title", "band_color") if title["band_color"] is not None else None
        self.cell_radius = px(theme["grid"]["cell_radius"])
        self.title_parts = column_parts(self.title_text) if title["columns"] else None
        if title["columns"] and self.header and not self.title_parts:
            warn("'title.columns' needs a title of 5 letters or 5 words, drawing it as one line")

        self.title_fonts = font_stack(title["font"], "title.font")
        self.text_fonts = font_stack(text["font"], "text.font")
        self.icon_fonts = font_stack(icon["font"], "center_icon.font")
        self.particle_fonts = font_stack(particles["font"], "background.particles.font")
        self.icon_text = clean(icon["text"]) if icon["text"].strip() else ""
        for stack, name, used in ((self.title_fonts, "title.font", self.header), (self.text_fonts, "text.font", True),
                                  (self.particle_fonts, "background.particles.font", particles["chars"])):
            if used and resolve_font(*stack[0]) is None:
                warn(f"font '{stack[0][0]}' ({name}) not found or not a font file, using a fallback font")
        if self.icon_text and not icon["image"] and resolve_font(*self.icon_fonts[0]) is None:
            warn(f"font '{self.icon_fonts[0][0]}' (center_icon.font) not found or not a font file, "
                 "the centre icon is left out")  # a fallback font would draw the wrong symbol
            self.icon_text = ""

        if particles["count"]:
            sizes = numbers(particles["sizes"], "background.particles.sizes")
            if not sum(numbers(particles["weights"], "background.particles.weights", len(sizes))):
                raise ValueError("theme setting 'background.particles.weights' must not be all 0")
            low, high = numbers(particles["opacity"], "background.particles.opacity", 2)
            if not low <= high <= 1:
                raise ValueError("theme setting 'background.particles.opacity' must be [min, max] within 0..1")
            colors = particles["colors"]
            if not isinstance(colors, list) or not colors:
                raise ValueError("theme setting 'background.particles.colors' must be a list of colours")
            self.particle_colors = [color(c, "background.particles.colors") for c in colors]
            if particles["shape"] not in ("circle", "square"):
                raise ValueError("theme setting 'background.particles.shape' must be \"circle\" or \"square\"")

        self.base = Image.new("RGB", self.size, self.background[:3])  # the background before particles
        if background["gradient_to"] is not None:
            bottom = Image.new("RGB", self.size, col("background", "gradient_to")[:3])
            self.base = Image.composite(bottom, self.base, Image.linear_gradient("L").resize(self.size))
        if background["image"]:
            picture = ImageOps.fit(load_picture(background["image"], "background.image"), self.size,
                                   Image.Resampling.LANCZOS)
            self.base.paste(picture, (0, 0), picture)
        self.icon_image = None
        if icon["image"]:
            box = max(1, round(self.cell * icon["size"]))
            picture = ImageOps.contain(load_picture(icon["image"], "center_icon.image"), (box, box),
                                       Image.Resampling.LANCZOS)
            if icon["opacity"] < 1:
                picture.putalpha(picture.getchannel("A").point(lambda a: round(a * icon["opacity"])))
            self.icon_image = picture

        # In the bingo app a checked field takes the look of the centre field: its colour and text colour. Where
        # the centre's text colour is made for the centre's picture (not readable on the plain centre colour),
        # the first readable colour of the theme is used instead.
        self.ground = self.base.resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))  # average background
        cell, lit = blend(self.cell_color, self.ground), blend(self.center_color, self.ground)
        self.mark_color = self.center_color
        if contrast(lit, cell) < 1.3 and math.dist(lit, cell) < 60:  # a centre like the other fields: invert
            self.mark_color, lit = self.text_color, blend(self.text_color, self.ground)
        candidates = [self.center_text_color, self.text_color, self.title_color, self.outline_color,
                      self.line_color, self.cell_color, (255, 255, 255, 255), (0, 0, 0, 255)]
        self.mark_text_color = next(c for c in candidates if c is not None and c[3] >= 128 and (
            contrast(blend(c, lit), lit) >= 3 or c[:3] in ((255, 255, 255), (0, 0, 0))
            and contrast(c, lit) >= max(contrast((255, 255, 255), lit), contrast((0, 0, 0), lit))))

    def field_box(self, i):
        """Pixel box (x0, y0, x1, y1) of field i (0-24, row by row)."""
        row, col = divmod(i, 5)
        x = self.margin + self.line + col * (self.cell + self.line)
        y = self.margin + self.header + self.line + row * (self.cell + self.line)
        return x, y, x + self.cell - 1, y + self.cell - 1

    def render(self, fields, rng, checked=None):
        """Image of one card; `rng` drives the background particles. With `checked` (field indices 0-24, row by
        row) the card is drawn as in the bingo app: checked fields in the look of the centre field, which is
        itself drawn like the other fields when it is not checked."""
        lit = {12} if checked is None else set(checked)
        card = self.base.copy()
        draw = ImageDraw.Draw(card, "RGBA")  # "RGBA" blends translucent shapes
        self.draw_particles(card, draw, rng)
        self.draw_grid(card, draw, lit)
        if self.header:
            self.draw_title(card, draw)
        inner, spacing = self.cell - 2 * self.padding, self.theme["text"]["line_spacing"]
        for i, text in enumerate(fields):
            x0, y0, _, _ = self.field_box(i)
            center = (x0 + self.cell / 2, y0 + self.cell / 2)
            if i not in lit:
                color = self.text_color
            elif i == 12:
                self.draw_icon(card, draw, center)
                color = self.center_text_color
            else:
                color = self.mark_text_color
            self.draw_text(card, draw, self.text_fonts, text, center, (inner, inner), self.text_sizes, spacing, color)
        return card

    def draw_lines(self, card, draw, lines):
        """Frame the fields of complete rows, columns and diagonals (tuples of 5 field indices), for the app."""
        width = max(2, round(self.cell * 0.045))
        inset = width // 2 + max(1, round(self.cell * 0.035))
        radius = max(0, self.cell_radius - inset)
        for i in sorted({i for line in lines for i in line}):
            x0, y0, x1, y1 = self.field_box(i)
            draw.rounded_rectangle((x0 + inset, y0 + inset, x1 - inset, y1 - inset), radius,
                                   outline=self.center_text_color if i == 12 else self.mark_text_color, width=width)

    def render_banner(self, card, subtitle=""):
        """The bingo announcement of the app: the card faded into its background, the theme's title big over it."""
        out = Image.blend(card, self.base, 0.8)
        draw = ImageDraw.Draw(out, "RGBA")
        title = self.theme["title"]
        text = self.title_text if self.title_text.strip() else "BINGO"
        spacing, height = title["line_spacing"], round(self.cell * 1.8)
        middle = (self.size[0] / 2, self.size[1] / 2 - (self.cell * 0.3 if subtitle else 0))
        if self.band_color:  # the title stands on its band, as in the header
            draw.rectangle((self.margin, middle[1] - height * 0.62, self.margin + self.grid - 1,
                            middle[1] + height * 0.62), fill=self.band_color)
        size = max(1, round(title["size"] * self.scale * 1.5))
        header_size = fit(self.title_fonts, text, self.grid, max(1, round((self.header or self.cell) * 0.8)),
                          max(1, round(title["size"] * self.scale)), 1, spacing, self.outline)[2]
        banner_size = fit(self.title_fonts, text, self.grid, height, size, 1, spacing, self.outline)[2]
        outline = round(self.outline * banner_size / header_size) if self.outline else 0  # as thick as in the header
        self.draw_text(out, draw, self.title_fonts, text, middle, (self.grid, height), (1, size), spacing,
                       self.title_color, outline, self.outline_color)
        if subtitle:  # below the title, on the faded card
            ground = blend((*self.ground, 255), self.ground)
            colours = [c for c in (self.title_color, self.outline_color, self.text_color, self.line_color,
                                   self.center_color) if c is not None and c[3] >= 128]
            colour = max(colours, key=lambda c: contrast(blend(c, ground), ground))
            self.draw_text(out, draw, self.text_fonts, subtitle,
                           (self.size[0] / 2, middle[1] + height * 0.62 + self.cell * 0.34),
                           (self.grid, round(self.cell * 0.42)), (1, round(self.cell * 0.36)), 1.0, colour)
        return out

    def draw_particles(self, card, draw, rng, area=None):
        """Random dots or characters; `area` = (width, height) to fill instead of the card (same density)."""
        p = self.theme["background"]["particles"]
        size = area or self.size
        count = int(p["count"]) if not area else round(p["count"] * size[0] * size[1] / (self.size[0] * self.size[1]))
        for _ in range(count):
            x, y = rng.random() * size[0], rng.random() * size[1]
            d = max(1, round(rng.choices(p["sizes"], p["weights"])[0] * self.scale))
            r, g, b, a = rng.choice(self.particle_colors)
            fill = (r, g, b, round(a * rng.uniform(*p["opacity"])))
            if p["chars"]:
                char = rng.choice(p["chars"])
                draw_string(card, draw, (x, y), char, get_font(font_for(self.particle_fonts, char), d), fill, "mm")
            elif d <= 2:
                draw.rectangle((int(x), int(y), int(x) + d - 1, int(y) + d - 1), fill=fill)
            elif p["shape"] == "square":
                x0, y0 = round(x - d / 2), round(y - d / 2)
                draw.rectangle((x0, y0, x0 + d - 1, y0 + d - 1), fill=fill)
            else:
                draw.ellipse((x - d / 2, y - d / 2, x + d / 2, y + d / 2), fill=fill)

    def draw_grid(self, card, draw, lit=frozenset({12})):
        """Grid lines and fields; the fields in `lit` get the centre colour (normally just the centre)."""
        left, top, step = self.margin, self.margin + self.header, self.cell + self.line
        if self.line:  # horizontal lines across the grid, vertical ones only between them (no overlaps)
            for k in range(6):
                y = top + k * step
                draw.rectangle((left, y, left + self.grid - 1, y + self.line - 1), fill=self.line_color)
                for row in range(5):
                    x, y0 = left + k * step, top + self.line + row * step
                    draw.rectangle((x, y0, x + self.line - 1, y0 + self.cell - 1), fill=self.line_color)
        corners = None
        if self.cell_radius and self.line and self.line_color[3]:  # the corners next to rounded fields are grid
            corners = Image.new("L", (self.cell, self.cell), 255)
            ImageDraw.Draw(corners).rounded_rectangle((0, 0, self.cell - 1, self.cell - 1), self.cell_radius, 0)
        for i in range(25):
            box = self.field_box(i)
            fill = (self.center_color if i == 12 else self.mark_color) if i in lit else self.cell_color
            if corners:
                paint(card, corners, box[:2], self.line_color)
            if self.cell_radius:
                draw.rounded_rectangle(box, radius=self.cell_radius, fill=fill)
            else:
                draw.rectangle(box, fill=fill)

    def draw_title(self, card, draw):
        title = self.theme["title"]
        if self.band_color:  # a coloured band directly above the grid, title centred in it
            draw.rectangle((self.margin, self.margin, self.margin + self.grid - 1, self.margin + self.header - 1),
                           fill=self.band_color)
            center_y = self.margin + self.header / 2
        else:  # title centred between the top edge and the grid
            center_y = (self.margin + self.header) / 2
        size, height = max(1, round(title["size"] * self.scale)), round(self.header * 0.8)
        spacing, style = title["line_spacing"], (self.title_color, self.outline, self.outline_color)
        if self.title_parts:  # one part above each column, all in the same font size and on one baseline
            size = min(fit(self.title_fonts, part, self.cell, height, size, 1, spacing, self.outline)[2]
                       for part in self.title_parts)
            parts = [fit(self.title_fonts, part, self.cell, height, size, 1, spacing, self.outline)
                     for part in self.title_parts]
            top, bottom = min(box[1] for _, box, _ in parts), max(box[3] for _, box, _ in parts)
            for col, (placed, (left, _, right, _), _) in enumerate(parts):
                x = self.margin + self.line + col * (self.cell + self.line) + self.cell / 2
                self.paint_text(card, draw, placed, x - (left + right) / 2, center_y - (top + bottom) / 2, *style)
        else:
            self.draw_text(card, draw, self.title_fonts, self.title_text, (self.size[0] / 2, center_y),
                           (self.grid, height), (1, size), spacing, *style)

    def draw_icon(self, card, draw, center):
        icon = self.theme["center_icon"]
        if self.icon_image:
            w, h = self.icon_image.size
            card.paste(self.icon_image, (round(center[0] - w / 2), round(center[1] - h / 2)), self.icon_image)
        elif self.icon_text:
            box = max(1, round(self.cell * icon["size"]))
            self.draw_text(card, draw, self.icon_fonts, self.icon_text, center, (box, box), (1, 2 * box), 1.0,
                           self.icon_color)

    def draw_text(self, card, draw, stack, text, center, box, sizes, spacing, fill, stroke=0, stroke_fill=None):
        """Draw text as large as fits into box (w, h), with its ink centred on `center`."""
        placed, (left, top, right, bottom), _ = fit(stack, text, box[0], box[1], sizes[1], sizes[0], spacing, stroke)
        self.paint_text(card, draw, placed, center[0] - (left + right) / 2, center[1] - (top + bottom) / 2,
                        fill, stroke, stroke_fill)

    def paint_text(self, card, draw, placed, dx, dy, fill, stroke=0, stroke_fill=None):
        """Draw arranged text moved by (dx, dy): the outline first, then the letters."""
        dx, dy = round(dx), round(dy)  # whole pixels keep pixel fonts crisp
        layers = [(stroke, stroke_fill), (0, fill)] if stroke and stroke_fill not in (None, fill) else [(stroke, fill)]
        for width, colour in layers:
            for x, y, piece, font in placed:
                draw_string(card, draw, (x + dx, y + dy), piece, font, colour, stroke=width)


# ---------------------------------------------------------------- output ---

CARD_IMAGE = re.compile(r"bingo_\d+\.png")
EXPORT_JSON = "bingos.json"


def rows_of(fields):
    """The 25 texts of a card as 5 rows of 5."""
    return [list(fields[row * 5:row * 5 + 5]) for row in range(5)]


def export_data(cards, source, seed, theme=None, images=None, size=None, numbers=None, checked=None):
    """Export data of cards (lists of 25 texts): the content of bingos.json, and of the data in a card image."""
    data = {"source": str(source), "seed": seed, "center": cards[0][12]}
    if theme:
        data["theme"] = theme
    if images:
        data["image_size"] = list(size)
    data["cards"] = []
    for k, fields in enumerate(cards):
        card = {"number": numbers[k] if numbers else k + 1}
        if images:
            card["image"] = images[k]
        card["rows"] = rows_of(fields)
        if checked:
            card["checked"] = sorted(checked[k])
        data["cards"].append(card)
    return data


def export_json(path, cards, source, seed, theme=None, images=None, size=None):
    """Write all cards (5 rows of 5 texts each) to a JSON file."""
    data = export_data(cards, source, seed, theme, images, size)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def png_info(data):
    """PNG metadata with the export data of a card, so that the image can be opened in the bingo app."""
    info = PngImagePlugin.PngInfo()
    info.add_itxt(PNG_KEY, json.dumps(data, ensure_ascii=False, separators=(",", ":")), zip=True)
    return info


def is_export(path):
    """Whether a FILE argument names an export (a card image, a JSON file or a folder) rather than a txt file."""
    return path.is_dir() or path.suffix.lower() in (".png", ".json")


def card_fields(rows, name):
    """The 25 texts of a card from the "rows" of an export (5 lists of 5 texts)."""
    if not (isinstance(rows, list) and len(rows) == 5 and all(
            isinstance(row, list) and len(row) == 5 and all(isinstance(text, str) for text in row) for row in rows)):
        raise ValueError(f"{name}: \"rows\" must be 5 lists of 5 texts")
    return [clean(text) for row in rows for text in row]


def parse_export(data, name):
    """The cards and settings in export data (see export_data)."""
    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, list) or not cards:
        raise ValueError(f"{name} is not a bingo export of bingo.py (it has no \"cards\")")
    deck = {"cards": [], "theme": None, "seed": None, "source": None}
    for k, card in enumerate(cards, 1):
        if not isinstance(card, dict):
            raise ValueError(f"{name}: card {k} is not a JSON object {{...}}")
        number = card.get("number") if type(card.get("number")) is int else k
        checked = card.get("checked")  # saved by the app; None: not played yet
        deck["cards"].append({"number": number, "fields": card_fields(card.get("rows"), f"{name}, card {number}"),
                              "image": card.get("image") if isinstance(card.get("image"), str) else None,
                              "checked": {i for i in checked if type(i) is int and 0 <= i < 25}
                              if isinstance(checked, list) else None})
    for key in ("theme", "source"):
        if isinstance(data.get(key), str) and data[key].strip():
            deck[key] = data[key]
    if type(data.get("seed")) is int:
        deck["seed"] = data["seed"]
    return deck


def read_card_image(path):
    """The export data in a card image saved by bingo.py (or, for an older image, in the bingos.json next to it)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)  # a big card is fine, pixels are not read
            with Image.open(path) as img:
                raw = img.info.get(PNG_KEY)  # PNG text before the pixel data (where bingo.py puts it)
                if raw is None and img.format == "PNG":
                    raw = img.text.get(PNG_KEY)  # other programs may move it behind the pixels
    except (OSError, Image.DecompressionBombError) as e:
        raise ValueError(f"cannot open {path.name} ({e})") from None
    if raw is None:
        sibling = path.with_name(EXPORT_JSON)
        try:
            deck = parse_export(json.loads(sibling.read_text(encoding="utf-8-sig")), sibling.name)
        except (OSError, ValueError):
            deck = None
        if deck:
            deck["cards"] = [card for card in deck["cards"] if card["image"] == path.name]
            if deck["cards"]:
                return deck
        raise ValueError(f"{path.name} contains no bingo data: it was made by an older version of bingo.py, or another "
                         "program saved it again. Open the bingos.json of the same run, or make the cards again.")
    try:
        return parse_export(json.loads(raw), path.name)
    except json.JSONDecodeError:
        raise ValueError(f"{path.name}: the bingo data in it is damaged") from None


def read_export(path):
    """The cards of an exported bingo: {"cards": [{"number", "fields", "image", "checked"}, ...], "theme", "seed",
    "source", "path"}. `path` is a card image, a bingos.json or a folder with them."""
    path = user_path(path)
    if path.is_dir():
        if (path / EXPORT_JSON).is_file():
            return read_export(path / EXPORT_JSON)
        decks, problems = [], []
        for image in sorted(p for p in path.iterdir() if CARD_IMAGE.fullmatch(p.name)):
            try:
                decks.append(read_card_image(image))
            except ValueError as e:
                problems.append(str(e))
        if not decks:
            raise ValueError(problems[0] if problems else
                             f"{path} contains no exported bingo ({EXPORT_JSON} or bingo_NN.png card images)")
        deck = decks[0]
        deck["cards"] = sorted((card for d in decks for card in d["cards"]), key=lambda card: card["number"])
    elif path.suffix.lower() == ".json":
        try:
            data = json.loads(path.read_bytes().decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise ValueError(f"{path.name}: not saved as UTF-8 text") from None
        except json.JSONDecodeError as e:
            raise ValueError(f"{path.name}: invalid JSON ({e})") from None
        deck = parse_export(data, path.name)
    elif path.suffix.lower() == ".png":
        deck = read_card_image(path)
    else:
        raise ValueError(f"{path.name} is not an exported bingo (a .png card image or a .json file)")
    deck["path"] = path
    return deck


def export_theme(deck):
    """The theme an export was made with, if it can be found: a built-in theme or NAME.json next to the export."""
    name = deck.get("theme")
    if not name:
        return None
    folder = deck["path"] if deck["path"].is_dir() else deck["path"].parent
    for ref in (name, str(folder / f"{name}.json")):
        try:
            find_theme(ref)
            return ref
        except ValueError:
            pass
    return None


def tidy_output(folder, images, cards, json_written):
    """After saving new card images: delete files of an earlier run, so that the folder holds one set of cards.
    Card images that were not overwritten go, and so does a bingos.json that describes other cards."""
    old = [p for p in folder.iterdir() if CARD_IMAGE.fullmatch(p.name) and p.name not in images and p.is_file()]
    old_json = folder / "bingos.json"
    if not json_written and old_json.is_file():
        try:
            same = [sum(card["rows"], []) for card in json.loads(old_json.read_text(encoding="utf-8"))["cards"]] == cards
        except (OSError, ValueError, KeyError, TypeError):
            same = False
        if not same:
            old.append(old_json)
    removed = 0
    for path in old:
        try:
            path.unlink()
            removed += 1
        except OSError as e:
            warn(f"could not delete {path} of an earlier run ({e})")
    if removed:
        print(f"Removed {removed} file(s) of an earlier run from {folder}")


def dump_theme(theme, target):
    """Save all settings of a theme as JSON in a new file, or print them for '-'."""
    text = json.dumps(theme, ensure_ascii=False, indent=2) + "\n"
    if target == "-":
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer:  # UTF-8 even when redirected to a file on Windows
            sys.stdout.flush()
            buffer.write(text.encode("utf-8"))
            buffer.flush()
        else:
            print(text, end="")
        return
    if not target:
        raise ValueError("--dump-theme needs a file name (or '-')")
    path = user_path(target)
    try:
        with path.open("x", encoding="utf-8") as f:  # "x": never overwrite an existing file
            f.write(text)
    except FileExistsError:
        raise ValueError(f"{path} already exists, nothing was overwritten. Please choose a new file name.") from None
    print(f"Saved {path}")


def scale_type(value):
    try:
        scale = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if not SCALE_RANGE[0] <= scale <= SCALE_RANGE[1]:
        raise argparse.ArgumentTypeError(f"must be between {SCALE_RANGE[0]} and {SCALE_RANGE[1]}")
    return scale


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Generate different 5x5 bingo cards as PNG images and/or JSON, "
                                                 "and play them on screen.",
                                     epilog="Themes are JSON files - see README.md for all settings.")
    parser.add_argument("file", nargs="?", type=user_path, default=HERE / "bingoContent.txt",
                        help="txt file with the fields separated by ';', the first one goes in the middle "
                             "(default: bingoContent.txt next to this script); with --play also an exported card "
                             f"image, a {EXPORT_JSON} or a folder with them")
    parser.add_argument("-n", "--count", type=int, help="number of cards (asked for if omitted)")
    parser.add_argument("-o", "--out", type=user_path, default=HERE / "bingos",
                        help="output folder (default: bingos/ next to this script); "
                             "card files of an earlier run in it are replaced")
    parser.add_argument("-t", "--theme",
                        help=f"built-in theme name or a theme .json file (default: {DEFAULT_THEME}; "
                             "when playing an exported card: the theme it was made with)")
    parser.add_argument("-s", "--scale", type=scale_type, default=1.0,
                        help="resolution factor, e.g. 2 or 3 for print quality (default: 1)")
    parser.add_argument("-f", "--format", choices=("png", "json", "both"), default="png",
                        help="export PNG images, a JSON file or both (default: png)")
    parser.add_argument("--seed", type=int, help="random seed: same seed + same txt file = same cards")
    parser.add_argument("-p", "--play", action="store_true",
                        help="open the cards in the bingo app to play them on screen: click the fields you have, "
                             "the app tells you when you have a bingo")
    parser.add_argument("--list-themes", action="store_true", help="show the built-in themes and exit")
    parser.add_argument("--dump-theme", metavar="FILE",
                        help="save all settings of the chosen theme in a new JSON file ('-' prints them) and exit")
    return parser.parse_args(argv)


def play(deck, theme_ref, note=None):
    """Open the bingo app (bingo_app.py next to this file) with the cards of a deck (see read_export)."""
    sys.modules.setdefault("bingo", sys.modules[__name__])  # bingo_app imports this file as "bingo"
    try:
        import bingo_app
    except ImportError as e:
        raise ValueError(f"cannot load the bingo app ({e})") from None
    bingo_app.run(deck, theme_ref, note)


def play_export(args):
    """--play with an exported card, bingos.json or folder: open its cards in the app."""
    deck = read_export(args.file)
    ignored = [option for option, value in (("-n", args.count), ("--seed", args.seed), ("-s", args.scale != 1.0),
                                            ("-f", args.format != "png"), ("-o", args.out != HERE / "bingos"))
               if value not in (None, False)]
    if ignored:
        print(f"Note: {', '.join(ignored)} only matter when making new cards, ignored.", file=sys.stderr)
    theme_ref, note = args.theme, None
    if not theme_ref:
        theme_ref = export_theme(deck)
        if theme_ref is None:
            if deck["theme"]:
                note = f"Theme '{deck['theme']}' of this bingo was not found, showing '{DEFAULT_THEME}'."
                warn(note)
            theme_ref = DEFAULT_THEME
    load_theme(theme_ref)  # a broken theme is reported here, before a window opens
    count = len(deck["cards"])
    print(f"Opening {count} card{'s' if count > 1 else ''} from {deck['path']} in the bingo app, "
          f"theme '{Path(theme_ref).stem}'")
    play(deck, theme_ref, note)


def main(argv=None):
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # a console that lacks a character shows '?' instead of crashing
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        if args.list_themes:
            for name in builtin_themes():
                try:
                    description = load_theme(name)["description"]
                except (OSError, ValueError) as e:
                    description = f"(broken: {e})"
                print(f"{name:12} {description}")
            return
        theme_ref = args.theme or DEFAULT_THEME
        if args.dump_theme is not None:
            dump_theme(load_theme(theme_ref), args.dump_theme)
            return
        if is_export(args.file):
            if not args.play:
                if not args.file.exists():
                    raise ValueError(f"{args.file} not found")
                what = "a folder" if args.file.is_dir() else "an exported bingo"
                raise ValueError(f"{args.file} is {what}, not a txt file with fields. To play its cards:\n"
                                 f"    python3 bingo.py --play \"{args.file}\"")
            play_export(args)
            return
        theme = load_theme(theme_ref)
        center, pool = check_entries(read_entries(args.file))  # find problems before asking for the count
        if args.out.exists() and not args.out.is_dir():
            raise ValueError(f"the output folder {args.out} is a file")
        renderer = Renderer(theme, args.scale) if args.format != "json" else None
        count = args.count if args.count is not None else ask_count()
        if count < 1:
            raise ValueError("the number of cards must be at least 1")
        cards = make_cards(center, pool, count, random.Random(args.seed))

        args.out.mkdir(parents=True, exist_ok=True)
        images, theme_name = [], Path(theme_ref).stem
        if renderer:
            print(f"Rendering {count} card(s) at {renderer.size[0]} x {renderer.size[1]} px, theme '{theme_name}'")
            digits = max(2, len(str(count)))
            for number, fields in enumerate(cards, 1):
                path = args.out / f"bingo_{number:0{digits}d}.png"
                rng = random.Random(f"{args.seed}-{number}") if args.seed is not None else random.Random()
                data = export_data([fields], args.file.name, args.seed, theme_name, [path.name], renderer.size,
                                   [number])  # the file name only: card images get passed around
                renderer.render(fields, rng).save(path, pnginfo=png_info(data))
                images.append(path.name)
                print(f"Saved {path}")
        if args.format != "png":
            path = args.out / EXPORT_JSON
            export_json(path, cards, args.file, args.seed, theme_name, images, renderer.size if renderer else None)
            print(f"Saved {path}")
        if renderer:
            tidy_output(args.out, images, cards, json_written=args.format != "png")
        if args.play:
            exported = args.out / (EXPORT_JSON if args.format != "png" else images[0] if count == 1 else "")
            deck = {"cards": [{"number": number, "fields": fields, "image": None, "checked": None}
                              for number, fields in enumerate(cards, 1)],
                    "theme": theme_name, "seed": args.seed, "source": args.file.name, "path": exported}
            print("Opening the bingo app")
            play(deck, theme_ref)
    except (OSError, ValueError, OverflowError) as e:
        sys.exit(f"Error: {e}")
    except KeyboardInterrupt:
        sys.exit("\nAborted.")


if __name__ == "__main__":
    main()
