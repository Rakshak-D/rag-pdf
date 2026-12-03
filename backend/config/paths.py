"""Path containment helpers for workbench-owned storage."""

from __future__ import annotations

import os
from pathlib import Path
import re


class PathContainmentError(ValueError):
    """Raised when a candidate path is outside an owned storage root."""


_EXTENDED = "\\\\?\\"
_RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|conin\$|conout\$|com[1-9\u00b9\u00b2\u00b3]|lpt[1-9\u00b9\u00b2\u00b3])(?:\..*)?$")


def _means_the_same_unprefixed(short: str) -> bool:
    """Whether Windows reads this path the same with and without the extended-length prefix: it is
    short enough, and no part of it is a name that the plain form would rewrite."""
    return len(short) < 260 and not any(part.endswith((".", " ")) or _RESERVED.match(part)
                                        for part in short.split("\\")[1:] if part)


def resolve_stable(path: str | Path) -> Path:
    """``Path.resolve(strict=False)`` with one spelling for one place.

    On Windows, CPython's ``realpath`` gets the system's final path with the ``\\\\?\\`` prefix and
    removes it only after a *second* look-up of the short spelling succeeds. While another process is
    linking or removing a name of the same file, as in publication by hard link, that second look-up
    can fail, so two resolutions of one unchanged path differ by the prefix alone (BH-06 in
    docs/product/BUG-HUNT.md). Comparing those strings then reports a redirection that did not happen.
    The prefix is removed here whenever both spellings mean the same thing; links and junctions are
    resolved exactly as before.
    """
    resolved = Path(path).resolve(strict=False)
    text = str(resolved)
    if os.name != "nt" or not text.startswith(_EXTENDED) or str(path).startswith(_EXTENDED):
        return resolved
    if text.startswith(_EXTENDED + "UNC\\"):
        short = "\\\\" + text[len(_EXTENDED) + 4:]
    elif re.match(r"[A-Za-z]:\\", text[len(_EXTENDED):]):
        short = text[len(_EXTENDED):]
    else:
        return resolved  # a volume or device path has no plain spelling
    return Path(short) if _means_the_same_unprefixed(short) else resolved


def resolve_owned_path(root: str | Path, candidate: str | Path) -> Path:
    """Resolve ``candidate`` and require it to remain under ``root``.

    ``Path.resolve`` is intentionally performed before containment checking so
    existing symlinks in the path cannot redirect a workbench-owned location.
    No directory is created by this function.
    """

    root_path = resolve_stable(Path(root).expanduser())
    candidate_path = Path(candidate).expanduser()
    resolved = resolve_stable(candidate_path if candidate_path.is_absolute() else root_path / candidate_path)
    try:
        resolved.relative_to(root_path)
    except ValueError as exc:
        raise PathContainmentError(
            f"storage path {candidate!s} resolves outside owned root {root_path}"
        ) from exc
    return resolved


def resolve_disjoint_paths(
    first: str | Path,
    second: str | Path,
    *,
    first_label: str = "first path",
    second_label: str = "second path",
) -> tuple[Path, Path]:
    """Resolve two paths and require that neither contains the other.

    This is deliberately side-effect-free and uses ``strict=False`` so it can
    validate a storage location before that location exists.  The check is
    symmetric: source and storage roots must be separate trees in either
    argument order.
    """

    first_path = resolve_stable(Path(first).expanduser())
    second_path = resolve_stable(Path(second).expanduser())
    overlaps = (
        first_path == second_path
        or first_path.is_relative_to(second_path)
        or second_path.is_relative_to(first_path)
    )
    if overlaps:
        raise PathContainmentError(
            f"{first_label} and {second_label} must be disjoint; "
            f"resolved paths overlap: {first_path} and {second_path}"
        )
    return first_path, second_path
