"""Small, dependency-free Markdown relative-link checker."""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

_MARKDOWN_SUFFIXES = {".md", ".markdown", ".mdown", ".mkdn"}
_LINK_OPEN = re.compile(r"!?\[[^\]\n]*\]\(")
_INLINE_CODE = re.compile(r"(`+)(.*?)\1", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ATTR_ID = re.compile(r"\b(?:id|name)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", re.I | re.S)
_DRIVE_PATH = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True)
class Issue:
    source: Path
    line: int
    destination: str
    reason: str


def _mask_non_links(text: str) -> str:
    """Blank fenced/inline code and comments without changing line offsets."""
    def blank(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    lines = text.splitlines(keepends=True)
    masked_lines: list[str] = []
    fence_char: str | None = None
    fence_size = 0
    for line in lines:
        if fence_char is None:
            opening = re.match(r"^ {0,3}(`{3,}|~{3,})(.*?)(?:\n|$)", line)
            if opening and not (opening.group(1).startswith("`") and "`" in opening.group(2)):
                fence_char = opening.group(1)[0]
                fence_size = len(opening.group(1))
                masked_lines.append(re.sub(r"[^\n]", " ", line))
                continue
        else:
            closer = re.match(r"^ {0,3}(`+|~+)[ \t]*(?:\n|$)", line)
            closes = (closer and closer.group(1)[0] == fence_char
                      and len(closer.group(1)) >= fence_size)
            masked_lines.append(re.sub(r"[^\n]", " ", line))
            if closes:
                fence_char = None
                fence_size = 0
            continue
        masked_lines.append(line)
    text = "".join(masked_lines)
    text = _INLINE_CODE.sub(blank, text)
    return _HTML_COMMENT.sub(blank, text)


def _unescape_markdown(value: str) -> str:
    return re.sub(r"\\([\\`*_{}\[\]()#+.!|>~-])", r"\1", value)


def _destinations(text: str):
    """Yield (character offset, destination) for simple inline Markdown links."""
    masked = _mask_non_links(text)
    for match in _LINK_OPEN.finditer(masked):
        i = match.end()
        while i < len(text) and text[i].isspace() and text[i] != "\n":
            i += 1
        if i >= len(text) or text[i] == "\n":
            continue
        if text[i] == "<":
            end = i + 1
            while end < len(text) and text[end] not in ">\n":
                end += 1
            if end >= len(text) or text[end] != ">":
                continue
            raw = text[i + 1:end]
        else:
            start = i
            depth = 0
            while i < len(text):
                char = text[i]
                if char == "\\" and i + 1 < len(text):
                    i += 2
                    continue
                if char == "(" and depth < 8:
                    depth += 1
                elif char == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif char.isspace() and depth == 0:
                    break
                i += 1
            raw = text[start:i]
        if raw:
            yield match.start(), _unescape_markdown(raw)


def _heading_slug(heading: str) -> str:
    heading = re.sub(r"!?(\[([^\]]*)\]\([^)]*\))", lambda m: m.group(2), heading)
    heading = re.sub(r"<[^>]*>", "", heading)
    heading = heading.replace("`", "")
    heading = heading.lower().strip()
    heading = re.sub(r"[^\w\-\s]", "", heading, flags=re.UNICODE)
    heading = re.sub(r"\s+", "-", heading)
    return re.sub(r"-+", "-", heading).strip("-")


def _anchors(text: str) -> set[str]:
    """Collect GitHub-style heading slugs and explicit HTML id/name attributes."""
    masked = _mask_non_links(text)
    found: set[str] = set()
    counts: dict[str, int] = {}
    for line in masked.splitlines():
        # ATX headings: up to three leading spaces, one to six #, then whitespace/end.
        match = re.match(r"^ {0,3}(#{1,6})(?:\s+|$)(.*?)\s*#*\s*$", line)
        if match:
            base = _heading_slug(match.group(2))
            if base:
                number = counts.get(base, 0)
                slug = base if number == 0 else f"{base}-{number}"
                counts[base] = number + 1
                found.add(slug)
    for match in _ATTR_ID.finditer(masked):
        found.add(next(value for value in match.groups() if value is not None))
    return found


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _markdown_files(root: Path) -> list[Path]:
    result: list[Path] = []
    for current, dirs, files in os.walk(root, followlinks=False):
        base = Path(current)
        dirs[:] = sorted(d for d in dirs if not (base / d).is_symlink())
        for name in sorted(files):
            path = base / name
            if path.suffix.lower() in _MARKDOWN_SUFFIXES and not path.is_symlink():
                result.append(path)
    return sorted(result)


def audit(root: Path) -> tuple[list[Issue], int]:
    """Return broken local-link issues and the count of Markdown files checked.

    Only inline links/images are parsed. External URI schemes and protocol-relative
    URLs are intentionally out of scope. Filesystem targets are resolved before
    containment checks, so symlinks cannot make a link escape the supplied tree.
    """
    root = root.resolve(strict=True)
    files = _markdown_files(root)
    cache: dict[Path, tuple[str, set[str]]] = {}
    for source in files:
        text = source.read_text(encoding="utf-8")
        cache[source] = (text, _anchors(text))

    issues: list[Issue] = []
    for source in files:
        text, _ = cache[source]
        for offset, destination in _destinations(text):
            try:
                parsed = urlsplit(destination)
            except ValueError:
                issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, "invalid URL"))
                continue
            # A Windows drive path is parsed by urlsplit as a URI scheme; keep it
            # in the local-path safety checks instead of silently treating it as external.
            if (parsed.scheme and not _DRIVE_PATH.match(destination)) or parsed.netloc:
                continue
            target_text = unquote(parsed.path)
            if not target_text:
                target = source
            else:
                if target_text.startswith(("/", "\\")) or _DRIVE_PATH.match(target_text) or "\\" in target_text:
                    issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, "absolute or platform-specific path is not allowed"))
                    continue
                target = (source.parent / target_text).resolve(strict=False)
            if not _is_within(target, root):
                issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, "path escapes documentation root"))
                continue
            if not target.exists():
                issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, "target does not exist"))
                continue
            fragment = unquote(parsed.fragment)
            if fragment and target.suffix.lower() in _MARKDOWN_SUFFIXES and target.is_file():
                try:
                    if target not in cache:
                        target_text = target.read_text(encoding="utf-8")
                        cache[target] = (target_text, _anchors(target_text))
                    anchors = cache[target][1]
                except (OSError, UnicodeError) as exc:
                    issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, f"cannot read anchor target ({exc})"))
                    continue
                if fragment not in anchors:
                    issues.append(Issue(source, text.count("\n", 0, offset) + 1, destination, f"anchor #{fragment} not found"))
    return issues, len(files)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="markdown-link-audit",
        description="Check relative inline Markdown links and local Markdown anchors.",
    )
    parser.add_argument("directory", nargs="?", default=".", help="documentation root (default: current directory)")
    args = parser.parse_args(argv)
    root_arg = Path(args.directory)
    try:
        if not root_arg.is_dir():
            print(f"markdown-link-audit: not a directory: {root_arg}", file=sys.stderr)
            return 2
        root = root_arg.resolve(strict=True)
        issues, checked = audit(root)
    except (OSError, UnicodeError, RuntimeError) as exc:
        print(f"markdown-link-audit: cannot audit {root_arg}: {exc}", file=sys.stderr)
        return 2
    for issue in issues:
        rel = issue.source.relative_to(root).as_posix()
        print(f"{rel}:{issue.line}: broken link {issue.destination!r} ({issue.reason})")
    if issues:
        print(f"Found {len(issues)} broken link(s) in {checked} Markdown file(s).", file=sys.stderr)
        return 1
    print(f"OK: checked {checked} Markdown file(s); no broken local links.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
