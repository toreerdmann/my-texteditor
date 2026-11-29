from __future__ import annotations

import argparse
import difflib
import logging
import os
import subprocess
import sys
from typing import Literal

from te import keys
from te.highlight import Highlighter


class StatusLine:
    n_lines: int

    def draw(self, cur):
        sys.stdout.write(f"\x1b[{self.n_lines};1H")
        if cur.mode == "command":
            sys.stdout.write(f":{cur.command}")
        elif cur.message:
            sys.stdout.write(cur.message)
        else:
            sys.stdout.write(f"Mode: {cur.mode}")
        sys.stdout.write("\x1b[K")


class Buffer:
    filename: str
    lines: list[str]
    highlighter: Highlighter

    def __init__(self) -> None:
        self.filename = ""
        self.lines = [""]
        self.highlighter = Highlighter()

    def load(self, path: str) -> None:
        self.filename = path
        self.highlighter.set_language_for_file(path)
        try:
            with open(path, "r") as f:
                logging.debug(f"opened file: {path}")
                self.lines = f.read().splitlines() or [""]
        except FileNotFoundError:
            self.lines = [""]

    def save(self, path: str | None = None) -> str:
        target = path or self.filename
        with open(target, "w") as f:
            f.write("\n".join(self.lines) + "\n")
        if target != self.filename:
            self.filename = target
            self.highlighter.set_language_for_file(target)
        return target

    def draw(
        self, top: int = 1, max_rows: int | None = None, max_cols: int | None = None
    ):
        start_row = top - 1
        end_row = (start_row + max_rows) if max_rows is not None else len(self.lines)
        self.highlighter.parse(self.lines)
        visible = self.highlighter.highlight_viewport(
            self.lines, start_row, end_row, max_cols=max_cols
        )
        for row, line in enumerate(visible, start=1):
            sys.stdout.write(f"\x1b[{row};1H")
            sys.stdout.write(line)
            sys.stdout.write("\x1b[K")
        if max_rows is not None:
            for row in range(len(visible) + 1, max_rows + 1):
                sys.stdout.write(f"\x1b[{row};1H\x1b[K")
        else:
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
    desired_j: int = 1
    top: int = 1
    lines: int
    columns: int
    mode: Literal["normal", "insert", "command"] = "normal"
    pending: str = ""
    command: str = ""
    message: str = ""
    should_quit: bool = False

    def scroll(self):
        view_height = max(1, self.lines - 1)
        if self.i < self.top:
            self.top = self.i
        elif self.i >= self.top + view_height:
            self.top = self.i - view_height + 1

    def draw(self):
        if self.mode == "command":
            sys.stdout.write(f"\x1b[{self.lines};{len(self.command) + 2}H")
        else:
            screen_row = self.i - self.top + 1
            sys.stdout.write(f"\x1b[{screen_row};{self.j}H")

    def _clamp_col(self, buf: Buffer):
        self.j = min(self.desired_j, max(1, len(buf.lines[self.i - 1])))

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

    def _fzf_open(self, buf: Buffer):
        keys.disable_raw_mode()
        sys.stdout.write("\x1b[?1049l")
        sys.stdout.flush()
        try:
            result = subprocess.run(["fzf"], stdout=subprocess.PIPE, text=True)
        except FileNotFoundError:
            self.message = "fzf not installed"
            return
        finally:
            keys.enable_raw_mode()
            sys.stdout.write("\x1b[?1049h\x1b[2J\x1b[H")
            sys.stdout.flush()

        path = result.stdout.strip()
        if result.returncode == 0 and path:
            buf.load(path)
            self.i, self.j, self.desired_j, self.top = 1, 1, 1, 1
            self.message = f'Opened "{path}"'

    def _run_command(self, buf: Buffer):
        parts = self.command.strip().split(maxsplit=1)
        cmd = parts[0] if parts else ""
        arg = parts[1] if len(parts) > 1 else None

        if cmd == "w":
            target = buf.save(arg)
            self.message = f'"{target}" {len(buf.lines)}L written'
        elif cmd == "q":
            self.should_quit = True
        elif cmd in ("wq", "x"):
            target = buf.save(arg)
            self.message = f'"{target}" {len(buf.lines)}L written'
            self.should_quit = True
        elif cmd in ("f", "fzf"):
            self._fzf_open(buf)
        elif cmd == "e" and arg:
            buf.load(arg)
            self.i, self.j, self.desired_j, self.top = 1, 1, 1, 1
            self.message = f'Opened "{arg}"'
        elif cmd:
            self.message = f"Unknown command: :{cmd}"

    def handle_key(self, k: str, buf: Buffer):
        self.message = ""
        if self.mode == "command":
            if k in ("esc", "ctrl+[", "ctrl+c"):
                self.mode = "normal"
                self.command = ""
            elif k == "enter":
                self._run_command(buf)
                self.mode = "normal"
                self.command = ""
            elif k == "backspace":
                if self.command:
                    self.command = self.command[:-1]
                else:
                    self.mode = "normal"
            elif len(k) == 1 and k.isprintable():
                self.command += k
            return

        if self.mode == "normal":
            if self.pending:
                combo = self.pending + k
                self.pending = ""
                if combo == "cc":
                    buf.lines[self.i - 1] = ""
                    self.j = 1
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                elif combo == "dd":
                    if len(buf.lines) == 1:
                        buf.lines[0] = ""
                    else:
                        buf.lines.pop(self.i - 1)
                        self.i = min(self.i, len(buf.lines))
                    self._clamp_col(buf)
                elif combo == "gg":
                    self.i = 1
                    self._clamp_col(buf)
                return

            if k == ":":
                self.mode = "command"
                self.command = ""
            elif k == "ctrl+p":
                self._fzf_open(buf)
            elif k in ("c", "d", "g"):
                self.pending = k
            elif k == "G":
                self.i = len(buf.lines)
                self._clamp_col(buf)
            elif k == "x":
                line = buf.lines[self.i - 1]
                if line:
                    buf.lines[self.i - 1] = line[: self.j - 1] + line[self.j :]
                    self.j = min(self.j, max(1, len(buf.lines[self.i - 1])))
                    self.desired_j = self.j
            elif k == "w":
                self._move_word_forward(buf)
                self.desired_j = self.j
            elif k == "b":
                self._move_word_backward(buf)
                self.desired_j = self.j
            elif k == "e":
                self._move_word_end(buf)
                self.desired_j = self.j
            elif k == "i":
                self.mode = "insert"
                sys.stdout.write("\x1b[6 q")
            elif k == "a":
                self.mode = "insert"
                sys.stdout.write("\x1b[6 q")
                if len(buf.lines[self.i - 1]) > 0:
                    self.j = min(self.j + 1, len(buf.lines[self.i - 1]) + 1)
            elif k == "o":
                buf.lines.insert(self.i, "")
                self.i += 1
                self.j = 1
                self.desired_j = 1
                self.mode = "insert"
                sys.stdout.write("\x1b[6 q")
            elif k == "O":
                buf.lines.insert(self.i - 1, "")
                self.j = 1
                self.desired_j = 1
                self.mode = "insert"
                sys.stdout.write("\x1b[6 q")
            elif k == "0":
                self.j = 1
                self.desired_j = 1
            elif k == "$":
                self.j = max(1, len(buf.lines[self.i - 1]))
                self.desired_j = self.j
            elif k == "esc":
                self.mode = "normal"
                sys.stdout.write("\x1b[2 q")
            elif k == "h":
                self.j = max(self.j - 1, 1)
                self.desired_j = self.j
            elif k == "l":
                self.j = min(self.j + 1, max(1, len(buf.lines[self.i - 1])))
                self.desired_j = self.j
            elif k == "k":
                self.i -= 1
                self.i = max(self.i, 1)
                self._clamp_col(buf)
            elif k == "j":
                self.i += 1
                self.i = min(self.i, len(buf.lines))
                self._clamp_col(buf)
            elif k == "ctrl+u":
                step = max(1, (self.lines - 1) // 2)
                self.i = max(1, self.i - step)
                self._clamp_col(buf)
            elif k == "ctrl+d":
                step = max(1, (self.lines - 1) // 2)
                self.i = min(len(buf.lines), self.i + step)
                self._clamp_col(buf)
            elif k == "ctrl+e":
                if self.top < len(buf.lines):
                    self.top += 1
                    if self.i < self.top:
                        self.i = self.top
                        self._clamp_col(buf)
            elif k == "ctrl+y":
                if self.top > 1:
                    self.top -= 1
                    view_height = max(1, self.lines - 1)
                    if self.i >= self.top + view_height:
                        self.i = self.top + view_height - 1
                        self._clamp_col(buf)
        else:
            if k in ("esc", "ctrl+[", "ctrl+c"):
                self.mode = "normal"
                self.j = min(self.j, max(1, len(buf.lines[self.i - 1])))
                self.desired_j = self.j
                sys.stdout.write("\x1b[2 q")
                return
            elif len(k) == 1 and k.isprintable():
                buf.insert(self.i, self.j, k)
                self.j += 1
            elif k == "enter":
                buf.insert(self.i, self.j, k)
                self.i += 1
                self.j = 1
            elif k == "backspace":
                if self.j > 1:
                    line = buf.lines[self.i - 1]
                    buf.lines[self.i - 1] = line[: self.j - 2] + line[self.j - 1 :]
                    self.j -= 1
                elif self.i > 1:
                    prev_len = len(buf.lines[self.i - 2])
                    buf.lines[self.i - 2] += buf.lines.pop(self.i - 1)
                    self.i -= 1
                    self.j = prev_len + 1
            else:
                logging.debug(f"unhandled key: {k}")


def main() -> None:
    arg = argparse.ArgumentParser()
    arg.add_argument("file", type=str, help="File to open")
    arg.add_argument(
        "--debug", action="store_true", help="Write debug logs to debug.log"
    )
    args = arg.parse_args()

    if args.debug:
        logging.basicConfig(filename="debug.log", level=logging.DEBUG)
    else:
        logging.disable(logging.CRITICAL)

    try:
        sys.stdout.write("\x1b[?1049h")  # enable alternate
        sys.stdout.flush()

        termsize = os.get_terminal_size()

        buf = Buffer()
        buf.load(args.file)
        cur = Cursor()
        stat = StatusLine()
        stat.n_lines = termsize.lines
        cur.i = 1
        cur.j = 1
        cur.lines = termsize.lines
        cur.columns = termsize.columns

        view_height = max(1, termsize.lines - 1)
        cur.scroll()
        buf.draw(top=cur.top, max_rows=view_height, max_cols=termsize.columns)
        stat.draw(cur)
        cur.draw()
        sys.stdout.flush()
        prev_lines = buf.lines.copy()
        with keys.raw_mode():
            while (key := keys.read_key()) is not None:
                if key == "q" and cur.mode == "normal":
                    break
                logging.debug(f"k: {key}")
                cur.handle_key(key, buf)
                logging.debug("k handled")
                if cur.should_quit:
                    break

                cur.scroll()
                buf.draw(top=cur.top, max_rows=view_height, max_cols=termsize.columns)
                stat.draw(cur)
                cur.draw()
                sys.stdout.flush()

                # log
                if args.debug:
                    logging.debug(f"i: {cur.i}, j: {cur.j}")
                    difflines = difflib.unified_diff(
                        prev_lines, buf.lines, lineterm="", n=0
                    )
                    for line in difflines:
                        logging.debug(line)
                    prev_lines = buf.lines.copy()

    finally:
        sys.stdout.write("\x1b[0 q\x1b[?1049l")
        sys.stdout.flush()
