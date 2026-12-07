"""Atomic private token exports. Filenames are stable hashes, never raw emails."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile

from .core import ConversionError


def account_path(folder: Path, email: str) -> Path:
    digest = hashlib.sha256(email.casefold().encode("utf-8")).hexdigest()[:24]
    return folder / f"openai-{digest}.json"


def _reject_links(path: Path) -> None:
    """Reject symlinks and Windows reparse points, including junction ancestors."""
    absolute = path.absolute()
    for part in (absolute, *absolute.parents):
        try:
            metadata = part.lstat()
        except FileNotFoundError:
            continue
        # st_file_attributes is available on Windows in Python 3.11 as well.
        if stat.S_ISLNK(metadata.st_mode) or getattr(metadata, "st_file_attributes", 0) & 0x400:
            raise ConversionError("unsafe_output_path")


def prepare_output(folder: Path) -> None:
    """Fail before sign-in if atomic exports cannot be saved; leave no probe behind."""
    try:
        _reject_links(folder)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix=".a2ac-check-", dir=folder) as probe:
            write_json(Path(probe) / "probe.json", {})
    except ConversionError as exc:
        if exc.code == "unsafe_output_path":
            raise
        raise ConversionError("output_unwritable") from None
    except OSError:
        raise ConversionError("output_unwritable") from None


def write_json(path: Path, data: dict, *, overwrite: bool = False) -> None:
    temporary: Path | None = None
    try:
        # Check ancestors before mkdir or any write can traverse a junction.
        _reject_links(path)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, name = tempfile.mkstemp(prefix=".a2ac-", suffix=".tmp", dir=path.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(temporary, path)
        else:
            # Atomic no-clobber publish: a concurrent writer cannot replace an existing token.
            os.link(temporary, path)
        if temporary.exists():
            temporary.unlink()
    except FileExistsError:
        raise ConversionError("output_exists") from None
    except (OSError, TypeError, ValueError):
        raise ConversionError("output_write_failed") from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
