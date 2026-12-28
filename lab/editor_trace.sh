#!/usr/bin/env bash
# Inspect local Linux saves only. Never run in a user document directory.
set -euo pipefail
test "$(id -u)" != 0
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
vim --version | head -1 || true
sed --version | head -1
for mode in yes no sed; do
  printf 'old\n' > doc
  if [[ $mode == sed ]]; then
    command_line=(sed -i s/old/new/ doc)
  else
    command_line=(vim -Nu NONE -i NONE -n -es -c "set backupdir=. backupskip= writebackup nobackup backupcopy=$mode fsync" -c '%s/old/new/' -c wq doc)
  fi
  echo "--- $mode"
  strace -o trace -yy -e trace=openat,write,fsync,fdatasync,rename,renameat,renameat2,unlink,unlinkat,ftruncate,fchmod,fchown,chmod,close "${command_line[@]}"
  printf 'new\n' | cmp - doc
  grep -E '("(.{0,2}/)?doc|\./sed|/doc|/sed[A-Za-z0-9]{6}>|^rename|^unlink|^fsync)' trace | sed -E "s|$work|STAGE|g;s/sed[A-Za-z0-9]{6}/sedXXXXXX/g"
done
