from __future__ import annotations

import atexit
from contextlib import contextmanager
import os
import select
import sys
import termios
from typing import Iterator

_orig_termios: list | None = None
_atexit_registered = False

_MODIFIER_PREFIX = {
    2: "shift+",
    3: "alt+",
    4: "shift+alt+",
    5: "ctrl+",
    6: "shift+ctrl+",
    7: "alt+ctrl+",
    8: "shift+alt+ctrl+",
}

_CSI_LETTERS = {
    "A": "up",
    "B": "down",
    "C": "right",
    "D": "left",
    "H": "home",
    "F": "end",
}

_CSI_TILDES = {
    1: "home",
    2: "insert",
    3: "delete",
    4: "end",
    5: "page_up",
    6: "page_down",
    7: "home",
    8: "end",
    15: "f5",
    17: "f6",
    18: "f7",
    19: "f8",
    20: "f9",
    21: "f10",
    23: "f11",
    24: "f12",
}

_SS3_KEYS = {
    "H": "home",
    "F": "end",
    "P": "f1",
    "Q": "f2",
    "R": "f3",
    "S": "f4",
}


def enable_raw_mode() -> None:
    """Put stdin into raw terminal mode (restored automatically on exit)."""
    global _orig_termios, _atexit_registered
    if _orig_termios is not None:
        return

    fd = sys.stdin.fileno()
    if not os.isatty(fd):
        raise OSError("stdin is not a terminal")

    _orig_termios = termios.tcgetattr(fd)
    if not _atexit_registered:
        atexit.register(disable_raw_mode)
        _atexit_registered = True

    raw = termios.tcgetattr(fd)
    # Keep OPOST enabled so normal print() newlines still work.
    raw[0] &= ~(
        termios.BRKINT | termios.ICRNL | termios.INPCK | termios.ISTRIP | termios.IXON
    )
    raw[2] |= termios.CS8
    raw[3] &= ~(termios.ECHO | termios.ICANON | termios.IEXTEN | termios.ISIG)
    raw[6][termios.VMIN] = 1
    raw[6][termios.VTIME] = 0

    termios.tcsetattr(fd, termios.TCSAFLUSH, raw)


def disable_raw_mode() -> None:
    """Restore stdin to its original terminal mode."""
    global _orig_termios
    if _orig_termios is None:
        return

    saved = _orig_termios
    _orig_termios = None
    termios.tcsetattr(sys.stdin.fileno(), termios.TCSAFLUSH, saved)


@contextmanager
def raw_mode() -> Iterator[None]:
    """Context manager that enables raw terminal mode and always restores it."""
    enable_raw_mode()
    try:
        yield
    finally:
        disable_raw_mode()


def _read_byte(timeout_ms: int) -> bytes | None:
    fd = sys.stdin.fileno()
    timeout = None if timeout_ms < 0 else timeout_ms / 1000.0
    ready, _, _ = select.select([fd], [], [], timeout)
    if not ready:
        return None
    data = os.read(fd, 1)
    return data if data else None


def _parse_escape_sequence() -> str:
    first = _read_byte(25)
    if first is None:
        return "esc"

    if first == b"[":
        seq = bytearray()
        while len(seq) < 16:
            b = _read_byte(25)
            if b is None:
                break
            seq.extend(b)
            if 0x40 <= b[0] <= 0x7E:
                break

        if not seq:
            return "esc"

        text = seq.decode("ascii", errors="replace")
        final = text[-1]

        if len(text) == 1:
            if final == "Z":
                return "shift+tab"
            if final in _CSI_LETTERS:
                return _CSI_LETTERS[final]

        params = text[:-1].split(";")
        p1 = int(params[0]) if params[0].isdigit() else 0
        p2 = int(params[1]) if len(params) > 1 and params[1].isdigit() else 0
        prefix = _MODIFIER_PREFIX.get(p2, "")

        if final == "~" and p1 in _CSI_TILDES:
            return f"{prefix}{_CSI_TILDES[p1]}"
        if final in _CSI_LETTERS and p2:
            return f"{prefix}{_CSI_LETTERS[final]}"
        if final == "u" and p1:
            csi_u_special = {9: "tab", 13: "enter", 27: "esc", 127: "backspace"}
            if p1 in csi_u_special:
                return f"{prefix}{csi_u_special[p1]}"
            if 0x20 <= p1 <= 0x10FFFF:
                return f"{prefix}{chr(p1)}"

        return f"esc[{text}"

    if first == b"O":
        b = _read_byte(25)
        if b is None:
            return "esc"
        ch = b.decode("ascii", errors="replace")
        return _SS3_KEYS.get(ch, f"escO{ch}")

    if 0x20 <= first[0] <= 0x7E:
        return f"alt+{chr(first[0])}"

    return "esc"


def read_key(timeout_ms: int = -1) -> str | None:
    """Read a single keypress from stdin.

    Args:
        timeout_ms: Timeout in milliseconds, or -1 to block until a key is pressed.

    Returns:
        The pressed character (e.g. "a", " ") or key name (e.g. "enter", "up",
        "backspace", "esc", "ctrl+c"), or None on timeout/EOF.
    """
    b = _read_byte(timeout_ms)
    if b is None:
        return None

    c = b[0]
    if c == 0x1B:
        return _parse_escape_sequence()
    if c in (0x0D, 0x0A):
        return "enter"
    if c == 0x09:
        return "tab"
    if c in (0x7F, 0x08):
        return "backspace"
    if c == 0x00:
        return "ctrl+space"
    if 0x01 <= c <= 0x1A:
        return f"ctrl+{chr(ord('a') + c - 1)}"
    if 0x20 <= c <= 0x7E:
        return chr(c)

    if c & 0x80:
        if (c & 0xE0) == 0xC0:
            expected = 2
        elif (c & 0xF0) == 0xE0:
            expected = 3
        elif (c & 0xF8) == 0xF0:
            expected = 4
        else:
            expected = 1

        buf = bytearray(b)
        while len(buf) < expected:
            nxt = _read_byte(25)
            if nxt is None:
                break
            buf.extend(nxt)
        return buf.decode("utf-8", errors="replace")

    return f"0x{c:02x}"
