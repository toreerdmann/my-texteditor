import argparse
import logging
import os
import sys
from typing import Literal

from te import keys

logging.basicConfig(filename="debug.log", level=logging.DEBUG)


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


class Cursor:
    i: int
    j: int
    lines: int
    columns: int
    mode: Literal["normal", "insert"] = "normal"

    def draw(self):
        sys.stdout.write(f"\x1b[{self.i};{self.j}H")

    def handle_key(self, k: str, buf: Buffer):
        if self.mode == "normal":
            match k:
                case "i":
                    self.mode = "insert"
                    sys.stdout.write("\x1b[6 q")
                case "esc":
                    self.mode = "normal"
                    sys.stdout.write("\x1b[2 q")
                case "h":
                    self.j -= 1
                    self.j = max(self.j, 1)
                case "l":
                    self.j += 1
                    self.j = min(self.j, max(1, len(buf.lines[self.i - 1])))
                case "k":
                    self.i -= 1
                    self.i = max(self.i, 1)
                case "j":
                    self.i += 1
                    self.i = min(self.i, len(buf.lines))
        else:
            match k:
                case "esc":
                    self.mode = "normal"
                    sys.stdout.write("\x1b[2 q")
                    return
                case _:
                    buf.insert(self.i, self.j, k)
                    if k == "enter":
                        self.i += 1
                        self.j = 1
                    else:
                        self.j += 1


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
        cur.i = 1
        cur.j = 1
        cur.lines = termsize.lines
        cur.columns = termsize.columns

        with open(args.file, "r") as f:
            buf.lines = f.read().splitlines() or [""]

            buf.draw()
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
                    cur.draw()
                    sys.stdout.flush()

                    # log
                    logging.debug(f"i: {cur.i}, j: {cur.j}")
                    for l in buf.lines:
                        logging.debug(l)

    finally:
        sys.stdout.write("\x1b[?1049l")
        sys.stdout.flush()
