"""BH-06: one place has one spelling, and redirection is still refused."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

from backend.config.paths import PathContainmentError, resolve_owned_path, resolve_stable
from backend.experiments.artifact_store import ArtifactIntegrityError, ExperimentArtifactStore


windows = pytest.mark.skipif(os.name != "nt", reason="the extended-length prefix is a Windows spelling")
DIGEST = "ab" + "0" * 62


def prefixed_on_alternate_calls(monkeypatch, parity: int):
    """What CPython's realpath does while a hard link is being published: some calls keep the prefix."""
    original = Path.resolve
    calls = [0]

    def flaky(self, strict=False):
        result = original(self, strict=strict)
        calls[0] += 1
        text = str(result)
        return Path("\\\\?\\" + text) if calls[0] % 2 == parity and not text.startswith("\\\\?\\") else result

    monkeypatch.setattr(Path, "resolve", flaky)


@windows
@pytest.mark.parametrize("parity", [0, 1])
def test_a_prefix_that_comes_and_goes_is_not_a_redirection(tmp_path, monkeypatch, parity):
    store = ExperimentArtifactStore(tmp_path / "store")
    expected = store._destination("evaluation_result", DIGEST)
    plain = resolve_stable(tmp_path) / "x" / "y"
    prefixed_on_alternate_calls(monkeypatch, parity)
    for _ in range(4):  # every pairing of prefixed and plain results
        assert store._destination("evaluation_result", DIGEST) == expected
        assert resolve_owned_path(tmp_path, tmp_path / "x" / "y") == plain


@windows
def test_names_the_plain_spelling_would_rewrite_keep_their_prefix(monkeypatch):
    for text in ("\\\\?\\C:\\data\\ends with a dot.", "\\\\?\\C:\\data\\CON", "\\\\?\\C:\\" + "long\\" * 70 + "x",
                 "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\x"):
        monkeypatch.setattr(Path, "resolve", lambda self, strict=False, text=text: Path(text))
        assert str(resolve_stable("C:\\data\\whatever")) == text


def junction(link: Path, target: Path) -> None:
    if os.name != "nt":
        link.symlink_to(target, target_is_directory=True)
        return
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True)
    if made.returncode:
        pytest.skip(f"cannot create a junction: {made.stderr.strip()}")


@pytest.mark.parametrize("level", ["kind", "prefix"])
def test_a_junction_leading_out_of_the_store_is_still_refused(tmp_path, level):
    store_root, outside = tmp_path / "store", tmp_path / "outside"
    outside.mkdir()
    link = store_root / "evaluation_result" if level == "kind" else store_root / "evaluation_result" / DIGEST[:2]
    link.parent.mkdir(parents=True)
    junction(link, outside)
    with pytest.raises(ArtifactIntegrityError):
        ExperimentArtifactStore(store_root)._destination("evaluation_result", DIGEST)
    with pytest.raises(PathContainmentError):
        resolve_owned_path(store_root, link / "file.json")


@windows
def test_a_junction_is_refused_even_when_the_prefix_comes_and_goes(tmp_path, monkeypatch):
    store_root, outside = tmp_path / "store", tmp_path / "outside"
    outside.mkdir()
    store_root.mkdir()
    junction(store_root / "evaluation_result", outside)
    store = ExperimentArtifactStore(store_root)
    prefixed_on_alternate_calls(monkeypatch, 0)
    for _ in range(3):
        with pytest.raises(ArtifactIntegrityError):
            store._destination("evaluation_result", DIGEST)


@windows
@pytest.mark.parametrize("parity", [0, 1])
def test_the_publication_harness_is_not_misled_by_the_prefix_either(tmp_path, monkeypatch, parity):
    from tests.diagnostics.artifact_publisher import ArtifactPublishTrace

    prefixed_on_alternate_calls(monkeypatch, parity)
    for _ in range(4):
        assert ArtifactPublishTrace._is_within(tmp_path / "artifacts", tmp_path)
        assert not ArtifactPublishTrace._is_within(tmp_path.parent / "elsewhere", tmp_path)
