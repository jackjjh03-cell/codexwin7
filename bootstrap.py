"""Set up a private Python environment and start the desktop app."""

import hashlib
import os
import struct
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

SOURCE = Path(__file__).resolve().parent
REQUIREMENTS = SOURCE / "requirements.txt"
PROBE = (
    "import certifi, rsa, sqlite3, tkinter"
)


@contextmanager
def setup_lock(path):
    # Operating-system locks release automatically if setup is interrupted.
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            if path.stat().st_size == 0:
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise RuntimeError("Setup is already running. Wait for it to finish and try again.") from None
        else:
            import fcntl

            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise RuntimeError("Setup is already running. Wait for it to finish and try again.") from None
        yield


def python_for(data):
    runtime_id = hashlib.sha256(os.fsencode(sys.executable)).hexdigest()[:12]
    name = "{}-{}-{}".format(sys.implementation.cache_tag, struct.calcsize("P") * 8, runtime_id)
    environment = data / "runtimes" / name
    executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    stamp = environment / "requirements.sha256"
    digest = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    with setup_lock(data / "setup.lock"):
        if not executable.is_file():
            subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
        installed = stamp.exists() and stamp.read_text(encoding="ascii") == digest
        if installed:
            result = subprocess.run([str(executable), "-I", "-c", PROBE], capture_output=True)
            if result.returncode == 0:
                return executable
        print("Installing dependencies into the app's private Python environment…", flush=True)
        wheelhouse = SOURCE / "wheels"
        package_source = ["--no-index", "--find-links", str(wheelhouse)] if wheelhouse.is_dir() else []
        subprocess.run([
            str(executable), "-I", "-m", "pip", "--isolated", "install",
            "--disable-pip-version-check", "--no-input", "--only-binary=:all:",
            *package_source, "-r", str(REQUIREMENTS),
        ], check=True)
        subprocess.run([str(executable), "-I", "-c", PROBE], check=True)
        stamp.write_text(digest, encoding="ascii")
    return executable


def main():
    if sys.version_info < (3, 8):
        print("Install Python 3.8.10 on Windows 7 SP1 and run Start.cmd again.")
        return 1
    try:
        data = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".config") / "ProjectFileAssistant"
        data.mkdir(parents=True, exist_ok=True)
        executable = python_for(data)
        return subprocess.call([str(executable), "-E", str(SOURCE / "app.py")], cwd=str(SOURCE))
    except subprocess.CalledProcessError:
        print("Setup could not finish. Check the error above and your Python installation, then run Start.cmd again.")
    except (OSError, RuntimeError) as error:
        print(error)
    return 1


if __name__ == "__main__":
    sys.exit(main())
