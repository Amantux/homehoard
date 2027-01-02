#!/usr/bin/env python3
"""Check the documentation links, and build the GitHub wiki from docs/wiki.

The wiki pages live in docs/wiki, so that a pull request can review them with the code
they describe. .github/workflows/wiki.yml copies them to the GitHub wiki.

    python3 tools/wiki.py check         # every local link and #heading exists; exit 1 if not
    python3 tools/wiki.py build <dir>   # write the pages as the GitHub wiki needs them

The two places need different links: GitHub shows docs/wiki/Installation.md, the wiki
shows the page "Installation", and the wiki has none of the other files of the repository.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WIKI = ROOT / "docs" / "wiki"
REPO = "https://github.com/Amantux/homehoard"
RAW = "https://raw.githubusercontent.com/Amantux/homehoard/main"
IMAGES = {".png", ".jpg", ".gif", ".svg"}

LINK = re.compile(r"(?<=\]\()([^)\s]+)(?=\))|(?<=src=\")([^\"]+)(?=\")")
CODE = re.compile(r"^(```|~~~).*?^\1[ \t]*$|`[^`\n]+`", re.M | re.S)


def is_local(link: str) -> bool:
    return not re.match(r"[a-z][a-z0-9+.-]*:|//", link)


def anchors(path: Path) -> set[str]:
    """The heading ids that GitHub makes for a page."""
    out: set[str] = set()
    for title in re.findall(r"^#{1,6} +(.+?) *$", re.sub(r"^```.*?^```", "", path.read_text("utf-8"),
                                                       flags=re.M | re.S), flags=re.M):
        title = re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", title)
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        n, unique = 0, slug
        while unique in out:
            n += 1
            unique = f"{slug}-{n}"
        out.add(unique)
    return out


def documents() -> list[Path]:
    pages = [*ROOT.glob("*.md"), *(ROOT / ".github").glob("*.md"), *(ROOT / "docs").rglob("*.md"),
             ROOT / "homehoard" / "DOCS.md"]
    return sorted(pages)


def check() -> list[str]:
    problems = []
    for page in documents():
        where = page.relative_to(ROOT)
        for match in LINK.finditer(CODE.sub("", page.read_text("utf-8"))):
            link = match.group(0)
            if not is_local(link):
                continue
            name, _, anchor = link.partition("#")
            target = Path(os.path.normpath(page.parent / name)) if name else page
            if not target.exists():
                problems.append(f"{where}: {link}: no such file")
            elif anchor and target.suffix == ".md" and anchor not in anchors(target):
                problems.append(f"{where}: {link}: no such heading")
    sidebar = (WIKI / "_Sidebar.md").read_text("utf-8")
    for page in WIKI.glob("[!_]*.md"):
        if f"({page.name})" not in sidebar:
            problems.append(f"docs/wiki/_Sidebar.md: {page.name} is not in the list")
    return problems


def for_wiki(link: str) -> str:
    if not is_local(link) or link.startswith("#"):
        return link
    name, hash_, anchor = link.partition("#")
    target = Path(os.path.normpath(WIKI / name))
    if target.parent == WIKI:
        return target.stem + hash_ + anchor
    path = target.relative_to(ROOT).as_posix()
    if target.suffix in IMAGES:
        return f"{RAW}/{path}"
    return f"{REPO}/{'tree' if target.is_dir() else 'blob'}/main/{path}{hash_}{anchor}"


def build(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for page in WIKI.glob("*.md"):
        (out / page.name).write_text(
            LINK.sub(lambda m: for_wiki(m.group(0)), page.read_text("utf-8")), "utf-8")


def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:
        problems = check()
        print("\n".join(problems) or f"Links OK in {len(documents())} documents.")
        return 1 if problems else 0
    if argv[:1] == ["build"] and len(argv) == 2:
        build(Path(argv[1]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
