"""Build and run the PS6 regressions against the native Metal backend."""
from pathlib import Path
import os
import re
import sys
import shutil
import subprocess
import urllib.request
import zipfile
from fetch import PS6

os.chdir("angle")
def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

# Only source modules and the GN build generator. Xcode and ninja are preinstalled.
modules = [
    "build", "buildtools", "testing", "tools/clang", "third_party/abseil-cpp",
    "third_party/astc-encoder/src", "third_party/catapult", "third_party/googletest/src",
    "third_party/jsoncpp", "third_party/libpng/src", "third_party/rapidjson/src",
    "third_party/re2/src", "third_party/spirv-headers/src", "third_party/spirv-tools/src",
    "third_party/zlib"
]
run("git", "submodule", "update", "--init", "--depth=1", "--jobs=4", "--", *modules)
dest = "third_party/jsoncpp/source"
run("git", "init", "-q", dest)
run("git", "-C", dest, "fetch", "--depth=1",
    "https://chromium.googlesource.com/external/github.com/open-source-parsers/jsoncpp",
    "42e892d96e47b1f6e29844cc705e148ec4856448")
run("git", "-C", dest, "checkout", "-q", "FETCH_HEAD")
gn_rev = "0035961837fbcfe875d855744b3eda4fd2eefb43"
url = "https://chrome-infra-packages.appspot.com/dl/gn/gn/mac-amd64/+/git_revision:" + gn_rev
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
                         ("llvm-strip", "strip"), ("llvm-install-name-tool", "install_name_tool")]:
    target = subprocess.check_output(["xcrun", "--find", xcode_name], text=True).strip()
    (bin_dir / name).symlink_to(target)

out = Path("out/focused")
out.mkdir(parents=True, exist_ok=True)

args = """
is_debug=false
symbol_level=0
is_component_build=false
clang_use_chrome_plugins=false
use_system_xcode=true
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
# Build the original test implementations in a smaller executable.
Path("src/tests/angle_end2end_tests.gni").write_text("""
angle_end2end_tests_sources = [
  "test_utils/ANGLETest.cpp",
  "egl_tests/EGLContextCompatibilityTest.cpp",
  "test_utils/system_info_util.cpp",
  "gl_tests/DrawBaseVertexBaseInstanceTest.cpp",
]
angle_end2end_tests_mac_sources = []
angle_end2end_tests_ios_sources = []
angle_end2end_tests_win_sources = []
""")
run(str(gn), "gen", str(out), "--root-target=//src/tests:angle_end2end_tests")
run("ninja", "-C", str(out), "-j4", "angle_end2end_tests")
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
tests("ES2", "DrawBaseVertexClientArraysTest", 5)
tests("ES3", "DrawBaseVertexClientArraysTestES3", 1)
