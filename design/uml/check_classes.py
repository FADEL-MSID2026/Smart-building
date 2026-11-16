"""Static check of the PlantUML class diagram.

Every type named in an attribute, a parameter or a return value must be declared in the
diagram (class, abstract class, interface or enum), unless it is a primitive or a library
type. Usage:  python design/uml/check_classes.py [file.puml]   (exit code 1 on failure)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

LIBRARY_TYPES = {"UUID", "LRU", "Path"}          # library types, not part of the model
DECL_RE = re.compile(r"^\s*(?:abstract class|class|enum|interface)\s+(\w+)", re.M)
NOTE_RE = re.compile(r"^\s*note\b.*?^\s*end note\s*$|^\s*note\b[^\n]*:[^\n]*$", re.M | re.S)
TYPE_RE = re.compile(r":\s*([A-Za-z_][\w<>,() \[\]\.]*)")


def declared(src: str) -> set[str]:
    return set(DECL_RE.findall(src))


def used(src: str) -> set[str]:
    body = NOTE_RE.sub("", src)                                   # notes are free text
    body = "\n".join(l for l in body.splitlines() if not l.lstrip().startswith("'"))
    body = re.sub(r"^\S.*(?:--|\.\.|<\||\*--|o--).*$", "", body, flags=re.M)  # relation labels
    out: set[str] = set()
    for m in TYPE_RE.finditer(body):
        out.update(re.findall(r"\b[A-Z]\w*", m.group(1)))
    return out


def undeclared(path: Path) -> set[str]:
    src = path.read_text(encoding="utf-8")
    return used(src) - declared(src) - LIBRARY_TYPES


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path(__file__).with_name("classes.puml")
    missing = undeclared(path)
    n = len(declared(path.read_text(encoding="utf-8")))
    if missing:
        print(f"FAIL {path.name}: {n} declared elements, undeclared types: {sorted(missing)}")
        return 1
    print(f"OK   {path.name}: {n} declared elements, every referenced type is declared")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
