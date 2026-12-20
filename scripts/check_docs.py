"""Check repository-relative documentation links without network access."""
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

root = Path(__file__).resolve().parents[1]
files = set(subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0"))
bad = []
count = 0
for path in sorted(files):
    if not path.endswith(".md"):
        continue
    source = (root / path).read_text(encoding="utf-8")
    source = re.sub(r"^```.*?^```", "", source, flags=re.S | re.M)
    for href in re.findall(r"\]\(([^\s)]+)\)|<img\s+src=\"([^\"]+)\"", source):
        link = urlsplit(href[0] or href[1])
        if link.scheme or link.netloc:
            continue
        target = root / path
        if link.path:
            target = (target.parent / unquote(link.path)).resolve()
        count += 1
        if not target.is_relative_to(root) or not target.exists():
            bad.append((path, link.geturl()))
        elif target.is_file() and target.relative_to(root).as_posix() not in files:
            bad.append((path, link.geturl()))
        elif link.fragment and target.suffix == ".md":
            headings = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), re.M)
            anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
            if unquote(link.fragment) not in anchors:
                bad.append((path, link.geturl()))
for source, link in bad:
    print(source, "->", link)
print(count, "local links checked,", len(bad), "unresolved")
raise SystemExit(bool(bad))
