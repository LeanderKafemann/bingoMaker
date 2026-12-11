#!/usr/bin/env python3
"""The bingo app of bingoMaker: play a bingo card on screen.

Click a field when it happens. When a row, a column or a diagonal is complete, the app tells you: BINGO!
Start it through bingo.py:

    python3 bingo.py -n 1 --play                  # make a new card (as usual) and play it
    python3 bingo.py --play bingos/bingo_03.png   # play an exported card image
    python3 bingo.py --play bingos/bingos.json    # ... or the cards of a JSON export (or of a folder)
    python3 bingo_app.py bingos/bingo_03.png      # the same as bingo.py --play ...

The card is drawn in its theme, or in the one chosen with -t or in the Theme menu. Checks are saved
automatically for every card, so a card opens with its checks the next time.
Needs Pillow and Tkinter (part of Python, but on Linux sometimes a separate package; see README.md).
"""

import hashlib
import json
import math
import os
import random
import sys
import traceback
from datetime import datetime
from pathlib import Path

import bingo
from PIL import Image, ImageDraw, ImageFilter

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox
    from tkinter import font as tkfont
except ImportError:  # reported by run(), with how to install it
    tk = None
try:
    from PIL import ImageTk
except ImportError:
    ImageTk = None

APP_NAME = "Bingo"
LINES = ([tuple(range(row * 5, row * 5 + 5)) for row in range(5)]          # rows
         + [tuple(range(col, 25, 5)) for col in range(5)]                   # columns
         + [(0, 6, 12, 18, 24), (4, 8, 12, 16, 20)])                        # diagonals
QUANTUM = 64          # card scales are multiples of 1/64, so that small window changes reuse a rendered card
MIN_SCALE = 0.2
BANNER_MS = 3200      # how long the bingo announcement stays
FADE_STEPS = 6


def complete_lines(checked):
    """The rows, columns and diagonals whose 5 fields are all checked."""
    return [line for line in LINES if checked.issuperset(line)]


def line_name(line):
    k = LINES.index(line)
    return f"row {k + 1}" if k < 5 else f"column {k - 4}" if k < 10 else "diagonal"


def describe(lines):
    """"row 2", "row 2 and diagonal", "row 2, column 3 and diagonal"."""
    names = [line_name(line) for line in lines]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


# ------------------------------------------------------------ progress ----

def state_dir():
    """Where the app keeps its state: the usual place on Windows, macOS and Linux."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_STATE_HOME", "")
        base = base if os.path.isabs(base) else Path.home() / ".local" / "state"
    return Path(base) / "bingoMaker"


class Progress:
    """The checked fields of every card played, in a small JSON file, so that a card reopens with its checks.
    A card is recognised by its texts, whether it is opened as a card image, from a bingos.json or in any theme."""

    LIMIT = 1000  # cards remembered; the ones played longest ago are forgotten first

    def __init__(self, path):
        self.path, self.error = path, None

    @staticmethod
    def key(fields):
        return hashlib.sha256("\x1f".join(fields).encode("utf-8")).hexdigest()[:24]

    def read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # not there yet, unreadable or damaged: start afresh
            return {}
        cards = data.get("cards") if isinstance(data, dict) else None
        return cards if isinstance(cards, dict) else {}

    def load(self, fields):
        """(checked fields, time of the last change) of a card, or None if it was never played."""
        entry = self.read().get(self.key(fields))
        if not isinstance(entry, dict) or not isinstance(entry.get("checked"), list):
            return None
        checked = {i for i in entry["checked"] if type(i) is int and 0 <= i < 25}
        return checked, entry.get("updated") if isinstance(entry.get("updated"), str) else None

    def save(self, fields, checked):
        cards = self.read()  # read again: another window may have saved other cards meanwhile
        cards[self.key(fields)] = {"checked": sorted(checked), "updated": datetime.now().isoformat(timespec="seconds")}
        if len(cards) > self.LIMIT:
            newest = sorted(cards, key=lambda k: str(cards[k].get("updated", "")), reverse=True)[:self.LIMIT]
            cards = {k: cards[k] for k in newest}
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({"version": 1, "cards": cards}, indent=1) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)  # all or nothing, even if the computer crashes
            self.error = None
        except OSError as e:
            self.error = f"{e.strerror or e} ({self.path})"


# -------------------------------------------------------------- colours ----

def luminance(rgb):
    def channel(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(v) for v in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    """WCAG contrast ratio of two colours (1 to 21)."""
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(a, b, t):
    return tuple(round(a[k] + (b[k] - a[k]) * t) for k in range(3))


def over(rgba, rgb):
    """A colour with alpha as it looks on an opaque colour."""
    return mix(rgb, rgba[:3], rgba[3] / 255 if len(rgba) > 3 else 1)


def hex_color(rgb):
    return "#{:02x}{:02x}{:02x}".format(*rgb[:3])


class Palette:
    """Colours of the window around the card, taken from the theme."""

    def __init__(self, theme):
        def col(section, key):
            return bingo.color(theme[section][key], f"{section}.{key}")

        background = theme["background"]
        self.top = col("background", "color")[:3]
        self.bottom = col("background", "gradient_to")[:3] if background["gradient_to"] is not None else self.top
        self.bar = self.bottom  # the bar continues the background below the card
        colours = [col("title", "color"), col("text", "color"), col("grid", "line_color"), col("grid", "center_color")]
        if theme["title"]["outline_color"] is not None:
            colours.insert(1, col("title", "outline_color"))
        visible = [over(c, self.bar) for c in colours if c[3] > 64]
        self.fg = next((c for c in visible if contrast(c, self.bar) >= 4.5),
                       max(((255, 255, 255), (20, 20, 20)), key=lambda c: contrast(c, self.bar)))
        self.button = mix(self.bar, self.fg, 0.14)
        self.button_hover = mix(self.bar, self.fg, 0.28)
        self.faint = mix(self.bar, self.fg, 0.45)
        confetti = [over(c, self.top) for c in colours if c[3] > 64]
        particles = background["particles"]
        if particles["count"] and isinstance(particles["colors"], list):
            for c in particles["colors"]:
                try:
                    confetti.append(bingo.color(c, "background.particles.colors")[:3])
                except ValueError:
                    pass
        confetti = [c for c in dict.fromkeys(confetti) if contrast(c, self.top) >= 1.6]
        self.confetti = [hex_color(c) for c in confetti] or ["#ffffff", "#ffd700", "#ff4f6d", "#4fc3f7"]


# ------------------------------------------------------------------ app ----

class App:
    def __init__(self, root, deck, theme_ref, note=None):
        self.root = root
        self.aqua = root.tk.call("tk", "windowingsystem") == "aqua"
        self.progress = Progress(state_dir() / "progress.json")
        self.renderers = {}           # (theme ref, scale) -> bingo.Renderer
        self.timers = {}              # name -> Tk "after" id
        self.scale, self.origin = None, (0, 0)
        self.canvas_size = (0, 0)
        self.card_image = self.banner = None
        self.card_photo = self.backdrop_photo = self.icon_photo = None
        self.hover = self.focus = None
        self.checked, self.complete, self.undo = set(), set(), []
        self.confetti = []
        self.status_note = None
        self.theme_var = tk.StringVar(master=root)
        self.fullscreen = False
        self.build()
        self.apply_theme(theme_ref)
        self.set_deck(deck)
        self.size_window()
        if note:
            self.note(note, 8000)

    # ------------------------------------------------------------ widgets

    def build(self):
        root = self.root
        root.title(APP_NAME)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        if self.aqua:
            root.createcommand("tk::mac::Quit", self.quit)
        base = tkfont.nametofont("TkDefaultFont").actual()
        size = abs(base["size"]) or 10
        self.font = tkfont.Font(root, family=base["family"], size=size + 1)
        self.bold = tkfont.Font(root, family=base["family"], size=size + 2, weight="bold")

        self.canvas = tk.Canvas(root, highlightthickness=0, borderwidth=0, cursor="")
        self.canvas.pack(side="top", fill="both", expand=True)
        self.backdrop_item = self.canvas.create_image(0, 0, anchor="nw")
        self.card_item = self.canvas.create_image(0, 0, anchor="nw")

        self.bar = tk.Frame(root, borderwidth=0, highlightthickness=0)
        self.bar.pack(side="bottom", fill="x")
        self.prev_button = self.button("‹", self.previous_card)
        self.card_label = tk.Label(self.bar, font=self.font, padx=4)
        self.next_button = self.button("›", self.next_card)
        self.status = tk.Label(self.bar, font=self.bold, anchor="center", padx=8, pady=7)
        self.undo_button = self.button("Undo", self.undo_last)
        self.clear_button = self.button("Clear", self.clear_card)
        self.status.grid(row=0, column=3, sticky="ew")
        self.undo_button.grid(row=0, column=4, padx=(0, 4), pady=6)
        self.clear_button.grid(row=0, column=5, padx=(0, 8), pady=6)
        self.bar.columnconfigure(3, weight=1)

        self.build_menu()
        self.canvas.bind("<Configure>", lambda e: self.later("layout", 60, self.layout))
        self.canvas.bind("<Motion>", self.on_motion)
        self.canvas.bind("<Leave>", lambda e: self.set_hover(None))
        self.canvas.bind("<Button-1>", self.on_click)
        for key, (dx, dy) in {"Left": (-1, 0), "Right": (1, 0), "Up": (0, -1), "Down": (0, 1)}.items():
            root.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.move_focus(dx, dy))
        for key in ("space", "Return", "KP_Enter"):
            root.bind(f"<{key}>", lambda e: self.toggle_focus())
        root.bind("<Prior>", lambda e: self.previous_card())
        root.bind("<Next>", lambda e: self.next_card())
        root.bind("<Escape>", lambda e: self.on_escape())
        root.report_callback_exception = self.report_error

    def button(self, text, command):
        """A flat button that takes the theme colours on every platform (macOS ignores the colours of tk.Button)."""
        label = tk.Label(self.bar, text=text, font=self.font, padx=10, pady=2, cursor="hand2")
        label.command, label.enabled = command, True

        def click(event):
            if label.enabled:
                command()
        label.bind("<Button-1>", click)
        label.bind("<Enter>", lambda e: label.enabled and label.configure(bg=hex_color(self.palette.button_hover)))
        label.bind("<Leave>", lambda e: label.configure(bg=hex_color(self.palette.button)))
        return label

    def enable(self, button, enabled):
        button.enabled = enabled
        button.configure(fg=hex_color(self.palette.fg if enabled else self.palette.faint),
                         cursor="hand2" if enabled else "")

    def build_menu(self):
        root, mod = self.root, "Command" if self.aqua else "Control"
        accel = (lambda key: f"Command-{key}") if self.aqua else (lambda key: f"Ctrl+{key}")
        menubar = tk.Menu(root)
        file = tk.Menu(menubar, tearoff=False)
        file.add_command(label="Open…", accelerator=accel("O"), command=self.open_dialog)
        file.add_command(label="Save Card Image…", accelerator=accel("S"), command=self.save_image)
        if not self.aqua:  # macOS has Quit in the application menu
            file.add_separator()
            file.add_command(label="Quit", accelerator=accel("Q"), command=self.quit)
        menubar.add_cascade(label="File", menu=file)

        card = tk.Menu(menubar, tearoff=False)
        card.add_command(label="Undo", accelerator=accel("Z"), command=self.undo_last)
        card.add_command(label="Clear Card…", command=self.clear_card)
        card.add_separator()
        card.add_command(label="Previous Card", accelerator="Page Up", command=self.previous_card)
        card.add_command(label="Next Card", accelerator="Page Down", command=self.next_card)
        menubar.add_cascade(label="Card", menu=card)
        self.card_menu = card

        themes = tk.Menu(menubar, tearoff=False)
        for name in bingo.builtin_themes():
            themes.add_radiobutton(label=name, value=name, variable=self.theme_var,
                                   command=lambda name=name: self.change_theme(name))
        themes.add_separator()
        themes.add_command(label="Theme File…", command=self.theme_dialog)
        menubar.add_cascade(label="Theme", menu=themes)

        view = tk.Menu(menubar, tearoff=False)
        view.add_command(label="Full Screen", accelerator="Control-Command-F" if self.aqua else "F11",
                         command=self.toggle_fullscreen)
        menubar.add_cascade(label="View", menu=view)

        help_menu = tk.Menu(menubar, tearoff=False, name="help")
        help_menu.add_command(label="How to Play", command=self.show_help)
        menubar.add_cascade(label="Help", menu=help_menu)
        root.configure(menu=menubar)

        for key, command in (("o", self.open_dialog), ("s", self.save_image), ("z", self.undo_last)):
            for k in (key, key.upper()):  # also with caps lock
                root.bind(f"<{mod}-{k}>", lambda e, command=command: command() or "break")
        if not self.aqua:
            for k in ("q", "Q"):
                root.bind(f"<Control-{k}>", lambda e: self.quit())
            root.bind("<F11>", lambda e: self.toggle_fullscreen())
        else:
            root.bind("<Control-Command-f>", lambda e: self.toggle_fullscreen())

    # ------------------------------------------------------------ theme and deck

    def apply_theme(self, ref):
        """Use a theme (a built-in name or a .json file); raises ValueError/OSError for a broken one."""
        theme = bingo.load_theme(ref)
        palette = Palette(theme)
        bingo.Renderer(theme, 0.25)  # finds errors in the settings now (e.g. an invalid colour), not while drawing
        self.theme, self.theme_ref, self.palette = theme, ref, palette
        self.theme_var.set(ref if ref in bingo.builtin_themes() else "")
        layout, title = theme["layout"], theme["title"]
        header = layout["header"] if bingo.clean(title["text"]).strip() else 0
        grid = 5 * layout["cell"] + 6 * max(layout["line_width"], 1 if layout["line_width"] else 0)
        self.card1 = (grid + 2 * layout["margin"], header + grid + 2 * layout["margin"])  # card size at scale 1
        self.renderers.clear()
        bar, fg = hex_color(palette.bar), hex_color(palette.fg)
        self.canvas.configure(bg=hex_color(palette.top))
        self.bar.configure(bg=bar)
        self.card_label.configure(bg=bar, fg=fg)
        self.status.configure(bg=bar, fg=fg)
        for button in (self.prev_button, self.next_button, self.undo_button, self.clear_button):
            button.configure(bg=hex_color(palette.button), activebackground=hex_color(palette.button_hover))
            self.enable(button, button.enabled)
        self.set_icon()

    def change_theme(self, ref):
        if ref == getattr(self, "theme_ref", None):
            return
        old = self.theme_ref
        try:
            with self.busy():
                self.apply_theme(ref)
        except (OSError, ValueError) as e:
            messagebox.showerror("Cannot use this theme", str(e), parent=self.root)
            self.apply_theme(old)
            return
        self.scale = None
        self.layout()

    def theme_dialog(self):
        path = filedialog.askopenfilename(parent=self.root, title="Choose a theme file",
                                          initialdir=str(bingo.THEME_DIR),
                                          filetypes=[("Theme files", "*.json"), ("All files", "*")])
        if path:
            self.change_theme(path)

    def set_deck(self, deck, index=0):
        self.deck = deck
        self.show_card(index)

    def show_card(self, index):
        self.end_banner(fade=False)
        self.index = index
        card = self.deck["cards"][index]
        self.fields = card["fields"]
        saved = self.progress.load(self.fields)
        if saved:
            self.checked, when = saved
        else:  # as saved in the image, or a fresh card: only the free centre is checked
            self.checked, when = set(card["checked"]) if card.get("checked") is not None else {12}, None
        self.complete, self.undo, self.focus = set(complete_lines(self.checked)), [], None
        count = len(self.deck["cards"])
        widgets = (self.prev_button, self.card_label, self.next_button)
        for column, widget in enumerate(widgets):
            if count > 1:
                widget.grid(row=0, column=column, padx=(8, 0) if column == 0 else 0, pady=6)
            else:
                widget.grid_remove()
        self.card_label.configure(text=f"Card {card['number']}  ({index + 1} of {count})" if count > 1 else "")
        self.enable(self.prev_button, index > 0)
        self.enable(self.next_button, index + 1 < count)
        name = self.deck_name()
        self.root.title(f"{APP_NAME} – {name}" + (f" – card {card['number']}" if count > 1 else ""))
        self.status_note = None
        if self.checked and when:
            self.note(f"Your {len(self.checked)} check{'s' if len(self.checked) > 1 else ''} "
                      f"from {self.when(when)} are back", 5000)
        if self.scale:
            self.redraw()
        self.update_status()

    def deck_name(self):
        path = self.deck.get("path")
        if not path:
            return "new cards"
        return path.name + ("/" if path.is_dir() else "")

    @staticmethod
    def when(stamp):
        try:
            moment = datetime.fromisoformat(stamp)
        except ValueError:
            return "earlier"
        if moment.date() == datetime.now().date():
            return f"today {moment:%H:%M}"
        return f"{moment:%d %b %Y, %H:%M}"

    def previous_card(self):
        if self.index > 0:
            self.show_card(self.index - 1)

    def next_card(self):
        if self.index + 1 < len(self.deck["cards"]):
            self.show_card(self.index + 1)

    def open_dialog(self):
        path = self.deck.get("path")
        folder = path if path and path.is_dir() else path.parent if path else bingo.HERE / "bingos"
        chosen = filedialog.askopenfilename(
            parent=self.root, title="Open a bingo card",
            initialdir=str(folder if folder.is_dir() else Path.home()),
            filetypes=[("Bingo cards", ("*.png", "*.json")), ("Card images", "*.png"), ("JSON exports", "*.json"),
                       ("All files", "*")])
        if chosen:
            self.open_path(Path(chosen))

    def open_path(self, path):
        try:
            with self.busy():
                deck = bingo.read_export(path)
                ref = bingo.export_theme(deck)
                if ref and ref != self.theme_ref:  # an export opens in its own theme
                    self.apply_theme(ref)
                    self.scale = None
        except (OSError, ValueError) as e:
            messagebox.showerror("Cannot open this bingo", str(e), parent=self.root)
            return
        self.set_deck(deck)
        if deck.get("theme") and not ref:
            self.note(f"Theme '{deck['theme']}' of this bingo was not found, showing '{Path(self.theme_ref).stem}'",
                      8000)
        self.layout()

    def save_image(self):
        card = self.deck["cards"][self.index]
        chosen = filedialog.asksaveasfilename(
            parent=self.root, title="Save the card with its checks", defaultextension=".png",
            initialfile=f"bingo_{card['number']:02d}_checked.png", filetypes=[("PNG image", "*.png")])
        if not chosen:
            return
        path = Path(chosen)
        try:
            with self.busy():
                renderer = bingo.Renderer(self.theme, 1.0)
                image = self.compose(renderer, self.checked)
                data = bingo.export_data([self.fields], self.deck.get("source") or "", self.deck.get("seed"),
                                         Path(self.theme_ref).stem, [path.name], renderer.size, [card["number"]],
                                         checked=[self.checked])
                image.save(path, pnginfo=bingo.png_info(data))
        except (OSError, ValueError) as e:
            messagebox.showerror("Cannot save the image", str(e), parent=self.root)
            return
        self.note(f"Saved {path.name}", 4000)

    # ------------------------------------------------------------ drawing

    def renderer(self, scale=None):
        key = (self.theme_ref, scale or self.scale)
        if key not in self.renderers:
            self.renderers[key] = bingo.Renderer(self.theme, key[1])
        return self.renderers[key]

    def card_rng(self):
        """Background particles: as in the exported image if it was made with --seed, else the same every time."""
        seed = self.deck.get("seed")
        number = self.deck["cards"][self.index]["number"]
        return random.Random(f"{seed}-{number}" if seed is not None else Progress.key(self.fields))

    def compose(self, renderer, checked):
        image = renderer.render(self.fields, self.card_rng(), checked)
        lines = complete_lines(checked)
        if lines:
            renderer.draw_lines(image, ImageDraw.Draw(image, "RGBA"), lines)
        return image

    def layout(self):
        """Fit the card into the window (after a resize, or with a new theme)."""
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if width < 20 or height < 20:
            return
        pad = max(8, round(min(width, height) * 0.025))
        scale = min((width - 2 * pad - 4) / self.card1[0], (height - 2 * pad - 4) / self.card1[1])
        scale = max(MIN_SCALE, math.floor(scale * QUANTUM) / QUANTUM)
        if scale == self.scale and (width, height) == self.canvas_size:
            return
        with self.busy():
            renderer = self.renderer(scale)
            self.scale, self.canvas_size = scale, (width, height)
            self.origin = ((width - renderer.size[0]) // 2, (height - renderer.size[1]) // 2)
            self.draw_backdrop()
            if self.banner is not None:
                self.end_banner(fade=False)
            self.redraw()

    def draw_backdrop(self):
        """The theme's background all over the window, continuing the card's (with a shadow under a card that
        has a background picture, whose edges show)."""
        width, height = self.canvas_size
        renderer, palette = self.renderer(), self.palette
        x, y = self.origin
        w, h = renderer.size
        image = Image.new("RGB", (width, height), palette.top)
        if palette.bottom != palette.top:  # the card's gradient, kept going above and below the card
            column = Image.new("L", (1, height))
            column.putdata([min(255, max(0, round((row - y) * 255 / max(1, h - 1)))) for row in range(height)])
            image = Image.composite(Image.new("RGB", (width, height), palette.bottom), image,
                                    column.resize((width, height)))
        if self.theme["background"]["particles"]["count"]:
            renderer.draw_particles(image, ImageDraw.Draw(image, "RGBA"), random.Random(self.theme_ref),
                                    area=(width, height))
        if self.theme["background"]["image"]:
            blur, drop = max(3, round(14 * self.scale)), max(2, round(6 * self.scale))
            small = 4  # the shadow is blurred at a quarter of the size: fast and just as soft
            mask = Image.new("L", (max(1, width // small), max(1, height // small)), 0)
            ImageDraw.Draw(mask).rectangle(((x - 2) // small, (y + drop) // small, (x + w + 2) // small,
                                            (y + h + drop) // small), fill=150)
            mask = mask.filter(ImageFilter.GaussianBlur(blur / small)).resize((width, height),
                                                                              Image.Resampling.BILINEAR)
            image.paste((0, 0, 0), (0, 0), mask)
        self.backdrop_photo = ImageTk.PhotoImage(image)
        self.canvas.itemconfigure(self.backdrop_item, image=self.backdrop_photo)

    def redraw(self):
        """Render the card with its checks and complete lines."""
        if not self.scale:
            return
        with self.busy():
            self.card_image = self.compose(self.renderer(), self.checked)
        self.show()

    def show(self, image=None):
        """Put the card on screen, with the hovered and the keyboard-focused field marked."""
        if image is None:
            image = self.banner or self.card_image
            if self.banner is None and (self.hover is not None or self.focus is not None):
                image = image.copy()
                self.decorate(image)
        self.card_photo = ImageTk.PhotoImage(image)
        self.canvas.itemconfigure(self.card_item, image=self.card_photo)
        self.canvas.coords(self.card_item, *self.origin)

    def decorate(self, image):
        """The hovered field gets a hint of what a click does (the colour it will take), the keyboard focus a
        frame in the field's text colour."""
        renderer = self.renderer()
        draw = ImageDraw.Draw(image, "RGBA")
        radius = renderer.cell_radius
        if self.hover is not None:
            i = self.hover
            tint = renderer.cell_color if i in self.checked else \
                renderer.center_color if i == 12 else renderer.mark_color
            draw.rounded_rectangle(renderer.field_box(i), radius, fill=(*tint[:3], 90))
        if self.focus is not None:
            i = self.focus
            colour = renderer.text_color if i not in self.checked else \
                renderer.center_text_color if i == 12 else renderer.mark_text_color
            width = max(2, round(5 * self.scale))
            x0, y0, x1, y1 = renderer.field_box(i)
            draw.rounded_rectangle((x0 + 1, y0 + 1, x1 - 1, y1 - 1), radius, outline=(*colour[:3], 255),
                                   width=width)

    def set_icon(self):
        """A little bingo grid in the theme's colours as the window (and dock/taskbar) icon."""
        theme, size = self.theme, 64
        palette = self.palette
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, size - 1, size - 1), 12, fill=(*mix(palette.top, palette.bottom, 0.5), 255))
        cell = over(bingo.color(theme["grid"]["cell_color"], "grid.cell_color"), palette.top)
        if contrast(cell, palette.top) < 1.3:
            cell = palette.fg
        center = over(bingo.color(theme["grid"]["center_color"], "grid.center_color"), palette.top)
        step, x0 = 10, 8
        for i in range(25):
            row, column = divmod(i, 5)
            x, y = x0 + column * step, x0 + row * step
            draw.rounded_rectangle((x, y, x + step - 3, y + step - 3), 2, fill=center if i == 12 else cell)
        self.icon_photo = ImageTk.PhotoImage(image)
        try:
            self.root.iconphoto(True, self.icon_photo)
        except tk.TclError:
            pass

    # ------------------------------------------------------------ playing

    def field_at(self, x, y):
        if not self.scale:
            return None
        renderer = self.renderer()
        x, y = x - self.origin[0], y - self.origin[1]
        for i in range(25):
            x0, y0, x1, y1 = renderer.field_box(i)
            if x0 <= x <= x1 and y0 <= y <= y1:
                return i
        return None

    def on_motion(self, event):
        self.set_hover(self.field_at(event.x, event.y) if self.banner is None else None)

    def set_hover(self, field):
        if field != self.hover:
            self.hover = field
            self.canvas.configure(cursor="hand2" if field is not None else "")
            if self.card_image is not None:
                self.show()

    def on_click(self, event):
        if self.banner is not None:
            self.end_banner()
            return
        field = self.field_at(event.x, event.y)
        if field is not None:
            self.focus = None
            self.toggle(field)

    def move_focus(self, dx, dy):
        if self.banner is not None:
            self.end_banner()
            return
        if self.focus is None:
            self.focus = 12
        else:
            row, column = divmod(self.focus, 5)
            self.focus = (row + dy) % 5 * 5 + (column + dx) % 5
        self.show()

    def toggle_focus(self):
        if self.banner is not None:
            self.end_banner()
        elif self.focus is not None:
            self.toggle(self.focus)
        else:
            self.move_focus(0, 0)

    def toggle(self, field):
        self.change(self.checked ^ {field})

    def change(self, checked, celebrate=True):
        self.undo.append(set(self.checked))
        self.checked = set(checked)
        self.progress.save(self.fields, self.checked)
        lines = complete_lines(self.checked)
        new = [line for line in lines if line not in self.complete]
        self.complete = set(lines)
        self.status_note = None
        self.redraw()
        self.update_status()
        if new and celebrate:
            self.celebrate(new)

    def undo_last(self):
        if self.banner is not None:
            self.end_banner(fade=False)
        if self.undo:
            previous = self.undo.pop()
            self.change(previous, celebrate=False)
            self.undo.pop()  # change() stacked the undone state; undo again goes further back
            self.update_status()

    def clear_card(self):
        if self.checked == {12}:
            return
        if messagebox.askyesno("Clear this card?", "Remove all checks from this card? The free centre stays "
                               "checked.\n(Undo brings them back.)", parent=self.root, icon="warning"):
            self.change({12})

    def update_status(self):
        lines = complete_lines(self.checked)
        if self.progress.error:
            text = f"Checks not saved: {self.progress.error}"
        elif self.status_note:
            text = self.status_note
        elif len(self.checked) == 25:
            text = "Full card! Every field is checked"
        elif lines:
            text = f"BINGO! {describe(lines).capitalize()}" if len(lines) == 1 else \
                f"BINGO × {len(lines)}: {describe(lines)}"
        elif self.checked == {12}:
            text = "The centre is free · click a field when it happens"
        elif self.checked:
            missing = min(len(set(line) - self.checked) for line in LINES)
            text = f"{len(self.checked)} of 25 checked" + (" · 1 more for a bingo!" if missing == 1 else "")
        else:
            text = "Click a field when it happens"
        self.status.configure(text=text)
        self.enable(self.undo_button, bool(self.undo))
        self.enable(self.clear_button, self.checked != {12})

    def note(self, text, ms):
        """A message in the status line for a while."""
        self.status_note = text
        self.update_status()

        def expire():
            if self.status_note == text:
                self.status_note = None
                self.update_status()
        self.later("note", ms, expire)

    # ------------------------------------------------------------ celebration

    def celebrate(self, lines):
        renderer = self.renderer()
        if len(self.checked) == 25:
            subtitle = "Full card!"
        else:
            subtitle = describe(lines).capitalize()
        self.banner = renderer.render_banner(self.card_image, subtitle)
        self.set_hover(None)
        self.show()
        self.start_confetti()
        self.later("banner", BANNER_MS, self.end_banner)

    def end_banner(self, fade=True):
        self.cancel("banner")
        self.cancel("fade")
        if self.banner is None:
            return
        banner, self.banner = self.banner, None
        if not fade or self.card_image is None or banner.size != self.card_image.size:
            self.show()
            return

        def step(k):
            if self.banner is not None or self.card_image is None or banner.size != self.card_image.size:
                return
            if k > FADE_STEPS:
                self.show()
                return
            self.show(Image.blend(banner, self.card_image, k / FADE_STEPS))
            self.later("fade", 30, lambda: step(k + 1))
        step(1)

    def start_confetti(self):
        self.stop_confetti()
        width, height = self.canvas_size
        rnd = random.Random()
        size = max(5.0, 12 * self.scale)
        for _ in range(110):
            w, h = rnd.uniform(0.6, 1.0) * size, rnd.uniform(0.35, 0.6) * size
            piece = {"x": rnd.uniform(0, width), "y": rnd.uniform(-height * 0.7, -size), "w": w, "h": h,
                     "vx": rnd.uniform(-0.8, 0.8), "vy": rnd.uniform(2.0, 4.2) * max(0.6, height / 800),
                     "angle": rnd.uniform(0, math.pi), "spin": rnd.uniform(-0.15, 0.15),
                     "flip": rnd.uniform(0, math.pi), "flip_speed": rnd.uniform(0.08, 0.2),
                     "wobble": rnd.uniform(0, math.pi * 2)}
            piece["item"] = self.canvas.create_polygon(0, 0, 0, 0, 0, 0, fill=rnd.choice(self.palette.confetti),
                                                       outline="")
            self.confetti.append(piece)
        self.animate_confetti()

    def animate_confetti(self):
        height = self.canvas_size[1]
        alive = []
        for p in self.confetti:
            p["y"] += p["vy"]
            p["wobble"] += 0.07
            p["x"] += p["vx"] + math.sin(p["wobble"]) * 0.9
            p["angle"] += p["spin"]
            p["flip"] += p["flip_speed"]
            if p["y"] - p["w"] > height:
                self.canvas.delete(p["item"])
                continue
            cos, sin = math.cos(p["angle"]), math.sin(p["angle"])
            w, h = p["w"] / 2, p["h"] / 2 * abs(math.cos(p["flip"])) + 0.5
            points = []
            for dx, dy in ((-w, -h), (w, -h), (w, h), (-w, h)):
                points += [p["x"] + dx * cos - dy * sin, p["y"] + dx * sin + dy * cos]
            self.canvas.coords(p["item"], *points)
            alive.append(p)
        self.confetti = alive
        if alive:
            self.later("confetti", 16, self.animate_confetti)

    def stop_confetti(self):
        self.cancel("confetti")
        for p in self.confetti:
            self.canvas.delete(p["item"])
        self.confetti = []

    # ------------------------------------------------------------ window

    def size_window(self):
        """A window as tall as fits comfortably on the screen, centred."""
        root = self.root
        root.update_idletasks()
        screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
        bar = self.bar.winfo_reqheight()
        canvas_h = max(320, round(screen_h * 0.8) - bar - (24 if self.aqua else 40))
        scale = canvas_h / self.card1[1]
        canvas_w = min(round(self.card1[0] * scale), round(screen_w * 0.9))
        width, height = canvas_w + round(canvas_h * 0.05), canvas_h + bar
        x, y = max(0, (screen_w - width) // 2), max(0, (screen_h - height) // 2 - (0 if self.aqua else 20))
        root.geometry(f"{width}x{height}+{x}+{y}")
        root.minsize(300, 300 + bar)

    def toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)

    def on_escape(self):
        if self.banner is not None:
            self.end_banner()
        elif self.focus is not None:
            self.focus = None
            self.show()
        elif self.fullscreen:
            self.toggle_fullscreen()

    def show_help(self):
        mod = "Cmd" if self.aqua else "Ctrl"
        messagebox.showinfo("How to play", (
            "Click a field when it happens; click it again to take the check back.\n\n"
            "Five checked fields in a row, a column or a diagonal are a bingo, and the app tells you.\n\n"
            "Keyboard: the arrow keys choose a field, Space checks it. "
            f"{mod}+Z undoes, Page Up / Page Down switch cards, Esc leaves full screen.\n\n"
            "Your checks are saved automatically, so the card opens with them next time. "
            f"They are kept in:\n{self.progress.path}"), parent=self.root)

    def later(self, name, ms, callback):
        """Run callback after ms milliseconds; a newer request of the same name replaces it."""
        self.cancel(name)

        def run():
            self.timers.pop(name, None)
            callback()
        self.timers[name] = self.root.after(ms, run)

    def cancel(self, name):
        timer = self.timers.pop(name, None)
        if timer is not None:
            self.root.after_cancel(timer)

    def busy(self):
        app = self

        class Busy:
            def __enter__(self):
                app.root.configure(cursor="watch")
                app.root.update_idletasks()

            def __exit__(self, *exc):
                app.root.configure(cursor="")
        return Busy()

    def report_error(self, kind, value, tb):
        traceback.print_exception(kind, value, tb)
        messagebox.showerror("Something went wrong", f"{kind.__name__}: {value}", parent=self.root)

    def quit(self):
        for name in list(self.timers):
            self.cancel(name)
        self.root.destroy()


# ------------------------------------------------------------------ start ----

def missing_tk():
    """How to install Tkinter on this system."""
    if sys.platform == "darwin":
        how = (f"Homebrew Python: brew install python-tk@{sys.version_info.major}.{sys.version_info.minor}\n"
               "The Python from python.org includes it.")
    elif sys.platform == "win32":
        how = 'Run the Python installer again, choose "Modify" and tick "tcl/tk and IDLE".'
    else:
        how = ("Arch Linux: sudo pacman -S tk\n"
               "Debian/Ubuntu: sudo apt install python3-tk\n"
               "Fedora: sudo dnf install python3-tkinter")
    return f"the bingo app needs Tkinter, which is missing for {sys.executable}.\n{how}"


def prepare_windows():
    """Sharp (not blurry, upscaled) drawing on high-resolution screens, and the app's own taskbar icon."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("bingoMaker.app")
    except (AttributeError, OSError, ImportError):
        pass


def run(deck, theme_ref, note=None):
    """Open the app window with the cards of `deck` (see bingo.read_export) and return when it is closed."""
    if tk is None:
        raise ValueError(missing_tk())
    if ImageTk is None:
        raise ValueError("the bingo app needs Pillow's ImageTk, which is missing.\n"
                         "Debian/Ubuntu: sudo apt install python3-pil.imagetk   "
                         f"Elsewhere: {sys.executable} -m pip install --upgrade pillow")
    if sys.platform == "win32":
        prepare_windows()
    try:
        root = tk.Tk(className="bingoMaker")
    except tk.TclError as e:
        raise ValueError(f"cannot open a window ({e}). The bingo app needs a graphical desktop.") from None
    try:
        App(root, deck, theme_ref, note)
    except BaseException:
        root.destroy()
        raise
    root.lift()
    root.attributes("-topmost", True)  # come to the front, also when started from a terminal
    root.after(400, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.mainloop()


def main():
    """python3 bingo_app.py [options of bingo.py]: the same as bingo.py --play. Without arguments (for example
    when double-clicked) it opens the cards in bingos/, or makes one card if there are none, so that it never
    replaces cards made earlier."""
    sys.modules.setdefault("bingo_app", sys.modules[__name__])
    argv = sys.argv[1:]
    if not argv:
        folder = bingo.HERE / "bingos"
        has_cards = folder.is_dir() and any(bingo.CARD_IMAGE.fullmatch(p.name) or p.name == bingo.EXPORT_JSON
                                            for p in folder.iterdir())
        argv = [str(folder)] if has_cards else ["-n", "1"]
    bingo.main(["--play", *argv])


if __name__ == "__main__":
    main()
