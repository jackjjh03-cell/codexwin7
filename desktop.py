"""Open explicitly selected items through the Windows shell."""

import os


def available():
    return os.name == "nt"


def open_item(path, *, administrator=False):
    if not available():
        raise ValueError("This desktop action is available on Windows.")
    if not path.is_absolute() or not path.exists():
        raise ValueError("Choose an existing file or folder.")
    if administrator and (not path.is_file() or path.suffix.lower() != ".exe"):
        raise ValueError("Choose a Windows .exe to run as administrator.")
    try:
        # The runas verb hands authorization to Windows' own UAC UI.
        os.startfile(str(path), "runas" if administrator else "open")
    except OSError as error:
        if getattr(error, "winerror", None) == 1223:
            return False
        raise
    return True
