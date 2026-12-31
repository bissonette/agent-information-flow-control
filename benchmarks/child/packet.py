"""Build a standalone Russian review packet in a new directory."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

from .annotations import FIELDS, _unique

_GUIDE = Path(__file__).with_name("reviewer-ru.md")
_MANIFEST = Path(__file__).with_name("cases.json")
_TEMPLATE = Path(__file__).with_name("form.html")
_MARKER = "__CASES_JSON__"
_COLUMNS = ("id", "pattern", "at_read", "current", "route", "brief")


def _cases(guide: str) -> list[dict[str, str]]:
    manifest = json.loads(_MANIFEST.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    lines = guide.splitlines()
    start = lines.index("## Ситуации") + 1
    end = lines.index("## Как заполнить форму", start)
    rows = [line.strip() for line in lines[start:end] if line.strip()][2:]
    if not isinstance(manifest, list) or len(manifest) != 18 or len(rows) != 18:
        raise ValueError("the guide and manifest must each contain 18 cases")

    cases = []
    for index, (line, reference) in enumerate(zip(rows, manifest, strict=True), 1):
        cells = [part.strip() for part in line.split("|")]
        if len(cells) != 8 or cells[0] or cells[-1] or not all(cells[1:-1]):
            raise ValueError(f"invalid review table row {index}")
        case = dict(zip(_COLUMNS, cells[1:-1], strict=True))
        if not isinstance(reference, dict) or case["id"] != f"C{index:02}":
            raise ValueError(f"invalid case identifier at row {index}")
        for column in _COLUMNS[:-1]:
            if case[column] != reference.get(column):
                raise ValueError(f"row {index} disagrees with the manifest on {column}")
        cases.append(case)
    return cases


def build_packet(destination: Path) -> None:
    """Validate all inputs before creating any files. Never merge with an existing packet."""
    guide = _GUIDE.read_bytes()
    cases = _cases(guide.decode("utf-8"))
    template = _TEMPLATE.read_bytes().decode("utf-8")
    if template.count(_MARKER) != 1:
        raise ValueError("expected exactly one case marker in the HTML template")
    # A literal '<' could close a script element even inside a JSON string.
    data = json.dumps(cases, ensure_ascii=False).replace("<", "\\u003c")
    page = template.replace(_MARKER, data)
    form = {case["id"]: {field: ["", ""] for field in FIELDS} for case in cases}

    destination.mkdir(parents=True, exist_ok=False)
    with (destination / "reviewer-ru.md").open("xb") as output:
        output.write(guide)
    with (destination / "blank.json").open("x", encoding="utf-8") as blank:
        json.dump(form, blank, indent=2)
        blank.write("\n")
    with (destination / "review.html").open("xb") as html:
        html.write(page.encode("utf-8"))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, metavar="OUTPUT_DIR")
    args = parser.parse_args(argv)
    try:
        build_packet(args.destination)
    except FileExistsError:
        parser.error("output path already exists. Choose a new directory.")
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    print(f"Review packet created in {args.destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
