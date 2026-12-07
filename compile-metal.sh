set -eu
cd angle
patch=$(git rev-parse HEAD)
for rev in "$patch^" "$patch"; do
    git checkout -q --detach "$rev"
    echo "Compiling $(git rev-parse HEAD)"
    for unit in ContextMtl VertexArrayMtl; do
        xcrun clang++ -std=c++20 -O1 -fno-objc-arc -Wno-nullability-completeness \
          -Wno-unguarded-availability -DANGLE_ENABLE_METAL -DANGLE_CAPTURE_ENABLED=0 \
          -Isrc/common/third_party/xxhash -Iinclude -Isrc -I. -Isrc/common/base -Isrc/libANGLE -c \
          "src/libANGLE/renderer/metal/$unit.mm" -o "$RUNNER_TEMP/$unit.o"
    done
done
