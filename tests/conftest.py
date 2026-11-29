"""Session-wide test environment.

Test scratch lives in ``.local-test-tmp/`` inside the checkout; pytest's own
``--basetemp`` is ``.local-test-tmp/pytest``. Some research tests require
``tmp_path`` to sit inside the process temporary directory, while the legacy
launcher test requires it to be outside ``.local-temp/``. Using the parent of
the base temp directory as the session's (and child processes') temporary
directory satisfies both.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile


def pytest_configure(config) -> None:
    basetemp = config.option.basetemp
    if not basetemp:
        return
    root = Path(basetemp).resolve().parent
    root.mkdir(parents=True, exist_ok=True)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(root)
    tempfile.tempdir = str(root)
