# bingoMaker

Generates 5x5 bingo cards from a text file. The fields are separated by `;`.
The first field always goes in the middle, the other 24 are picked at random
from the rest, and every card is different.

```bash
python3 bingo.py                  # reads bingoContent.txt, asks how many cards
python3 bingo.py -n 20            # 20 cards
python3 bingo.py -n 20 -t print   # 20 cards in the printer-friendly theme
```

The cards are saved to `bingos/bingo_01.png`, `bingo_02.png`, ... Card images
(and a `bingos.json` describing other cards) left in that folder by an earlier
run are removed, so the folder always holds one set of cards.
Requires Pillow 10.1 or newer: `python3 -m pip install -r requirements.txt`

To play a card on screen instead of on paper, add `--play` (see [Playing on screen](#playing-on-screen)):

```bash
python3 bingo.py -n 1 --play                  # make a card and play it
python3 bingo.py --play bingos/bingo_01.png   # play a card made earlier
```

## Options

| Option | Meaning |
|---|---|
| `FILE` | txt file with the fields (default: `bingoContent.txt`); with `--play` also a card image, a `bingos.json` or a folder with them |
| `-n`, `--count N` | number of cards (asked for if omitted) |
| `-p`, `--play` | open the cards in the bingo app and play them on screen |
| `-t`, `--theme NAME` or `FILE.json` | built-in theme or your own theme file (default: `starwars`; a card that is played opens in the theme it was made with) |
| `-s`, `--scale F` | resolution factor: `1` = about 1200 x 1410 px (depends on the theme), `2` = 2400 x 2820, `3` = 3600 x 4230 (0.25 to 8) |
| `-f`, `--format png/json/both` | export images, a `bingos.json` file, or both (default: `png`) |
| `--seed N` | same seed + same txt file = same cards, in any theme, resolution or format |
| `-o`, `--out DIR` | output folder (default: `bingos/`) |
| `--list-themes` | show the built-in themes |
| `--dump-theme FILE` | save all settings of the chosen theme in a new JSON file (an existing file is never overwritten; `-` prints them) |

The txt file may be UTF-8, UTF-16 or an old Windows/Mac encoding; line breaks and
extra spaces inside the file don't matter. With more than 25 entries, each card
uses a random selection; duplicate entries are ignored.

Each field text gets the largest font size that fits, on lines of even length.
Lines break between words and after a hyphen or slash (`Technik-|Fails`,
`die/|das`). A very long word like `Abstimmungsergebnis` makes its field small:
write `&shy;` where it may be split, e.g. `Abstimmungs&shy;ergebnis`, and the
field gets a bigger font. If the line breaks there, a hyphen is shown; otherwise
nothing. (A real soft hyphen, U+00AD, works too.)

## JSON export

`-f json` (or `-f both`) writes `bingos.json`:

```json
{
  "source": "bingoContent.txt",
  "seed": 7,
  "center": "\"Wirtschaft\" wird gesagt",
  "theme": "starwars",
  "image_size": [1200, 1410],
  "cards": [
    {
      "number": 1,
      "image": "bingo_01.png",
      "rows": [["...", "...", "...", "...", "..."], ...]
    }
  ]
}
```

`rows` holds the 5 rows of 5 fields, so the centre field is `rows[2][2]`.
`image_size` and `image` are only present when PNGs were generated too.
Generate with `--seed` to be able to render exactly the same cards again later
(e.g. once on screen in `starwars`, once for paper in `print` at `-s 3`).

Every card image carries the same data for its own card (in a PNG text chunk named
`bingoMaker`, with just the file name as `source`), so the [bingo app](#playing-on-screen)
can open a single image. Images saved by the app also list the checked fields
(`"checked": [0, 7, 12]`, numbered row by row from 0).

## Playing on screen

`--play` opens the cards in the bingo app. Click a field when it happens; when five
checked fields make a row, a column or a diagonal, the app announces your BINGO.

```bash
python3 bingo.py -n 1 --play                    # make a new card (saved as usual) and play it
python3 bingo.py -n 1 --play -t pastel          # ... in another theme
python3 bingo.py --play bingos/bingo_03.png     # play a card image made earlier
python3 bingo.py --play bingos/bingos.json      # all cards of a JSON export
python3 bingo.py --play bingos/                 # all cards in a folder
```

A card opens in the theme it was made with, unless you choose one with `-t`; the
**Theme** menu switches themes while you play. The window can be resized and made
full screen, and the card always fills it.

The app draws the card exactly like the card image, and uses nothing but the theme's
own look: a checked field takes the look of the theme's centre field. So the centre is
the free field, checked from the start as on a classic bingo card (click it to take
the check away if it has to happen first). The fields of a complete line get a frame,
and the bingo is announced with the theme's title, big over the card.

Your checks are saved automatically, so a card opens with them again the next time,
also as another image of the same card. They are kept in `progress.json` in
`~/Library/Application Support/bingoMaker/` (macOS), `%APPDATA%\bingoMaker\` (Windows)
or `~/.local/state/bingoMaker/` (Linux).

| To | Do |
|---|---|
| check or uncheck a field | click it, or choose it with the arrow keys and press Space |
| undo | `Ctrl+Z` (`Cmd+Z` on a Mac) or the Undo button |
| start over | **Clear** (asks first) |
| switch between the cards of an export | the `‹` `›` buttons, or Page Up / Page Down |
| open another card | File > Open… (`Ctrl+O` / `Cmd+O`) |
| share your card with its checks | File > Save Card Image… |
| full screen | `F11` (`Ctrl+Cmd+F` on a Mac); `Esc` leaves it |

Card images made by an older version of bingo.py have no data in them, and neither have
images that a messenger re-compressed (send cards as a file, not as a photo). For those,
open the `bingos.json` of the same run (`-f json` or `-f both`), or make the cards again.

### Installing Tkinter

The app needs Tkinter, Python's built-in toolkit for windows. It comes with the Python
installers from python.org for Windows and macOS. Elsewhere it may be a separate package:

| System | Install |
|---|---|
| Arch Linux | `sudo pacman -S tk python-pillow` |
| Debian, Ubuntu | `sudo apt install python3-tk python3-pil.imagetk` |
| Fedora | `sudo dnf install python3-tkinter python3-pillow-tk` |
| macOS with Homebrew's Python | `brew install python-tk@3.14` (the version of your Python) |
| Windows | if it is missing: run the Python installer again, choose *Modify* and tick *tcl/tk and IDLE* |

If something is missing, `python3 bingo.py --play` says what to install.

## Themes

```bash
python3 bingo.py --list-themes
```

| Theme | Look |
|---|---|
| `starwars` (default) | logo lettering, starfield, yellow on black |
| `classic` | traditional card: white B-I-N-G-O on a royal blue band, red free-space star |
| `print` | printer-friendly: navy on white, ink-saving |
| `vintage` | aged newsprint, red fat-face headline, serif type |
| `pastel` | lavender-to-peach gradient, rounded white tiles, confetti |
| `chalkboard` | lecture-hall blackboard with handwritten chalk |
| `christmas` | snowfall on fir green, gold lettering, cream tiles |
| `terminal` | phosphor-green monospace, binary code rain |
| `synthwave` | 80s neon tube lettering, purple-to-magenta sky |
| `cyberpunk` | glitched acid-yellow title over a neon night skyline, rain |
| `arcade` | 8-bit pixel lettering, pixel stars, maze-blue grid |
| `tetris` | tetromino colours, pixel title, bevelled yellow centre block |
| `mario` | brick-red fields under a cloudy sky, ? block centre |
| `minecraft` | grass and stone blocks, blocky BINGOCRAFT lettering |
| `pokemon` | yellow logo lettering on sky blue, red centre with a ball emblem |
| `warframe` | Orokin gold on the void, wide sleek lettering, art-deco frame |
| `harrypotter` | gold lettering under a starry night sky, parchment fields, seal |
| `lotr` | scorched parchment, film-logo lettering, golden ring |
| `music` | sheet music: title on a staff, piano keys, gold treble clef |

The franchise themes only borrow typography, colours and mood; they are fan
themes, not affiliated with the rights holders.

### Your own theme

1. Start from an existing theme: `python3 bingo.py -t starwars --dump-theme mytheme.json`
2. Change what you like in `mytheme.json`
3. Use it: `python3 bingo.py -t mytheme.json -n 10`

A theme file only needs the settings it changes. With `"extends"` it builds on
another theme (a built-in name or a `.json` path):

```json
{
  "extends": "starwars",
  "title": { "text": "lecture\nbingo" },
  "grid": { "line_color": "#4FC3F7", "center_color": "#4FC3F7" },
  "text": { "color": "#4FC3F7" }
}
```

Keys starting with `_` (e.g. `"_comment"`) are ignored, so you can leave notes.

### Settings

Sizes are in pixels at scale 1. Every setting is optional.

| Setting | Default | Meaning |
|---|---|---|
| `description` | `""` | shown by `--list-themes` |
| `layout.cell` | `216` | size of one field |
| `layout.line_width` | `4` | grid line width (`0` = no lines) |
| `layout.margin` | `48` | space around the card content |
| `layout.header` | `210` | space above the grid for the title |
| `layout.padding` | `16` | minimum gap between text and field border |
| `background.color` | `"white"` | card background |
| `background.gradient_to` | `null` | second colour: vertical gradient from `color` (top) to this (bottom) |
| `background.image` | `null` | picture that fills the card (cropped to fit) |
| `background.particles.count` | `0` | number of random dots (stars, snow, ...) |
| `background.particles.sizes` | `[1, 3, 5]` | possible dot diameters (font sizes when using `chars`) |
| `background.particles.weights` | `[85, 13, 2]` | how often each size occurs |
| `background.particles.colors` | `["white"]` | colours picked at random |
| `background.particles.opacity` | `[0.3, 1.0]` | random opacity range |
| `background.particles.chars` | `""` | scatter these characters instead of dots, e.g. `"01"` |
| `background.particles.font` | `"NewsCycle-Bold.ttf"` | font for `chars` |
| `background.particles.shape` | `"circle"` | or `"square"` for a pixel look |
| `title.text` | `"BINGO"` | title above the grid; `""` = none, `\n` = line break |
| `title.font` | `"NewsCycle-Bold.ttf"` | |
| `title.size` | `200` | maximum font size (shrinks to fit) |
| `title.color` | `"black"` | |
| `title.outline_color` | `null` | outline around the letters |
| `title.outline_width` | `0` | |
| `title.line_spacing` | `1.0` | for multi-line titles |
| `title.columns` | `false` | spread a 5-letter (or 5-word) title over the 5 columns, like B-I-N-G-O |
| `title.band_color` | `null` | coloured band behind the title, directly above the grid |
| `grid.line_color` | `"black"` | |
| `grid.cell_color` | `"white"` | fields; `"#RRGGBBAA"` makes them translucent |
| `grid.center_color` | `"#FFE08A"` | the middle field |
| `grid.cell_radius` | `0` | rounded field corners; with `line_color` `"#00000000"` the fields become separate tiles |
| `text.font` | `"NewsCycle-Bold.ttf"` | font of the field texts |
| `text.color` | `"black"` | |
| `text.center_color` | `"black"` | text in the middle field |
| `text.max_size` / `text.min_size` | `44` / `14` | font size range; each text gets the largest size that fits |
| `text.line_spacing` | `1.15` | |
| `center_icon.text` | `""` | a character drawn behind the middle text (e.g. from an icon font) |
| `center_icon.font` | `"NewsCycle-Bold.ttf"` | |
| `center_icon.image` | `null` | or a picture (PNG with transparency) |
| `center_icon.color` | `"#00000033"` | colour of the character |
| `center_icon.size` | `0.8` | relative to the field |
| `center_icon.opacity` | `1.0` | opacity of the picture |

**Colours:** `"#RRGGBB"`, `"#RRGGBBAA"` (with transparency), names like `"gold"`,
or `[r, g, b]` / `[r, g, b, a]`.

**Fonts:** a file name, `{"file": "Helvetica.ttc", "index": 1}` for a font
collection, or a list of those, tried per character like CSS `font-family`.
Fonts are looked up next to the theme file, in `fonts/`, and among the installed
fonts. Characters that none of them has (like the Apple logo) are taken from
Helvetica, DejaVu Sans or Arial if available.

**Pictures:** paths are relative to the theme file.

**Star Jedi tip:** in the Star Jedi font, lower-case letters give the classic
logo capitals (`"bingo"`); upper-case letters are swash variants, and some
symbols are emblems (`$` is the Rebel Alliance logo, `#` the Imperial logo).

## Fonts

The bundled fonts and their licences are listed in `fonts/README.txt`.
