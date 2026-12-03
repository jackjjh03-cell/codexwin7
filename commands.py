"""Resolve and run an explicitly approved executable in the project directory."""

import locale
import os
import shutil
import subprocess
import threading
from pathlib import Path

OUTPUT_LIMIT = 24_000
TIMEOUT = 120


def validate(argv):
    if (
        not isinstance(argv, list) or not 1 <= len(argv) <= 32
        or not all(isinstance(part, str) and len(part) <= 2048 and
                   all(character.isprintable() for character in part) for part in argv)
        or not argv[0] or any(character in argv[0] for character in "/\\:")
    ):
        raise ValueError("Use an executable name and separate command arguments.")
    if os.name == "nt" and Path(argv[0]).suffix.lower() not in ("", ".exe"):
        raise ValueError("Choose a Windows executable. Batch files are not supported.")
    return argv


def resolve(argv):
    validate(argv)
    name = argv[0]
    if os.name == "nt" and not name.lower().endswith(".exe"):
        name += ".exe"
    if os.name == "nt":
        # Python 3.8's shutil.which searches the current directory on Windows.
        # Search absolute PATH entries explicitly instead.
        executable = next((
            str(Path(folder) / name) for folder in os.get_exec_path()
            if Path(folder).is_absolute() and (Path(folder) / name).is_file()
        ), None)
    else:
        folders = [folder for folder in os.get_exec_path() if Path(folder).is_absolute()]
        executable = shutil.which(name, path=os.pathsep.join(folders)) if folders else None
    if not executable:
        raise ValueError("Could not find {} on PATH.".format(name))
    return [executable] + argv[1:]


def run(argv, folder):
    captured = bytearray()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with subprocess.Popen(
        argv, executable=argv[0], cwd=str(folder), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags,
    ) as process:
        stream = process.stdout

        def drain():
            try:
                while True:
                    chunk = stream.read1(4096)
                    if not chunk:
                        break
                    captured.extend(chunk[:max(0, OUTPUT_LIMIT + 1 - len(captured))])
            except (OSError, ValueError):
                pass

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        timed_out = False
        try:
            status = process.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
            status = process.wait()
        reader.join(timeout=2)
        if reader.is_alive():
            # A child process may still own the write end of the pipe. Do not
            # wait indefinitely for its output after the approved process exits.
            result = bytes(captured)
            # Popen's context manager would otherwise close a blocked stream.
            # The daemon reader will close it after EOF instead.
            process.stdout = None
            threading.Thread(target=close_after_read, args=(reader, stream), daemon=True).start()
        else:
            result = bytes(captured)

    header = "Timed out after {} seconds".format(TIMEOUT) if timed_out else "Exit code {}".format(status)
    text = result[:OUTPUT_LIMIT].decode(locale.getpreferredencoding(False), errors="replace")
    if len(result) > OUTPUT_LIMIT or reader.is_alive():
        text += "\n[Output truncated]"
    return header + "\n\n" + text


def close_after_read(reader, stream):
    reader.join()
    stream.close()
