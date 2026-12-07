"""Build and run the PS6 regressions against the native Metal backend."""
from pathlib import Path
import os
import json
import platform
import re
import sys
import shlex
import shutil
import subprocess
import urllib.request
import zipfile

os.chdir("angle")
def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

browser_pair = "--browser-pair" in sys.argv
requested_base = os.environ.get("ANGLE_BASE", "")
if requested_base and not re.fullmatch(r"[a-f0-9]{40}", requested_base):
    raise ValueError("ANGLE_BASE must be a full upstream commit ID")
if browser_pair or requested_base:
    base = requested_base or "551e4a3c4a31ae6dadde5334efaf4fe4df27f2bf"
    ps6 = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    full_patch = subprocess.check_output(["git", "diff", "--binary", "HEAD^", "HEAD"])
    renderer_patch = subprocess.check_output(["git", "diff", "--binary", "HEAD^", "HEAD", "--", "src/libANGLE"])
    run("git", "fetch", "--quiet", "--depth=1", "https://chromium.googlesource.com/angle/angle", base)
    run("git", "checkout", "--quiet", "--detach", base)
    run("git", "apply", "--check", "-", input=full_patch)
    print(f"ANGLE baseline {base}, complete PS6 {ps6} applies cleanly", flush=True)
    if not browser_pair:
        run("git", "apply", "-", input=full_patch)

# Only source modules and the GN build generator. Xcode and ninja are preinstalled.
modules = [
    "build", "buildtools", "testing", "tools/clang", "third_party/abseil-cpp",
    "third_party/astc-encoder/src", "third_party/catapult", "third_party/googletest/src",
    "third_party/jsoncpp", "third_party/libpng/src", "third_party/rapidjson/src",
    "third_party/re2/src", "third_party/spirv-headers/src", "third_party/spirv-tools/src",
    "third_party/zlib"
]
if subprocess.check_output(["git", "ls-tree", "HEAD", "third_party/zstd/src"]):
    modules.append("third_party/zstd/src")
run("git", "submodule", "update", "--init", "--depth=1", "--jobs=4", "--", *modules)
dest = "third_party/jsoncpp/source"
run("git", "init", "-q", dest)
run("git", "-C", dest, "fetch", "--depth=1",
    "https://chromium.googlesource.com/external/github.com/open-source-parsers/jsoncpp",
    "42e892d96e47b1f6e29844cc705e148ec4856448")
run("git", "-C", dest, "checkout", "-q", "FETCH_HEAD")
gn_rev = re.search(r"'package': 'gn/gn/mac-[^']+',\s*'version': 'git_revision:([a-f0-9]{40})'",
                   Path("DEPS").read_text()).group(1)
arch = {"x86_64": "amd64", "arm64": "arm64"}[platform.machine()]
url = f"https://chrome-infra-packages.appspot.com/dl/gn/gn/mac-{arch}/+/git_revision:{gn_rev}"
archive, _ = urllib.request.urlretrieve(url)
gn = Path("buildtools/mac/gn").absolute()
gn.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(archive) as z:
    gn.write_bytes(z.read("gn"))
gn.chmod(0o755)
python = Path("third_party/cpython3/host/bin/python3")
python.parent.mkdir(parents=True, exist_ok=True)
python.symlink_to(sys.executable)
# These are the standalone public checkout options consumed by testing/test.gni
# and angle.gni. This focused checkout does not include OpenCL or Dawn.
Path("build/config/gclient_args.gni").write_text("""
generate_location_tags = false
checkout_angle_cl_deps = false
checkout_angle_dawn_deps = false
checkout_angle_internal = false
checkout_angle_mesa = false
checkout_angle_partition_alloc = false
checkout_angle_restricted_traces = false
checkout_extra_traces = false
""")
# Chromium normally provides llvm-prefixed tools; use the runner's Xcode tools.
bin_dir = Path("out/ci-tools/bin").absolute()
bin_dir.mkdir(parents=True, exist_ok=True)
for name, xcode_name in [("clang", "clang"), ("clang++", "clang++"),
                         ("llvm-ar", "ar"), ("llvm-otool", "otool"), ("llvm-nm", "nm"),
                         ("llvm-strip", "strip"), ("llvm-install-name-tool", "install_name_tool")]:
    target = subprocess.check_output(["xcrun", "--find", xcode_name], text=True).strip()
    tool = bin_dir / name
    if name in {"clang", "clang++"}:
        # Chromium passes -no-canonical-prefixes. Invoking clang via a symlink
        # would then hide Xcode's builtin C headers (including stdarg.h).
        tool.write_text("#!/bin/sh\nexec " + shlex.quote(target) + ' "$@"\n')
        tool.chmod(0o755)
    else:
        tool.symlink_to(target)

# The pinned Chromium configuration names the compiler-rt directory by its own
# Clang milestone. Use the resource directory reported by the compiler we run.
resource = Path(subprocess.check_output(["xcrun", "clang", "-print-resource-dir"],
                                        text=True).strip())
assert (resource / "lib/darwin/libclang_rt.osx.a").is_file(), resource
runtime = bin_dir.parent / "lib/clang/24"
runtime.parent.mkdir(parents=True, exist_ok=True)
runtime.symlink_to(resource, target_is_directory=True)

# Probe optional compiler tuning switches from Chromium against Xcode. Change
# only switches it rejects, in the disposable checkout's build configuration.
compiler_config = Path("build/config/compiler/BUILD.gn")
config = compiler_config.read_text()
for flags in [
    ["-fno-module-local-hints"], ["-fno-lifetime-dse"], ["-gsimple-template-names"], ["-fdiagnostics-show-inlining-chain"],
    ["-mllvm", "-instcombine-lower-dbg-declare=0"],
    ["-mllvm", "-split-threshold-for-reg-with-hint=0"],
]:
    probe = subprocess.run(["xcrun", "clang++", "-Werror", *flags, "-x", "c++",
                            "-c", "/dev/null", "-o", os.devnull], capture_output=True)
    if probe.returncode:
        needle = r",\s*".join(re.escape('"' + f + '"') for f in flags)
        config = re.sub(needle + r",?", "", config)
        print("Xcode does not support", flags, flush=True)
compiler_config.write_text(config)

# Older Apple Clang supports return-value trapping but cannot hide the
# associated __has_feature flag. Keep -fsanitize and -fsanitize-trap enabled.
probe = subprocess.run(["xcrun", "clang++", "-fsanitize-ignore-for-ubsan-feature=return",
                        "-x", "c++", "-c", "/dev/null", "-o", os.devnull], capture_output=True)
if probe.returncode:
    sanitizer = Path("build/config/sanitizers/sanitizers.gni")
    flag = '"-fsanitize-ignore-for-ubsan-feature=${invoker.sanitizer}",'
    assert flag in sanitizer.read_text()
    sanitizer.write_text(sanitizer.read_text().replace(flag, ""))


# ANGLE ships embedded shader source for systems without an offline Metal
# compiler. Select that upstream path if the runner lacks the optional component.
if subprocess.run(["xcrun", "metal", "--version"], capture_output=True).returncode:
    shader_config = Path("src/libANGLE/renderer/metal/metal_backend.gni")
    setting = "metal_internal_shader_compilation_supported =\n    angle_has_build &&"
    content = shader_config.read_text()
    assert setting in content
    shader_config.write_text(content.replace(setting, setting.replace("angle_has_build", "false")))
    print("Using ANGLE's runtime-compiled internal Metal shaders", flush=True)

out = Path("out/focused")
out.mkdir(parents=True, exist_ok=True)

args = """
is_debug=false
symbol_level=1
is_component_build=false
clang_use_chrome_plugins=false
use_system_xcode=true
mac_deployment_target="15.0"
use_custom_libcxx=false
use_siso=false
use_remoteexec=false
use_lld=false
treat_warnings_as_errors=false
enable_rust=false
enable_rust_cxx=false
angle_build_tests=true
build_angle_perftests=false
enable_dsyms=false
use_thin_lto=false
build_angle_deqp_tests=false
angle_enable_metal=true
angle_enable_gl=false
angle_enable_vulkan=false
angle_build_vulkan_system_info=false
angle_enable_wgpu=false
angle_enable_swiftshader=false
angle_enable_perfetto=false
angle_has_histograms=false
angle_assert_always_on=true
"""
(out / "args.gn").write_text(args + f'clang_base_path="{bin_dir.parent}"\n')
if browser_pair:
    # Release Chromium disables ANGLE assertions. Both builds use the same tools and flags.
    argfile = out / "args.gn"
    argfile.write_text(argfile.read_text().replace("angle_assert_always_on=true", "angle_assert_always_on=false"))
    run(str(gn), "gen", str(out), "--root-target=//:angle")
    for label in ["control", "ps6"]:
        if label == "ps6":
            run("git", "apply", "-", input=full_patch)
        run("ninja", "-C", str(out), "-j4", "libEGL.dylib", "libGLESv2.dylib")
        destination = Path("../browser-libs") / label
        destination.mkdir(parents=True, exist_ok=True)
        for lib in ["libEGL.dylib", "libGLESv2.dylib"]:
            shutil.copy2(out / lib, destination / lib)
            run("otool", "-L", str(destination / lib))
    (Path("../browser-libs") / "revisions.json").write_text(json.dumps({"control": base, "ps6_patch": ps6}))
    sys.exit(0)

# Build the original test implementations in a smaller executable.
Path("src/tests/angle_end2end_tests.gni").write_text("""
angle_end2end_tests_sources = [
  "test_utils/ANGLETest.cpp",
  "egl_tests/EGLContextCompatibilityTest.cpp",
  "test_utils/system_info_util.cpp",
  "gl_tests/DrawBaseVertexBaseInstanceTest.cpp",
  "gl_tests/WebGLCompatibilityTest.cpp",
]
angle_end2end_tests_mac_sources = []
angle_end2end_tests_ios_sources = []
angle_end2end_tests_win_sources = []
""")
# IORegistry on the hosted ARM Mac omits PCI GPU records. The upstream test
# fixture calls GetDualGPUInfo even after a failed lookup. That helper requires
# a nonempty vector. Omit only dual-GPU classification when there are no records.
fixture = Path("src/tests/test_utils/angle_test_instantiate.cpp")
content = fixture.read_text()
guard = "if (IsMac())\n        {\n            GetDualGPUInfo(sSystemInfo);"
assert content.count(guard) == 1
fixture.write_text(content.replace(guard, guard.replace("IsMac()", "IsMac() && !sSystemInfo->gpus.empty()")))
run(str(gn), "gen", str(out), "--root-target=//src/tests:angle_end2end_tests")
run("ninja", "-C", str(out), "-j4", "-k", "12", "angle_end2end_tests")
def tests(version, suite, expected):
    cmd = [str(out / "angle_end2end_tests"),
           "--use-config=" + version + "_Metal_AlwaysEnableEmulatedMultidrawExtensions",
           "--gtest_filter=" + suite + ".*", "--gtest_color=no"]
    result = subprocess.run(cmd, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=180)
    print(result.stdout, flush=True)
    result.check_returncode()
    if len(re.findall(r"^\[       OK \]", result.stdout, re.M)) != expected:
        raise RuntimeError(f"Expected {expected} actual passes for {suite}")
if requested_base:
    evidence = Path("../native-results")
    evidence.mkdir(exist_ok=True)
    results = {}
    for label in ("ps6", "control"):
        if label == "control":
            # Keep the same regression test code; remove only the PS6 renderer changes.
            run("git", "apply", "--reverse", "-", input=renderer_patch)
            run("ninja", "-C", str(out), "-j4", "angle_end2end_tests")
        cases = [
            ("OnlyPrimitiveRestartIndices", "ES3_Metal_AlwaysEnableEmulatedMultidrawExtensions",
             "DrawBaseVertexClientArraysTestES3.OnlyPrimitiveRestartIndices", 1),
            ("PrimitiveRestartAlwaysEnabled", "ES3_Metal",
             "WebGL2CompatibilityTest.PrimitiveRestartAlwaysEnabled", 1),
        ]
        if label == "ps6":
            cases.append(("ES2ClientArrays", "ES2_Metal_AlwaysEnableEmulatedMultidrawExtensions",
                          "DrawBaseVertexClientArraysTest.*", 5))
        results[label] = {}
        for name, config_name, pattern, expected_count in cases:
            cmd = [str(out / "angle_end2end_tests"), "--use-config=" + config_name,
                   "--gtest_filter=" + pattern + "/" + config_name, "--gtest_color=no"]
            try:
                r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, timeout=180)
                code, log = r.returncode, r.stdout
            except subprocess.TimeoutExpired as error:
                code, log = 124, (error.stdout or b"").decode(errors="replace")
            (evidence / f"{label}-{name}.log").write_text(log)
            ok = re.findall(r"^\[       OK \] (\S+)", log, re.M)
            passed = code == 0 and len(ok) == expected_count
            results[label][name] = {"exit": code, "passed": passed, "cases": ok}
            print(label, name, log, flush=True)
        (evidence / "results.json").write_text(json.dumps(
            {"angle": base, "patch": ps6, "results": results}, indent=2))
    # A failing control for the newly added PS6 regression is diagnostic. The
    # existing upstream regression must pass on both arms.
    sys.exit(0 if all(v["passed"] for v in results["ps6"].values()) and
             results["control"]["PrimitiveRestartAlwaysEnabled"]["passed"] else 1)

errors = []
for case in [("ES2", "DrawBaseVertexClientArraysTest", 5),
             ("ES3", "DrawBaseVertexClientArraysTestES3", 1)]:
    try:
        tests(*case)
    except (RuntimeError, subprocess.SubprocessError) as error:
        errors.append(f"{case[1]}: {error}")
if errors:
    # Compare identical test code and configuration. Only renderer sources are
    # switched to their public parent revision in the disposable runner.
    def diagnose(label):
        print(f"=== {label}: EGL display and failing test stack ===", flush=True)
        subprocess.run([sys.executable, "../probe-platform.py", str(out / "libEGL.dylib")],
                       timeout=60)
        subprocess.run(["xcrun", "lldb", "--batch", "-o", "run", "-k", "bt",
                        "--", str(out / "angle_end2end_tests"), "--disable-crash-handler",
                        "--use-config=ES2_Metal_AlwaysEnableEmulatedMultidrawExtensions",
                        "--gtest_filter=DrawBaseVertexClientArraysTest.SignedBaseVertex/*"],
                       timeout=150)

    diagnose("PS6")
    run("git", "restore", "--source=HEAD^", "--", "src/libANGLE")
    run("ninja", "-C", str(out), "-j4", "angle_end2end_tests")
    diagnose("parent renderer, PS6 test source")
    raise SystemExit("\n".join(errors))
