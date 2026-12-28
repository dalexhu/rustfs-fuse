#!/bin/sh
# Run inside a fresh Debian amd64 container as the mount owner.
set -eu
test "$(id -u)" != 0
export AWS_ACCESS_KEY_ID=$READER AWS_SECRET_ACCESS_KEY=$READER_SECRET AWS_EC2_METADATA_DISABLED=true
bin=/tmp/rustfs-fuse-v0.1.0-linux-x86_64/rustfs-fuse
test "$("$bin" --version)" = 'rustfs-fuse 0.1.0'
root=$(mktemp -d)
"$bin" mount "$BUCKET" "$root" --endpoint http://127.0.0.1:9000 --allow-http --read-only &
pid=$!
trap 'if mountpoint -q "$root"; then fusermount3 -u "$root"; fi' EXIT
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
  cp "$root/nested/test file" /tmp/download
  echo "$1  /tmp/download" | sha256sum -c -
fi
if touch "$root/write" 2>/dev/null; then exit 1; fi
fusermount3 -u "$root"
wait "$pid"
if mountpoint -q "$root"; then exit 1; fi
rmdir "$root"
echo "PASS mount $1, reject writes, unmount"
