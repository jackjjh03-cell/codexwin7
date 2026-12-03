"""Resolve and run an explicitly approved executable in the project directory."""

import codecs
import locale
import os
import shutil
import signal
import subprocess
import threading
import time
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


def run(argv, folder, *, stop=None, on_output=None, timeout=TIMEOUT):
    captured = bytearray()
    encoding = locale.getpreferredencoding(False)
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
    with subprocess.Popen(
        argv, executable=argv[0], cwd=str(folder), stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **flags,
    ) as process:
        stream = process.stdout

        def drain():
            decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
            try:
                while True:
                    chunk = stream.read1(4096)
                    if not chunk:
                        break
                    part = chunk[:max(0, OUTPUT_LIMIT - len(captured))]
                    captured.extend(part)
                    if on_output and part:
                        on_output(decoder.decode(part))
                    if len(chunk) > len(part) and len(captured) == OUTPUT_LIMIT:
                        captured.append(0)
            except (OSError, ValueError):
                pass
            finally:
                if on_output:
                    on_output(decoder.decode(b"", final=True))

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        deadline = time.monotonic() + timeout if timeout is not None else None
        header = ""
        while process.poll() is None:
            if stop is not None and stop.is_set():
                header = "Stopped by user"
            elif deadline is not None and time.monotonic() >= deadline:
                header = "Timed out after {} seconds".format(timeout)
            if header:
                stop_process(process)
            try:
                process.wait(timeout=0.12)
            except subprocess.TimeoutExpired:
                continue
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

    header = header or "Exit code {}".format(process.returncode)
    text = result[:OUTPUT_LIMIT].decode(encoding, errors="replace")
    if len(result) > OUTPUT_LIMIT or reader.is_alive():
        text += "\n[Output truncated]"
    return header + "\n\n" + text


def stop_process(process):
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run(
                [str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def close_after_read(reader, stream):
    reader.join()
    stream.close()
