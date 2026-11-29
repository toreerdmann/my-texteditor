from __future__ import annotations

import os

import tree_sitter
import tree_sitter_python

RESET = "\x1b[0m"

# Order matters: later entries win when captures overlap (e.g. strings/comments).
CAPTURE_ORDER = (
    "type",
    "function",
    "decorator",
    "constant",
    "number",
    "keyword",
    "string",
    "comment",
)

COLORS = {
    "comment": "\x1b[90m",
    "string": "\x1b[32m",
    "number": "\x1b[33m",
    "constant": "\x1b[33m",
    "keyword": "\x1b[35m",
    "function": "\x1b[34m",
    "type": "\x1b[36m",
    "decorator": "\x1b[33m",
}

PYTHON_QUERY = """
(comment) @comment
(string) @string
(integer) @number
(float) @number
[(true) (false) (none)] @constant
(decorator) @decorator
(function_definition name: (identifier) @function)
(class_definition name: (identifier) @type)
(call function: (identifier) @function)
(call function: (attribute attribute: (identifier) @function))
(type (identifier) @type)
[
  "and" "as" "assert" "async" "await" "break" "class" "continue"
  "def" "del" "elif" "else" "except" "finally" "for" "from"
  "global" "if" "import" "in" "is" "lambda" "nonlocal" "not"
  "or" "pass" "raise" "return" "try" "while" "with" "yield"
] @keyword
"""


def _byte_to_char_col(line: str, byte_col: int) -> int:
    if line.isascii():
        return min(byte_col, len(line))
    return len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))


class Highlighter:
    def __init__(self, filename: str = "") -> None:
        self._parser: tree_sitter.Parser | None = None
        self._query: tree_sitter.Query | None = None
        self._tree: tree_sitter.Tree | None = None
        self._last_source: bytes | None = None
        self.set_language_for_file(filename)

    def set_language_for_file(self, filename: str) -> None:
        ext = os.path.splitext(filename)[1].lower()
        self._tree = None
        self._last_source = None

        if ext in (".py", ".pyi"):
            lang = tree_sitter.Language(tree_sitter_python.language())
            self._parser = tree_sitter.Parser(lang)
            self._query = tree_sitter.Query(lang, PYTHON_QUERY)
        else:
            self._parser = None
            self._query = None

    def parse(self, lines: list[str]) -> None:
        if self._parser is None:
            return
        source = "\n".join(lines).encode("utf-8")
        if source == self._last_source:
            return
        self._tree = self._parser.parse(source)
        self._last_source = source

    def highlight_viewport(
        self,
        lines: list[str],
        start_row: int,
        end_row: int,
        max_cols: int | None = None,
    ) -> list[str]:
        """Return ANSI-colored strings for 0-indexed rows [start_row, end_row)."""
        sliced = [
            line[:max_cols] if max_cols is not None else line
            for line in lines[start_row:end_row]
        ]
        if self._tree is None or self._query is None or not sliced:
            return sliced

        cursor = tree_sitter.QueryCursor(self._query)
        cursor.set_point_range((start_row, 0), (end_row, 0))
        captures = cursor.captures(self._tree.root_node)

        row_colors: list[list[str | None]] = [[None] * len(text) for text in sliced]

        for name in CAPTURE_ORDER:
            color = COLORS.get(name)
            nodes = captures.get(name)
            if not color or not nodes:
                continue
            for node in nodes:
                r0, b0 = node.start_point
                r1, b1 = node.end_point
                lo = max(r0, start_row)
                hi = min(r1, end_row - 1)
                for r in range(lo, hi + 1):
                    idx = r - start_row
                    text = sliced[idx]
                    if not text:
                        continue
                    c0 = _byte_to_char_col(lines[r], b0) if r == r0 else 0
                    c1 = _byte_to_char_col(lines[r], b1) if r == r1 else len(text)
                    c0 = max(0, min(c0, len(text)))
                    c1 = max(0, min(c1, len(text)))
                    if c1 > c0:
                        row_colors[idx][c0:c1] = [color] * (c1 - c0)

        rendered: list[str] = []
        for text, colors in zip(sliced, row_colors):
            if not text:
                rendered.append("")
                continue
            out: list[str] = []
            cur_color: str | None = None
            run_start = 0
            for idx, col in enumerate(colors):
                if col != cur_color:
                    if idx > run_start:
                        out.append(text[run_start:idx])
                    if cur_color is not None:
                        out.append(RESET)
                    if col is not None:
                        out.append(col)
                    cur_color = col
                    run_start = idx
            out.append(text[run_start:])
            if cur_color is not None:
                out.append(RESET)
            rendered.append("".join(out))

        return rendered
