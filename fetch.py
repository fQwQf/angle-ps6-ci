"""Fetch only public upstream source, and verify the patch identity."""
import subprocess
from pathlib import Path

PS6 = "020c4fcac2e5ea0d822a876e6de58abdb9986707"
BASE = "ea2608deb110fd5ec6277a558a0b8b909e143d0b"

if __name__ == "__main__":
    subprocess.run(["git", "init", "--quiet", "angle"], check=True)
    def git(*args):
        return subprocess.check_output(["git", "-C", "angle", *args], text=True).strip()
    git("fetch", "--quiet", "--depth=2", "https://chromium.googlesource.com/angle/angle",
        "refs/changes/73/8598773/6")
    if git("rev-parse", "FETCH_HEAD") != PS6 or git("rev-parse", "FETCH_HEAD^") != BASE:
        raise RuntimeError("Unexpected patch or parent")
    git("checkout", "--quiet", "--detach", PS6)
    print(f"PS6 {PS6}, parent {BASE}")
