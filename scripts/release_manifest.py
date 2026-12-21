"""Canonical sha256sum format shared by staging, Windows builds and Linux signing."""


def manifest_bytes(root, files, digest):
    ordered = sorted(files, key=lambda path: path.relative_to(root).as_posix())
    lines = []
    for path in ordered:
        name = path.relative_to(root).as_posix()
        if any(c in name for c in "\r\n\\") or ".." in path.parts:
            raise ValueError("Unsupported manifest path")
        lines.append(f"{digest(path)}  {name}\n")
    return "".join(lines).encode("utf-8")
