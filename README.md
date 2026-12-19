# markdown-link-audit

A tiny, dependency-free Python CLI that checks relative inline Markdown links and images in a documentation tree. It reports source file and line numbers, validates local Markdown heading/HTML anchors, and refuses links whose resolved paths leave the chosen documentation root.

## Requirements

- Python 3.10 or newer
- Python standard library only; no network access

## Run

From this directory:

```sh
python -m markdown_link_audit ./docs
```

Or point Python at the package directory from anywhere:

```sh
PYTHONPATH=/path/to/markdown-link-audit python -m markdown_link_audit /path/to/docs
```

The directory argument is optional and defaults to the current directory. Markdown extensions scanned: `.md`, `.markdown`, `.mdown`, and `.mkdn` (case-insensitive). Symlinked directories and Markdown source files are not scanned. A link may resolve through a symlink only when its final resolved target remains inside the documentation root.

Example source:

```markdown
See [the setup guide](guides/setup.md#install) and the [API](api.md).
![diagram](images/architecture.svg)
```

Example output:

```text
guides/start.md:12: broken link 'guides/missing.md' (target does not exist)
guides/start.md:18: broken link 'setup.md#no-such-heading' (anchor #no-such-heading not found)
Found 2 broken link(s) in 4 Markdown file(s).
```

Exit status is `0` for a clean audit, `1` when broken/unsafe local links are found, and `2` for an invalid directory or an I/O/decoding problem. Diagnostics go to stdout; the summary/error status goes to stderr on failure. Run the offline suite with:

```sh
python -m unittest discover -s tests -v
```

## What it checks

- Inline links and images written as `[label](target)` or `![alt](target)`, including angle-bracket destinations, spaces between `(` and the destination, and balanced parentheses within an unquoted destination.
- Relative filesystem targets (including non-Markdown assets), URL-percent-encoded paths, and links with a query string.
- Markdown fragments on Markdown files: ATX heading slugs (GitHub-style lowercase/punctuation removal, duplicate headings gain `-1`, `-2`, …) and explicit HTML `id`/`name` attributes. Fragment comparisons are exact and case-sensitive.
- Link source line numbers, with fenced code, inline code, and HTML comments ignored.
- Path traversal and symlink escapes: links that resolve outside the canonical root are reported, not followed/read.

## Deliberate limitations

This is a small static checker, not a complete CommonMark parser. It does **not** parse reference-style links/definitions, HTML `href`/`src` links, links nested in complex bracketed labels, escaped-newline destinations, or Markdown dialect extensions. It masks fenced and inline code and comments, but does not model every Markdown block/container rule. Heading slugging follows a documented GitHub-like subset; custom renderer rules may differ. It validates anchors only for Markdown targets; fragments on other existing assets are not checked. URI-scheme URLs (for example `https:`, `mailto:`, or `javascript:`) and protocol-relative URLs are treated as external and skipped; network reachability is never tested. Non-Markdown directories are accepted as existing targets. Files must be readable UTF-8. No files are modified.

This tool is intended for local documentation quality checks, not as a security boundary for untrusted concurrent filesystem changes.
