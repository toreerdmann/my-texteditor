import argparse
import logging
import os
import sys
from typing import Literal

from te import keys

logging.basicConfig(filename="debug.log", level=logging.DEBUG)


class StatusLine:
    n_lines: int

    def draw(self, cur):
        sys.stdout.write(f"\x1b[{self.n_lines};1H")
        sys.stdout.write(f"Mode: {cur.mode}")
        sys.stdout.write("\x1b[K")


class Buffer:
    lines: list[str]

    def draw(self):
        for i, line in enumerate(self.lines, start=1):
            sys.stdout.write(f"\x1b[{i};1H")
            sys.stdout.write(line)
            sys.stdout.write("\x1b[K")
        sys.stdout.write("\x1b[J")

    def insert(self, i: int, j: int, k: str):
        if k == "enter":
            # split the line
            line = self.lines[i - 1]
            l1 = line[: j - 1]
            l2 = line[j - 1 :]
            self.lines[i - 1] = l1
            self.lines.insert(i, l2)

        else:
            line = self.lines[i - 1]
            newline = line[: (j - 1)] + k + line[(j - 1) :]
            self.lines[i - 1] = newline


def _char_class(ch: str) -> int:
    if ch.isspace():
        return 0
    if ch.isalnum() or ch == "_":
        return 1
    return 2


class Cursor:
    i: int
    j: int
    lines: int
    columns: int
    mode: Literal["normal", "insert"] = "normal"
    pending: str = ""

    def draw(self):
        sys.stdout.write(f"\x1b[{self.i};{self.j}H")

    def _clamp_col(self, buf: Buffer):
        self.j = min(self.j, max(1, len(buf.lines[self.i - 1])))

    def _move_word_forward(self, buf: Buffer):
        r, c = self.i - 1, self.j - 1
        line = buf.lines[r]
        if c < len(line):
            cls = _char_class(line[c])
            if cls != 0:
                while c < len(line) and _char_class(line[c]) == cls:
                    c += 1
        while r < len(buf.lines):
            line = buf.lines[r]
            while c < len(line) and _char_class(line[c]) == 0:
                c += 1
            if c < len(line):
                self.i, self.j = r + 1, c + 1
                return
            if r + 1 >= len(buf.lines):
                self.i, self.j = r + 1, max(1, len(line))
                return
            r += 1
            c = 0
            if len(buf.lines[r]) == 0:
                self.i, self.j = r + 1, 1
                return

    def _move_word_backward(self, buf: Buffer):
        r, c = self.i - 1, self.j - 1
        while True:
            if c > 0:
                c -= 1
            elif r > 0:
                r -= 1
                if len(buf.lines[r]) == 0:
                    self.i, self.j = r + 1, 1
                    return
                c = len(buf.lines[r]) - 1
            else:
                self.i, self.j = 1, 1
                return
            if _char_class(buf.lines[r][c]) != 0:
                break
        cls = _char_class(buf.lines[r][c])
        while c > 0 and _char_class(buf.lines[r][c - 1]) == cls:
            c -= 1
        self.i, self.j = r + 1, c + 1

    def _move_word_end(self, buf: Buffer):
        r, c = self.i - 1, self.j - 1
        while True:
            if c + 1 < len(buf.lines[r]):
                c += 1
            elif r + 1 < len(buf.lines):
                r += 1
                c = 0
                if len(buf.lines[r]) == 0:
                    continue
            else:
                self.i, self.j = r + 1, max(1, len(buf.lines[r]))
                return
            if _char_class(buf.lines[r][c]) != 0:
                break
        cls = _char_class(buf.lines[r][c])
        while c + 1 < len(buf.lines[r]) and _char_class(buf.lines[r][c + 1]) == cls:
            c += 1
        self.i, self.j = r + 1, c + 1

    def handle_key(self, k: str, buf: Buffer):
        if self.mode == "normal":
            if self.pending:
                combo = self.pending + k
                self.pending = ""
                match combo:
                    case "cc":
                        buf.lines[self.i - 1] = ""
                        self.j = 1
                        self.mode = "insert"
                        sys.stdout.write("\x1b[6 q")
                    case "dd":
                        if len(buf.lines) == 1:
                            buf.lines[0] = ""
                        else:
                            buf.lines.pop(self.i - 1)
                            self.i = min(self.i, len(buf.lines))
                        self._clamp_col(buf)
                    case "gg":
                        self.i = 1
                        self._clamp_col(buf)
                return

            match k:
                case "c" | "d" | "g":
                    self.pending = k
                case "G":
                    self.i = len(buf.lines)
                    self._clamp_col(buf)
                case "x":
                    line = buf.lines[self.i - 1]
                    if line:
                        buf.lines[self.i - 1] = line[: self.j - 1] + line[self.j :]
                        self._clamp_col(buf)
                case "w":
                    self._move_word_forward(buf)
                case "b":
                    self._move_word_backward(buf)
                case "e":
                    self._move_word_end(buf)
                case "i":
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                case "a":
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                    if len(buf.lines[self.i - 1]) > 0:
                        self.j = min(self.j + 1, len(buf.lines[self.i - 1]) + 1)
                case "o":
                    buf.lines.insert(self.i, "")
                    self.i += 1
                    self.j = 1
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                case "O":
                    buf.lines.insert(self.i - 1, "")
                    self.j = 1
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                case "0":
                    self.j = 1
                case "$":
                    self.j = max(1, len(buf.lines[self.i - 1]))
                case "esc":
                    self.mode = "normal"
                    sys.stdout.write("\x1b[2 q")
                case "h":
                    self.j -= 1
                    self.j = max(self.j, 1)
                case "l":
                    self.j += 1
                    self._clamp_col(buf)
                case "k":
                    self.i -= 1
                    self.i = max(self.i, 1)
                    self._clamp_col(buf)
                case "j":
                    self.i += 1
                    self.i = min(self.i, len(buf.lines))
                    self._clamp_col(buf)
        else:
            match k:
                case "esc" | "ctrl+[" | "ctrl+c":
                    self.mode = "normal"
                    self.j = min(self.j, max(1, len(buf.lines[self.i - 1])))
                    sys.stdout.write("\x1b[2 q")
                    return
                case k if len(k) == 1 and k.isprintable():
                    buf.insert(self.i, self.j, k)
                    self.j += 1
                case "enter":
                    buf.insert(self.i, self.j, k)
                    self.i += 1
                    self.j = 1
                case "backspace":
                    if self.j > 1:
                        line = buf.lines[self.i - 1]
                        buf.lines[self.i - 1] = line[: self.j - 2] + line[self.j - 1 :]
                        self.j -= 1
                    elif self.i > 1:
                        prev_len = len(buf.lines[self.i - 2])
                        buf.lines[self.i - 2] += buf.lines.pop(self.i - 1)
                        self.i -= 1
                        self.j = prev_len + 1
                case _:
                    logging.debug(f"unhandled key: {k}")
                    pass


def main() -> None:
    arg = argparse.ArgumentParser()
    arg.add_argument("file", type=str, help="File to open")
    args = arg.parse_args()

    try:
        sys.stdout.write("\x1b[?1049h")  # enable alternate
        sys.stdout.flush()

        termsize = os.get_terminal_size()

        buf = Buffer()
        cur = Cursor()
        stat = StatusLine()
        stat.n_lines = termsize.lines
        cur.i = 1
        cur.j = 1
        cur.lines = termsize.lines
        cur.columns = termsize.columns

        with open(args.file, "r") as f:
            logging.debug("opened file: {f.filename}")
            buf.lines = f.read().splitlines() or [""]

            buf.draw()
            stat.draw(cur)
            cur.draw()
            sys.stdout.flush()
            with keys.raw_mode():
                while (key := keys.read_key()) is not None:
                    if key == "q" and cur.mode == "normal":
                        break
                    logging.debug(f"k: {key}")
                    cur.handle_key(key, buf)
                    logging.debug("k handled")

                    buf.draw()
                    stat.draw(cur)
                    cur.draw()
                    sys.stdout.flush()

                    # log
                    logging.debug(f"i: {cur.i}, j: {cur.j}")
                    for l in buf.lines:
                        logging.debug(l)

    finally:
        sys.stdout.write("\x1b[?1049l")
        sys.stdout.flush()
