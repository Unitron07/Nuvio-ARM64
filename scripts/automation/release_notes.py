"""Compose the public ARM64 release body: a fixed install header plus the upstream notes.

Usage: release_notes.py candidate.json installer-name source-archive-name > body.md
Standard library only. Upstream text is copied verbatim except that @mentions are
quoted (so upstream contributors are not notified by this fork) and bare #123
references are qualified so they keep pointing at the upstream repository.
"""
import json
import re
import sys

UPSTREAM = "NuvioMedia/NuvioDesktop"
MENTION = re.compile(r"(?<![\w`/.@-])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?![\w/-])")
ISSUE_REF = re.compile(r"(?<![\w/&#`])#(\d+)\b")
FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"(`+)(.*?)\1")


def _rewrite_prose(text):
    text = MENTION.sub(lambda m: f"`@{m.group(1)}`", text)
    return ISSUE_REF.sub(lambda m: f"{UPSTREAM}#{m.group(1)}", text)


def _rewrite_line(line):
    # Leave inline code spans untouched; rewrite only the prose between them.
    out, last = [], 0
    for match in INLINE_CODE.finditer(line):
        out.append(_rewrite_prose(line[last:match.start()]))
        out.append(match.group(0))
        last = match.end()
    out.append(_rewrite_prose(line[last:]))
    return "".join(out)


def neutralize(notes):
    lines, fenced = [], False
    for line in (notes or "").replace("\r\n", "\n").split("\n"):
        if FENCE.match(line):
            fenced = not fenced
            lines.append(line)
        else:
            lines.append(line if fenced else _rewrite_line(line))
    return "\n".join(lines).strip()


def compose(candidate, installer, source_archive):
    tag = candidate["upstream_tag"]
    url = candidate["upstream_url"]
    version = candidate["version"]
    preview = ("**Pre-release, testers only.** Same status as upstream: expect breaking changes.\n\n"
               if candidate.get("prerelease") else "")
    notes = neutralize(candidate.get("upstream_release_notes", "")) or "_Upstream published no release notes._"
    return (
        f"Native Windows ARM64 build of [Nuvio Desktop {tag}]({url}) for Snapdragon X PCs "
        "such as the Surface Pro 11.\n\n"
        f"{preview}"
        "## Install or update\n"
        f"1. Download `{installer}` below.\n"
        "2. Compare its SHA-256 with `SHA256SUMS.txt`:\n"
        f"   `Get-FileHash .\\{installer}`\n"
        "3. Run it. It installs for the current user as **Nuvio-ARM64**, with the same upgrade identity "
        "as earlier ARM64 builds.\n\n"
        "The MSI is **not code-signed**. SmartScreen will warn; choose **More info → Run anyway**. "
        "It installs separately from official Nuvio, but both use the same `%APPDATA%\\Nuvio` profile, "
        "so don't run them at the same time.\n\n"
        f"Source: application commit `{candidate['downstream_sha']}`; the matching native media source is "
        f"attached as `{source_archive}`.\n\n"
        f"## Upstream release notes ({tag})\n"
        f"_Copied from {url}. Version {version} is this fork's ARM64 build of that release._\n\n"
        f"{notes}\n"
    )


def main():
    with open(sys.argv[1], encoding="utf-8") as handle:
        candidate = json.load(handle)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(compose(candidate, sys.argv[2], sys.argv[3]))


if __name__ == "__main__":
    main()
