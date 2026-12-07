"""Replay mac-angle-chromium-try #44201, shard 0/20 on a hosted Metal Mac."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

ROOT = Path.cwd()
SRC = ROOT / "src"
OUT = SRC / "out/Release"
REPORT = ROOT / "shard-results"
REPORT.mkdir(exist_ok=True)
CHROMIUM = "36d2b16b185cffd579d4efba7ab1dd9071aaf29e"
CATAPULT = "6a342b1dcaad6ca32fd67d642fe68600a1e85969"
WEBGL = "714857a28445e8f5d8d6ae1c78498578009534d8"
# Nearest published ARM64 snapshot to Chromium commit position 1748995.
SNAPSHOT = "https://storage.googleapis.com/chromium-browser-snapshots/Mac_Arm/1748993"
# The December snapshot contains Chromium's companion change for the new
# primitive-restart behavior. Pin its browser, test source, and Catapult together.
if os.environ.get("DECEMBER_CHROME") == "true":
    CHROMIUM = "14cd8afe19f86c02af7de29fa58f13e5b1931c69"
    CATAPULT = "1d40c39baeae6a3d3dc2b52e9e9124120b2be458"
    SNAPSHOT = "https://storage.googleapis.com/chromium-browser-snapshots/Mac_Arm/1764456"
SHARD_DIGEST = "dc083483be9a8cc4dfbdf8717a26f66dff22a1d7729bff67adb65705f459d304"
TARGET = "WebglExtension_WEBGL_multi_draw"
FLAGS = ("--enable-logging=stderr --js-flags=--expose-gc --use-cmd-decoder=passthrough "
         "--use-gl=angle --use-angle=metal --enable-skia-graphite "
         "--enable-features=EGLDualGPURendering,ForceHighPerformanceGPUForWebGL")

def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

def checkout(dest, url, rev, paths):
    run("git", "init", "-q", str(dest))
    git = ["git", "-C", str(dest)]
    run(*git, "remote", "add", "origin", url)
    run(*git, "config", "remote.origin.promisor", "true")
    run(*git, "config", "remote.origin.partialclonefilter", "blob:none")
    run(*git, "sparse-checkout", "set", "--no-cone", "--stdin",
        input="".join("/" + path + "\n" for path in paths), text=True)
    run(*git, "fetch", "-q", "--depth=1", "--filter=blob:none", "origin", rev)
    run(*git, "checkout", "-q", "--detach", rev)

def browser():
    run("curl", "-fsSL", "--retry", "3", SNAPSHOT + "/REVISIONS",
        "-o", str(REPORT / "snapshot-revisions.json"))
    run("curl", "-fsSL", "--retry", "3", SNAPSHOT + "/chrome-mac.zip", "-o", "browser.zip")
    run("unzip", "-q", "browser.zip")
    return ROOT / "chrome-mac/Chromium.app"

def prepare(inventory=False):
    with concurrent.futures.ThreadPoolExecutor() as pool:
        chrome = None if inventory else pool.submit(browser)
        catapult = pool.submit(checkout, ROOT / "catapult-src", "https://chromium.googlesource.com/catapult",
                               CATAPULT, ["common", "dependency_manager", "devil", "systrace",
                                          "tracing", "third_party", "telemetry"])
        webgl = pool.submit(checkout, ROOT / "webgl-src", "https://github.com/KhronosGroup/WebGL.git",
                            WEBGL, ["sdk/tests"])
        checkout(SRC, "https://github.com/chromium/chromium.git", CHROMIUM, [
            ".gn", "DEPS", "chrome/VERSION", "content/test/gpu", "content/test/data/gpu",
            "tools/perf/core", "tools/perf/chrome_telemetry_build", "testing/scripts",
            "testing/variations", "testing/test_env.py", "testing/xvfb.py", "testing/test_results",
            "testing/unexpected_passes_common", "build/util", "build/android", "build/fuchsia/test",
            "build/gn_helpers.py", "third_party/test_fonts", "third_party/blink/tools/blinkpy",
            "build/skia_gold_common", "tools/json_to_struct", "tools/metrics", "tools/variations", "tools/valgrind", "tools/json_comment_eater",
            "tools/mb", "third_party/pyjson5", "third_party/pyyaml", "tools/python"])
        catapult.result()
        webgl.result()
        for dest, dirname in [("third_party/catapult", "catapult-src"), ("third_party/webgl/src", "webgl-src")]:
            p = SRC / dest
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.is_dir():
                p.rmdir()
            (ROOT / dirname).rename(p)
        app = chrome.result() if chrome else None
    # The CQ test isolate excludes unit tests for GPU developer tools.
    # A full source checkout would make typ discover those unrelated suites.
    for unit in (SRC / "content/test/gpu").rglob("*_unittest.py"):
        unit.unlink()
    OUT.mkdir(parents=True, exist_ok=True)
    if inventory:
        return
    app.rename(OUT / "Chromium.app")
    run("xattr", "-cr", str(OUT / "Chromium.app"))
    print((REPORT / "snapshot-revisions.json").read_text(), flush=True)

def dylibs():
    return (OUT / "Chromium.app/Contents/Frameworks/Chromium Framework.framework/Versions/Current/Libraries").resolve(strict=True)

def install(label):
    folder = dylibs()
    if label == "stock":
        print("Running the snapshot with its statically linked ANGLE", flush=True)
        return {}
    expected = {}
    for name in ("libGLESv2.dylib", "libEGL.dylib"):
        dest = folder / name
        if label != "stock":
            shutil.copy2(ROOT / "browser-libs" / label / name, dest)
            run("codesign", "--force", "--sign", "-", str(dest))
        expected[name] = hashlib.sha256(dest.read_bytes()).hexdigest()
    if label != "stock":
        # Chromium snapshots run ad-hoc signed on arm64. Preserve the original
        # executable entitlements while resealing the framework and outer app.
        for bundle in [next((OUT / "Chromium.app/Contents/Frameworks").glob("Chromium Framework.framework")),
                       OUT / "Chromium.app"]:
            run("codesign", "--force", "--sign", "-", "--preserve-metadata=entitlements", str(bundle))
    print(label, folder, expected, flush=True)
    return expected

def observe(stop, seen, log, label):
    # Verify the GPU subprocess actually mapped the libraries in the test app.
    last_progress = time.monotonic()
    offset = 0
    sampled = False
    while not stop.wait(1):
        if log.exists():
            with log.open("rb") as stream:
                stream.seek(offset)
                recent = stream.read()
                offset = stream.tell()
            if re.search(rb"(?m)^\[\d+/\d+\]", recent):
                last_progress = time.monotonic()
                sampled = False

        procs = subprocess.run(["ps", "-axo", "pid=,command="], text=True, capture_output=True)
        app_procs = [s for s in procs.stdout.splitlines() if str(OUT / "Chromium.app") in s]
        if app_procs and not sampled and time.monotonic() - last_progress > 65:
            sampled = True
            # Capture stacks while the hang is live, before Telemetry restarts Chrome.
            for line in app_procs:
                if "--type=" in line and not any(t in line for t in ["--type=gpu-process", "--type=renderer"]):
                    continue
                pid = line.split(None, 1)[0]
                sample = REPORT / f"{label}-{pid}-{int(time.time())}.sample.txt"
                subprocess.Popen(["sample", pid, "1", "10", "-file", str(sample)],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for line in app_procs:
            if str(OUT / "Chromium.app") not in line or "--type=gpu-process" not in line:
                continue
            pid = line.split(None, 1)[0]
            if pid in seen:
                continue
            files = subprocess.run(["lsof", "-p", pid, "-Fn"], text=True, capture_output=True)
            names = [s[1:] for s in files.stdout.splitlines() if s.startswith("n") and
                     str(OUT / "Chromium.app") in s and s.endswith(("/libEGL.dylib", "/libGLESv2.dylib"))]
            if any(s.endswith("/libGLESv2.dylib") for s in names):
                seen[pid] = names

def shard(label):
    hashes = install(label)
    log = REPORT / (label + ".log")
    arm_dir = REPORT / label
    arm_dir.mkdir()
    result = arm_dir / "output.json"
    env = os.environ | {"GTEST_SHARD_INDEX": "0", "GTEST_TOTAL_SHARDS": "20", "PYTHONUNBUFFERED": "1"}
    cmd = [sys.executable, "../../testing/scripts/run_gpu_integration_test_as_googletest.py",
           "../../content/test/gpu/run_gpu_integration_test.py", "--chromium-output-directory=./.",
           "--isolated-script-test-output=" + str(result),
           "--isolated-script-test-perf-output=" + str(REPORT / (label + "-perf.json")),
           "webgl2_conformance", "--show-stdout", "--browser=release", "--passthrough", "-v", "--stable-jobs",
           "--extra-browser-args=" + FLAGS + (" --use-dynamic-angle" if label != "stock" else ""), "--enforce-browser-version", "--enable-metal-debug-layers",
           "--webgl-conformance-version=2.0.1",
           "--read-abbreviated-json-results-from=../../content/test/data/gpu/webgl2_conformance_mac_runtimes.json",
           "--jobs=2"]
    seen = {}
    stop = threading.Event()
    thread = threading.Thread(target=observe, args=(stop, seen, log, label), daemon=True)
    thread.start()
    print(label, cmd, flush=True)
    try:
        with log.open("w") as f:
            with subprocess.Popen(cmd, cwd=OUT, stdout=f, stderr=subprocess.STDOUT,
                                  env=env, start_new_session=True) as proc:
                try:
                    proc.wait(timeout=1800)
                except subprocess.TimeoutExpired:
                    print(f"{label} exceeded the shard time budget", flush=True)
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
    finally:
        stop.set()
        thread.join(6)
    lines = log.read_text(errors="replace")
    tests = dict(re.findall(r"^\[\d+/\d+\] (\S+) (passed|failed|skipped)", lines, re.M))
    digest = hashlib.sha256("\n".join(sorted(tests)).encode()).hexdigest()
    summary = {"revision": CHROMIUM, "libs": hashes, "mapped": seen, "case_count": len(tests),
               "case_set_matches_CQ": digest == SHARD_DIGEST, "target": tests.get(TARGET),
               "returncode": proc.returncode, "outcomes": tests}
    (REPORT / (label + "-summary.json")).write_text(json.dumps(summary, indent=2))
    print(label, {k:v for k,v in summary.items() if k not in ("mapped", "outcomes")}, "GPU PIDs", list(seen), flush=True)
    if not tests or proc.returncode:
        print(lines[-5500:], flush=True)
    return bool((label == "stock" or seen) and digest == SHARD_DIGEST and tests.get(TARGET) == "passed" and not proc.returncode)

if __name__ == "__main__":
    inventory = sys.argv[1:] == ["--inventory"]
    prepare(inventory)
    if inventory:
        names = subprocess.check_output([
            sys.executable, "../../content/test/gpu/run_gpu_integration_test.py", "webgl2_conformance",
            "--list-only", "--browser=release", "--passthrough", "--enable-metal-debug-layers", "--stable-jobs",
            "--total-shards=20", "--shard-index=0", "--webgl-conformance-version=2.0.1",
            "--read-abbreviated-json-results-from=../../content/test/data/gpu/webgl2_conformance_mac_runtimes.json",
            "--jobs=2"], cwd=OUT, text=True).splitlines()
        digest = hashlib.sha256("\n".join(sorted(names)).encode()).hexdigest()
        print(f"Discovered {len(names)} names, SHA256 {digest}")
        assert digest == SHARD_DIGEST and len(names) == 144 and TARGET in names
        sys.exit(0)
    outcomes = [shard(label) for label in sys.argv[1:]]
    sys.exit(0 if outcomes and all(outcomes) else 1)
