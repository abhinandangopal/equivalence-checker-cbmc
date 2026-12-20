"""Where the external tools live and how to call them.

CBMC 6.11 on this laptop needs a 64-bit GCC as its preprocessor (``--gcc``).
The old 32-bit C:\\MinGW gcc breaks it, so the WinLibs 64-bit GCC is put first
on PATH for every subprocess we start. Both folders can be overridden with the
EQUIV_GCC_DIR and EQUIV_CBMC_DIR environment variables.
"""
import os
import shutil
import subprocess
import sys
import tarfile
import io
import urllib.request

DEFAULT_GCC_DIR = (
    r"C:\Users\ASUS\AppData\Local\Microsoft\WinGet\Packages"
    r"\BrechtSanders.WinLibs.POSIX.UCRT_Microsoft.Winget.Source_8wekyb3d8bbwe\mingw64\bin"
)
DEFAULT_CBMC_DIR = r"C:\Users\ASUS\cbmc\cbmc\bin"

GCC_DIR = os.environ.get("EQUIV_GCC_DIR", DEFAULT_GCC_DIR)
CBMC_DIR = os.environ.get("EQUIV_CBMC_DIR", DEFAULT_CBMC_DIR)

# On a Linux server (Streamlit Community Cloud) CBMC is not installed: the official release package is
# downloaded once and unpacked into the home folder.
CBMC_DEB_URL = ("https://github.com/diffblue/cbmc/releases/download/cbmc-6.11.0/"
                "ubuntu-22.04-cbmc-6.11.0-Linux.deb")
LINUX_CBMC_HOME = os.path.join(os.path.expanduser("~"), ".cbmc-6.11")
if sys.platform.startswith("linux") and "EQUIV_CBMC_DIR" not in os.environ:
    CBMC_DIR = os.path.join(LINUX_CBMC_HOME, "usr", "bin")


def _unpack_deb(data, dest):
    """Unpack the data part of a .deb (an ar archive) into dest."""
    if not data.startswith(b"!<arch>\n"):
        raise RuntimeError("not a .deb file")
    pos = 8
    while pos < len(data):
        name = data[pos:pos + 16].decode().strip().rstrip("/")
        size = int(data[pos + 48:pos + 58].decode().strip())
        body = data[pos + 60:pos + 60 + size]
        pos += 60 + size + (size % 2)
        if name.startswith("data.tar"):
            if name.endswith(".zst"):
                import zstandard
                body = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(body)).read()
                mode = "r:"
            else:
                mode = "r:*"
            with tarfile.open(fileobj=io.BytesIO(body), mode=mode) as t:
                t.extractall(dest)
            return
    raise RuntimeError("no data part in the .deb file")


def ensure_cbmc():
    """Make sure cbmc can be found; on Linux download it if needed. Returns a message or None."""
    if which("cbmc"):
        return None
    if not sys.platform.startswith("linux"):
        return "cbmc was not found on PATH."
    try:
        os.makedirs(LINUX_CBMC_HOME, exist_ok=True)
        with urllib.request.urlopen(CBMC_DEB_URL, timeout=300) as r:
            data = r.read()
        _unpack_deb(data, LINUX_CBMC_HOME)
        for f in os.listdir(CBMC_DIR):
            os.chmod(os.path.join(CBMC_DIR, f), 0o755)
    except Exception as e:  # noqa: BLE001
        return f"could not install CBMC: {e}"
    return None if which("cbmc") else "CBMC was downloaded but cbmc is still not found."


def tool_env():
    """Environment for subprocesses: 64-bit GCC and CBMC first on PATH."""
    env = os.environ.copy()
    extra = [d for d in (GCC_DIR, CBMC_DIR) if d and os.path.isdir(d)]
    env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    return env


def which(tool):
    return shutil.which(tool, path=tool_env()["PATH"])


def tool_status():
    """Return a dict tool -> path (or None) for display in the UI."""
    return {"cbmc": which("cbmc"), "gcc": which("gcc")}
