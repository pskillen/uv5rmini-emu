#!/bin/bash
# Run at the root of a clean Mini checkout, with the exact generic archive.
set -euo pipefail
core=$(realpath "$1")
output=$(realpath -m "$2")
test ! -e "$output"
commit=$(git rev-parse HEAD)
epoch=$(git show -s --format=%ct HEAD)
python3 -I -B preview.py
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/source" "$work/results" "$work/empty"
tar xzf dist/uv5rmini-emu.tar.gz -C "$work/source"
builder=$(docker build -q --target builder -f packaging/Dockerfile "$work/empty")
runtime=$(docker build -q --target runtime -f packaging/Dockerfile "$work/empty")
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -v "$work/source:/src:ro" -v "$core:/core.tar.gz:ro" -v "$work/results:/output" \
  "$builder" sh -ec '
    for name in candidate repeat; do
        python3 -I -B /src/packaging/build.py "/output/$name" /core.tar.gz "$1" "$2"
    done
    python3 -I -B /src/packaging/build.py /output/previous /core.tar.gz "$1" "$2" --revision 0
  ' sh "$commit" "$epoch"
cd "$work/results"
diff -r candidate repeat
(cd candidate && sha256sum -c SHA256SUMS)
candidate=(candidate/*.deb)
previous=(previous/*.deb)
docker run --rm --network none -v "$PWD/$candidate:/candidate.deb:ro" -v "$PWD/$previous:/previous.deb:ro" \
  -v "$work/source/packaging/smoke.sh:/smoke.sh:ro" "$runtime" sh /smoke.sh disposable-install
mkdir -p "$output"
cp candidate/* "$output/"
