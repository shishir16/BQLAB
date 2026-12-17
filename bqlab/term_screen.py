"""Small ANSI screen used by the embedded terminal."""

from __future__ import annotations

from dataclasses import dataclass

ANSI = (
    (0, 0, 0),
    (205, 49, 49),
    (13, 188, 121),
    (229, 229, 16),
    (36, 114, 200),
    (188, 63, 188),
    (17, 168, 205),
    (229, 229, 229),
    (102, 102, 102),
    (241, 76, 76),
    (35, 209, 139),
    (245, 245, 67),
    (59, 142, 234),
    (214, 112, 214),
    (41, 184, 219),
    (255, 255, 255),
)


def color_256(index: int) -> tuple[int, int, int]:
    index = max(0, min(255, index))
    if index < 16:
        return ANSI[index]
    if index >= 232:
        level = 8 + (index - 232) * 10
        return (level, level, level)
    index -= 16
    red, green, blue = index // 36, (index // 6) % 6, index % 6

    def scale(value: int) -> int:
        return 0 if value == 0 else 55 + value * 40

    return (scale(red), scale(green), scale(blue))


@dataclass
class Cell:
    ch: str = " "
    fg: tuple[int, int, int] | None = None
    bg: tuple[int, int, int] | None = None
    bold: bool = False


class TerminalScreen:
    """Visible terminal grid plus scrollback. Cursor addressing matches a PTY."""

    def __init__(self, rows: int = 24, cols: int = 80, scrollback: int = 4000) -> None:
        self.rows = max(2, rows)
        self.cols = max(2, cols)
        self.scroll_limit = max(100, scrollback)
        self.scrollback: list[list[Cell]] = []
        self.screen: list[list[Cell]] = []
        self.row = 0
        self.col = 0
        self.fg: tuple[int, int, int] | None = None
        self.bg: tuple[int, int, int] | None = None
        self.bold = False
        self.cursor_visible = True
        self._state = "normal"
        self._params = ""
        self._private = False
        self._osc = ""
        self._reset_grid()

    def feed(self, text: str) -> None:
        for char in text:
            self._feed_char(char)

    def lines(self) -> list[list[Cell]]:
        return self.scrollback + self.screen

    def cursor_position(self) -> tuple[int, int]:
        return len(self.scrollback) + self.row, min(self.col, max(0, self.cols - 1))

    def plain(self) -> str:
        rendered = ["".join(cell.ch for cell in line).rstrip() for line in self.lines()]
        while rendered and rendered[-1] == "":
            rendered.pop()
        return "\n".join(rendered)

    def resize(self, rows: int, cols: int) -> None:
        rows = max(2, rows)
        cols = max(2, cols)
        if rows == self.rows and cols == self.cols:
            return

        def fit(line: list[Cell]) -> list[Cell]:
            if len(line) < cols:
                return line + [Cell() for _ in range(cols - len(line))]
            return line[:cols]

        self.screen = [fit(line) for line in self.screen]
        self.scrollback = [fit(line) for line in self.scrollback]
        if rows > self.rows:
            self.screen.extend([self._blank(cols) for _ in range(rows - self.rows)])
        elif rows < self.rows:
            extra = self.rows - rows
            while extra and self.screen and all(cell.ch == " " for cell in self.screen[-1]):
                self.screen.pop()
                extra -= 1
            while extra and self.screen:
                self.scrollback.append(self.screen.pop(0))
                extra -= 1
            self._trim_scrollback()
        self.rows = rows
        self.cols = cols
        self.row = min(self.row, rows - 1)
        self.col = min(self.col, cols - 1)

    def _reset_grid(self) -> None:
        self.screen = [self._blank(self.cols) for _ in range(self.rows)]
        self.row = 0
        self.col = 0

    def _blank(self, cols: int) -> list[Cell]:
        return [Cell() for _ in range(cols)]

    def _trim_scrollback(self) -> None:
        if len(self.scrollback) > self.scroll_limit:
            del self.scrollback[: len(self.scrollback) - self.scroll_limit]

    def _scroll_up(self, count: int = 1) -> None:
        for _ in range(max(1, count)):
            if not self.screen:
                return
            self.scrollback.append(self.screen.pop(0))
            self.screen.append(self._blank(self.cols))
        self._trim_scrollback()

    def _linefeed(self) -> None:
        if self.row >= self.rows - 1:
            self._scroll_up()
        else:
            self.row += 1

    def _put(self, char: str) -> None:
        if self.col >= self.cols:
            self.col = 0
            self._linefeed()
        self.screen[self.row][self.col] = Cell(char, self.fg, self.bg, self.bold)
        self.col += 1

    def _feed_char(self, char: str) -> None:
        if self._state == "esc":
            self._feed_esc(char)
            return
        if self._state == "csi":
            self._feed_csi(char)
            return
        if self._state == "osc":
            self._feed_osc(char)
            return
        if char == "\x1b":
            self._state = "esc"
            return
        if char == "\r":
            self.col = 0
            return
        if char == "\n":
            self._linefeed()
            return
        if char == "\b":
            self.col = max(0, self.col - 1)
            return
        if char == "\t":
            self.col = min(self.cols - 1, (self.col + 8) & ~7)
            return
        if char == "\x0c":
            self._reset_grid()
            return
        if char in ("\x07", "\x00") or ord(char) < 32:
            return
        self._put(char)

    def _feed_esc(self, char: str) -> None:
        if char == "[":
            self._state = "csi"
            self._params = ""
            self._private = False
            return
        if char == "]":
            self._state = "osc"
            self._osc = ""
            return
        if char == "c":
            self.fg = None
            self.bg = None
            self.bold = False
            self.scrollback.clear()
            self._reset_grid()
        self._state = "normal"

    def _feed_osc(self, char: str) -> None:
        if char == "\x07":
            self._state = "normal"
            self._osc = ""
            return
        if self._osc == "esc":
            self._osc = ""
            self._state = "normal"
            if char != "\\":
                self._feed_char("\x1b")
                self._feed_char(char)
            return
        if char == "\x1b":
            self._osc = "esc"
            return

    def _feed_csi(self, char: str) -> None:
        if char == "?" and not self._params:
            self._private = True
            return
        if char.isdigit() or char == ";":
            self._params += char
            return
        if 0x40 <= ord(char) <= 0x7E:
            if not self._private:
                self._dispatch(char, _params(self._params))
            elif char == "h" or char == "l":
                codes = _params(self._params)
                if 25 in codes:
                    self.cursor_visible = char == "h"
            self._state = "normal"
            self._params = ""
            self._private = False
            return
        self._state = "normal"
        self._params = ""
        self._private = False

    def _dispatch(self, command: str, params: list[int]) -> None:
        if command == "m":
            self._sgr(params or [0])
            return
        if command in ("H", "f"):
            row = params[0] if params else 1
            col = params[1] if len(params) > 1 else 1
            self.row = _clamp(row, self.rows)
            self.col = _clamp(col, self.cols)
            return
        if command == "A":
            self.row = max(0, self.row - (params[0] if params else 1))
            return
        if command == "B":
            self.row = min(self.rows - 1, self.row + (params[0] if params else 1))
            return
        if command == "C":
            self.col = min(self.cols - 1, self.col + (params[0] if params else 1))
            return
        if command == "D":
            self.col = max(0, self.col - (params[0] if params else 1))
            return
        if command == "G":
            self.col = _clamp(params[0] if params else 1, self.cols)
            return
        if command == "S":
            self._scroll_up(params[0] if params else 1)
            return
        if command == "J":
            self._erase_display(params[0] if params else 0)
            return
        if command == "K":
            self._erase_line(params[0] if params else 0)

    def _sgr(self, params: list[int]) -> None:
        index = 0
        while index < len(params):
            code = params[index]
            if code == 0:
                self.fg = None
                self.bg = None
                self.bold = False
            elif code == 1:
                self.bold = True
            elif code == 22:
                self.bold = False
            elif code == 39:
                self.fg = None
            elif code == 49:
                self.bg = None
            elif 30 <= code <= 37:
                self.fg = ANSI[code - 30]
            elif 40 <= code <= 47:
                self.bg = ANSI[code - 40]
            elif 90 <= code <= 97:
                self.fg = ANSI[code - 90 + 8]
            elif 100 <= code <= 107:
                self.bg = ANSI[code - 100 + 8]
            elif code in (38, 48) and index + 2 < len(params) and params[index + 1] == 5:
                color = color_256(params[index + 2])
                if code == 38:
                    self.fg = color
                else:
                    self.bg = color
                index += 2
            elif code in (38, 48) and index + 4 < len(params) and params[index + 1] == 2:
                color = (
                    max(0, min(255, params[index + 2])),
                    max(0, min(255, params[index + 3])),
                    max(0, min(255, params[index + 4])),
                )
                if code == 38:
                    self.fg = color
                else:
                    self.bg = color
                index += 4
            index += 1

    def _erase_display(self, mode: int) -> None:
        if mode == 2:
            self.screen = [self._blank(self.cols) for _ in range(self.rows)]
            return
        if mode == 3:
            self.scrollback.clear()
            self.screen = [self._blank(self.cols) for _ in range(self.rows)]
            self.row = 0
            self.col = 0
            return
        if mode == 0:
            self._erase_line(0)
            for row in range(self.row + 1, self.rows):
                self.screen[row] = self._blank(self.cols)
            return
        if mode == 1:
            for row in range(self.row):
                self.screen[row] = self._blank(self.cols)
            self._erase_line(1)

    def _erase_line(self, mode: int) -> None:
        line = self.screen[self.row]
        if mode == 2:
            self.screen[self.row] = self._blank(self.cols)
            return
        start = self.col if mode == 0 else 0
        end = self.cols if mode == 0 else min(self.cols, self.col + 1)
        for column in range(start, end):
            line[column] = Cell()


def _params(raw: str) -> list[int]:
    if not raw:
        return []
    values: list[int] = []
    for part in raw.split(";"):
        if not part:
            values.append(0)
            continue
        try:
            values.append(int(part[:6]))
        except ValueError:
            values.append(0)
    return values


def _clamp(value: int, limit: int) -> int:
    if value <= 0:
        value = 1
    return max(0, min(limit - 1, value - 1))


def self_check() -> None:
    screen = TerminalScreen()
    screen.feed("hello\r\n")
    screen.feed("abc\rXYZ")
    text = screen.plain()
    if "hello" not in text or "XYZ" not in text or "abc" in text.splitlines()[-1]:
        raise AssertionError(text)
    screen.feed("\r\n\x1b[93mWrite-Output\x1b[39;49m \x1b[37mBQLAB_OK\x1b[0m")
    if "Write-Output BQLAB_OK" not in screen.plain():
        raise AssertionError(screen.plain())
    titled = TerminalScreen(rows=8, cols=60)
    titled.feed("C:\\repo>\x1b[1;8Hecho hi\x1b]0;title\x1b\\")
    if "echo hi" not in titled.plain() or "title" in titled.plain():
        raise AssertionError(titled.plain())
    colored = TerminalScreen()
    colored.feed("\x1b[93mY\x1b[0m")
    if colored.screen[0][0].fg != ANSI[11]:
        raise AssertionError(colored.screen[0][0])
