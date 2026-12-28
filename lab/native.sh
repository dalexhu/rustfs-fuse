#!/usr/bin/env bash
# Run outside containers on an ephemeral GitHub-hosted x64 runner.
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(uname -sm)" = "Linux x86_64" || { echo "BLOCKED: Linux x86_64 required"; exit 1; }
test "${RUNNER_ENVIRONMENT:-}" = github-hosted && test "${RUNNER_ARCH:-}" = X64 || {
  echo "BLOCKED: unverified host"; exit 1;
}
test ! -e /.dockerenv
test -z "${DOCKER_HOST:-}"
test "$(docker context inspect --format '{{.Endpoints.docker.Host}}')" = unix:///var/run/docker.sock
test "$(docker info --format '{{.Architecture}}')" = x86_64
test "$(docker info --format '{{.KernelVersion}}')" = "$(uname -r)"
test -c /dev/fuse
command -v fusermount3
uname -smr
lscpu | grep -E '^(Architecture|Model name|Hypervisor vendor|Virtualization type):'
echo "runner=$RUNNER_ENVIRONMENT arch=$RUNNER_ARCH vm=$(systemd-detect-virt || true)"
docker info --format 'daemon={{.Architecture}} kernel={{.KernelVersion}}'
image=$(sed -n 's/^image=//p' lab/s3.sh)
docker pull "$image"
docker image inspect "$image" --format '{{.Architecture}} {{.Id}}'
test "$(docker image inspect "$image" --format '{{.Architecture}}')" = amd64
docker manifest inspect "$image" | jq -er '.manifests[] | select(.platform.architecture=="amd64") | .digest'

if [[ ${1:-} == --host-only ]]; then exit 0; fi
tag=${1:-v0.2.0-alpha.1}
sha=${2:-5ba84ba868f425be229eef573f8341048e3e5c41}
[[ $tag =~ ^v[0-9.]+-alpha\.[0-9]+$ && $sha =~ ^[a-f0-9]{40}$ ]]
test "$(git rev-parse "refs/tags/$tag^{commit}")" = "$sha"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
for v in "$tag" v0.1.0; do
  gh release download "$v" -R dalexhu/rustfs-fuse -D "$tmp/$v"
  (cd "$tmp/$v" && sha256sum -c SHA256SUMS)
done
archive="$tmp/$tag/rustfs-fuse-$tag-linux-x86_64.tar.gz"
if [[ $tag == v0.2.0-alpha.1 ]]; then
  echo "755fbe1d3a20b6d642b8e5cf430746cdfd8f21b16973ff51e62bba3dfab7b666  $archive" | sha256sum -c -
fi
mkdir "$tmp/source"
git archive "$sha" | tar -x -C "$tmp/source"
cd "$tmp/source"
# Only the ephemeral FUSE worker needs mount permission on Ubuntu.
sed -i '/worker=$(docker run -d --platform linux\/amd64 --device/s/--cap-add SYS_ADMIN/--cap-add SYS_ADMIN --security-opt apparmor=unconfined/' lab/s3.sh
bash lab/s3.sh candidate "$tmp/$tag" "$sha" "$tmp/v0.1.0" | tee "$tmp/results"
test "$(grep -c '^PASS ' "$tmp/results")" -ge 15
tar -xzf "$archive" -C "$tmp"
bin="$tmp/rustfs-fuse-$tag-linux-x86_64/rustfs-fuse"
readelf -h "$bin" | grep 'Machine:.*X86-64'
mkdir -m700 "$tmp/stage"
printf 'local draft\n' > "$tmp/stage/2.data"
digest=$(sha256sum "$tmp/stage/2.data" | cut -d' ' -f1)
echo '{"version":1,"endpoint":"http://127.0.0.1:9000/","bucket":"offline-test","key":"draft.txt","base":null,"base_size":0,"source":null,"phase":"sending","sha256":"'$digest'","confirmed":null,"errno":null}' > "$tmp/stage/2.json"
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$tmp:/test" debian:13 \
  "/test/$(basename "$(dirname "$bin")")/rustfs-fuse" recover --staging-dir /test/stage --export-dir /test/out |
  jq -e --arg sha "$digest" '.target=="offline" and .export_sha256==$sha'
cmp "$tmp/stage/2.data" "$tmp/out/2.data"
echo "PASS offline recovery"
