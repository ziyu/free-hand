"""Carrying text from the screen into a file: what a run has read so far, and adding it to a notes file.

The model never carries the text itself: it asks for a read, the words are kept here whole, and
save adds them to the file after you have seen them. So they outlast scrolling and another app.
"""
import shutil
import time
from pathlib import Path

KINDS = (".txt", ".md", ".markdown", ".org", ".rst", ".csv")  # notes: never a script or a config
MOST = 200_000        # characters kept in one run
LARGEST = 5_000_000   # bytes of a file it adds to


def _plain(line):
    return " ".join(line.split()).casefold()


class Kept:
    """The text read in one run. After a scroll the next read starts with lines it already has:
    those are joined, not kept twice."""

    def __init__(self):
        self.lines, self.unsaved = [], False

    def __bool__(self):
        return bool(self.lines)

    @property
    def text(self):
        return "\n".join(self.lines)

    def add(self, text) -> int:
        """Adds what is new in it; how many lines that was."""
        new = [line.rstrip() for line in text.strip("\n").splitlines()]
        have, come = [_plain(line) for line in self.lines], [_plain(line) for line in new]
        if any(come == have[i:i + len(come)] for i in range(len(have) - len(come) + 1)):
            return 0  # the same screen again
        # the longest end of what it has that the new text begins with
        over = next((n for n in range(min(len(have), len(come)), 0, -1) if have[-n:] == come[:n]), 0)
        new = new[over:]
        if len(self.text) + sum(map(len, new)) > MOST:
            raise ValueError("that is more text than one run can keep: save it first")
        self.lines += new
        self.unsaved = True
        return len(new)

    def saved(self):
        self.lines, self.unsaved = [], False


def target(name) -> Path:
    """The file to add to, or ValueError with the reason it won't."""
    home = Path.home().resolve()
    path = Path(str(name).strip()).expanduser()
    if not path.is_absolute():
        raise ValueError(f"{name} is not a full path: find it with files_search")
    path = path.resolve()  # a link counts as where it leads
    if not path.is_relative_to(home) or any(p.startswith(".") for p in path.relative_to(home).parts):
        raise ValueError(f"{path} is not among your own files: only visible files in your home folder")
    if path.suffix.lower() not in KINDS:
        raise ValueError(f"{path.name} is not a notes file ({' '.join(KINDS)})")
    if not path.parent.is_dir():
        raise ValueError(f"there is no folder {path.parent}")
    if path.exists():
        if not path.is_file() or path.stat().st_size > LARGEST:
            raise ValueError(f"{path} is not a text file it can add to")
        try:
            path.read_bytes().decode()
        except UnicodeDecodeError:
            raise ValueError(f"{path} is not plain text") from None
    return path


def add_to(path, text, backups) -> None:
    """Adds the text at the end; nothing in the file is changed. The file as it was goes to backups."""
    before = b""
    if path.exists():
        before = path.read_bytes()
        backups.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backups / f"{time.strftime('%Y%m%d-%H%M%S')}-{path.name}")
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(("" if not before or before.endswith(b"\n") else "\n") + text.rstrip("\n") + "\n")
