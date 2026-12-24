"""Finds new releases on GitHub and installs them."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from . import __version__

LATEST = "https://api.github.com/repos/SudoNilSpace/wisp-desktop-pet/releases/latest"
PAGE = "https://github.com/SudoNilSpace/wisp-desktop-pet/releases/latest"
DOWNLOADS = "https://github.com/SudoNilSpace/wisp-desktop-pet/releases/download/"
HERE = Path(__file__).resolve().parent.parent


class UpdateError(Exception):
    """A problem worth showing to the user as is."""


def numbers(version):
    return tuple(int(part) for part in version.lstrip("v").split("."))


def fetch(url, timeout=30):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "wisp-desktop-pet"}), timeout=timeout)


def check():
    """The latest release as {"version", "files"} if it's newer than this one, else None."""
    try:
        with fetch(LATEST) as response:
            release = json.load(response)
        version = release["tag_name"].lstrip("v")
        if numbers(version) <= numbers(__version__):
            return None
        return {"version": version, "files": {a["name"]: a for a in release["assets"]}}
    except (OSError, ValueError, KeyError, TypeError) as err:
        raise UpdateError(f"Couldn't check for updates: {err}") from err


def how():
    """How this copy was installed: "setup", "portable", "git" or None."""
    if getattr(sys, "frozen", False):
        installed = (Path(sys.executable).parent / "unins000.exe").exists()
        return "setup" if installed else "portable"
    return "git" if (HERE / ".git").exists() else None


def download(release, name, target, progress):
    """Save one of the release's files, making sure it is exactly what was published."""
    file = release["files"].get(name)
    if not file:
        raise UpdateError(f"Version {release['version']} has no {name}.")
    kind, _, expected = (file.get("digest") or "").partition(":")
    if kind != "sha256" or not file["browser_download_url"].startswith(DOWNLOADS):
        raise UpdateError("That download can't be verified, so I didn't install it.")
    digest, done = hashlib.sha256(), 0
    try:
        with fetch(file["browser_download_url"], 60) as response, open(target, "wb") as out:
            while chunk := response.read(1 << 18):
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(min(done * 100 // max(file["size"], 1), 100))
    except OSError as err:
        Path(target).unlink(missing_ok=True)
        raise UpdateError(f"The download failed: {err}") from err
    if digest.hexdigest() != expected:
        Path(target).unlink(missing_ok=True)
        raise UpdateError("The download was damaged, so I didn't install it.")


def install(release, progress=lambda percent: None):
    """Prepare the update. Returns a function to call once the pet has closed."""
    kind = how()
    if kind == "setup":
        setup = Path(tempfile.mkdtemp(prefix="wisp-update-")) / "WispSetup.exe"
        download(release, "WispSetup.exe", setup, progress)
        return lambda: launch(setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/relaunch=1")
    if kind == "portable":
        exe = Path(sys.executable)
        fresh, old = exe.with_name("Wisp.new.exe"), exe.with_name("Wisp.old.exe")
        download(release, "Wisp.exe", fresh, progress)
        try:
            # Windows lets a running program be renamed, just not replaced.
            old.unlink(missing_ok=True)
            os.replace(exe, old)
            try:
                os.replace(fresh, exe)
            except OSError:
                os.replace(old, exe)
                raise
        except OSError as err:
            fresh.unlink(missing_ok=True)
            raise UpdateError(f"Couldn't replace {exe}: {err}") from err
        return lambda: launch(exe, "--updated")
    if kind == "git":
        try:
            pull = subprocess.run(["git", "-C", HERE, "pull", "--ff-only"], text=True,
                                  capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise UpdateError(f"Couldn't run git: {err}") from err
        if pull.returncode:
            raise UpdateError(f"git couldn't update: {pull.stderr.strip()[-300:]}")
        script = str(HERE / "pet.py")
        return lambda: os.execv(sys.executable, [sys.executable, script])
    raise UpdateError(f"This copy can't update itself. Download the new version from {PAGE}")


def launch(program, *arguments):
    # Tells PyInstaller this is a new program, not a helper of the one closing.
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    subprocess.Popen([str(program), *arguments], env=env, cwd=Path(program).parent,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def tidy():
    """Remove the previous version left by a portable update."""
    if how() == "portable":
        try:
            Path(sys.executable).with_name("Wisp.old.exe").unlink(missing_ok=True)
        except OSError:
            pass  # still closing; next time, then
