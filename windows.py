"""Build the upstream Windows unit test in isolation with the runner's compiler."""
from pathlib import Path
import os
import subprocess

os.chdir("angle")
subprocess.run(["git", "submodule", "update", "--init", "--depth=1", "--",
                "third_party/googletest/src"], check=True)
gtest = Path("third_party/googletest/src/googletest")
source = Path("src/common/system_utils_unittest.cpp").read_text(encoding="utf-8")
begin = source.index("TEST(SystemUtils, MAYBE_PageFaultHandlerProtect)")
end = source.index("\n}", begin) + 2
test = source[begin:end].replace("MAYBE_PageFaultHandlerProtect", "PageFaultHandlerProtect")
Path("focused_test.cpp").write_text(
    '#include "gtest/gtest.h"\n#include "common/mathutil.h"\n'
    '#include "common/system_utils.h"\n#include <mutex>\n#include <vector>\n'
    'using namespace angle;\n' + test + '\n', encoding="utf-8")
subprocess.run([
    "clang-cl", "/nologo", "/EHsc", "/std:c++20", "/O2", "/Gy", "/Gw",
    "/DNDEBUG", "/DNOMINMAX", "/D_CRT_SECURE_NO_WARNINGS", "/DANGLE_CAPTURE_ENABLED=0",
    "/Iinclude", "/Isrc", "/I.", "/Isrc/common/base", "/Isrc/common/third_party/xxhash",
    "/I" + str(gtest), "/I" + str(gtest / "include"),
    str(gtest / "src/gtest-all.cc"), str(gtest / "src/gtest_main.cc"),
    "src/common/system_utils.cpp", "src/common/system_utils_win.cpp", "src/common/system_utils_win32.cpp", "focused_test.cpp",
    "/Fefocused.exe", "/link", "/OPT:REF", "/INCREMENTAL:NO"], check=True)
for run in range(10):
    print(f"Independent process {run + 1}/10", flush=True)
    result = subprocess.run([str(Path("focused.exe").resolve()),
                             "--gtest_filter=SystemUtils.PageFaultHandlerProtect"],
                            capture_output=True, text=True, timeout=60)
    print(result.stdout, result.stderr, flush=True)
    result.check_returncode()
    if "[  PASSED  ] 1 test" not in result.stdout:
        raise RuntimeError("The selected test did not pass")
