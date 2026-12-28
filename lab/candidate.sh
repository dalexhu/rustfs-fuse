#!/bin/sh
# Run inside a fresh Debian amd64 container as the mount owner.
set -eu
test "$(id -u)" != 0
export AWS_ACCESS_KEY_ID=$READER AWS_SECRET_ACCESS_KEY=$READER_SECRET AWS_EC2_METADATA_DISABLED=true
version=${2:?expected version}
bin=/tmp/rustfs-fuse-v$version-linux-x86_64/rustfs-fuse
test "$("$bin" --version)" = "rustfs-fuse $version"
root=$(mktemp -d)
download=$(mktemp)
case ${RFF_LAYOUT-single}:${RFF_MOUNT-} in
  single:) port=9000 ;;
  D1:A) port=9101 ;;
  D1:B) port=9102 ;;
  D1:C) port=9103 ;;
  D1:D) port=9104 ;;
  D1:proxy|D1:) port=9105 ;;
  *) exit 2 ;;
esac
"$bin" mount "$BUCKET" "$root" --endpoint "http://127.0.0.1:$port" --allow-http --read-only &
pid=$!
trap 'if mountpoint -q "$root"; then fusermount3 -u "$root"; fi; rm -f "$download"' EXIT
for i in $(seq 1 150); do
  if mountpoint -q "$root"; then break; fi
  kill -0 "$pid"
  sleep 0.1
done
mountpoint -q "$root"
if [ "$1" = empty ]; then
  entries=$(ls -A "$root")
  test -z "$entries"
else
  cp "$root/$3" "$download"
  echo "$1  $download" | sha256sum -c -
fi
if touch "$root/write" 2>/dev/null; then exit 1; fi
fusermount3 -u "$root"
wait "$pid"
if mountpoint -q "$root"; then exit 1; fi
rmdir "$root"
echo "PASS $version mount $1, reject writes, unmount"
