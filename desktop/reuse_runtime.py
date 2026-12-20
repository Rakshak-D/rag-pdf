"""Copy only the embedded site packages from a hash-verified portable archive."""
from pathlib import Path, PurePosixPath
import sys
from zipfile import ZipFile


def main(archive: Path, output: Path) -> None:
    prefix = "runtime/Lib/site-packages/"
    expected = {
        pin.replace("==", "-") + ".dist-info"
        for file in ("requirements.txt", "requirements/compact.txt")
        for pin in Path(file).read_text().splitlines() if "==" in pin and not pin.startswith("#")
    }
    with ZipFile(archive) as bundle:
        files = [name for name in bundle.namelist() if name.startswith(prefix)]
        found = {name.split("/")[3] for name in files if name.endswith(".dist-info/METADATA")}
        if expected != found:
            raise ValueError("Rebuild with pip after changing runtime pins")
        for name in files:
            if ".." in PurePosixPath(name).parts or "\\" in name or ":" in name:
                raise ValueError("Invalid runtime path")
            bundle.extract(name, output)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
