#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
run=rff-$(openssl rand -hex 6)
export RUSTFS_ACCESS_KEY=admin$(openssl rand -hex 6) RUSTFS_SECRET_KEY=$(openssl rand -hex 24)
export READER=read$(openssl rand -hex 6) READER_SECRET=$(openssl rand -hex 24) BUCKET=$run
MC_CONFIG_DIR=$(mktemp -d)
export MC_CONFIG_DIR
image=rustfs/rustfs@sha256:2b7ab5b97481d4670de29826b09999ec809ad94e1825cec39642023477742620
server=
proxy=
worker=
volume=
cleanup() {
  if [[ -n "$worker" ]]; then docker rm -f "$worker" >/dev/null; fi
  if [[ -n "$proxy" ]]; then docker rm -f "$proxy" >/dev/null; fi
  if [[ -n "$volume" ]]; then docker volume rm "$volume" >/dev/null; fi
  if [[ -n "$server" ]]; then docker rm -fv "$server" >/dev/null; fi
  rm -rf -- "$MC_CONFIG_DIR"
}
trap cleanup EXIT
server=$(docker run -d --name "$run" -p 127.0.0.1::9000 -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY "$image")
endpoint=http://$(docker port "$server" 9000/tcp)
for i in {1..60}; do
  if curl -fs "$endpoint/health/ready" >/dev/null; then break; fi
  sleep 1
done
curl -fsS "$endpoint/health/ready" >/dev/null
export MC_HOST_lab="http://$RUSTFS_ACCESS_KEY:$RUSTFS_SECRET_KEY@${endpoint#http://}"
mc mb "lab/$run" >/dev/null
mc admin user add lab "$READER" "$READER_SECRET" >/dev/null
bucket_actions='"s3:ListBucket","s3:GetBucketLocation"'
if [[ ${1:-} == candidate ]]; then bucket_actions='"s3:ListBucket","s3:GetBucketVersioning"'; fi
if [[ ${1:-} == rust-editor || ${1:-} == recovery || ${1:-} == w05 ]]; then
  bucket_actions+=',"s3:GetBucketVersioning"'
fi
cat > "$MC_CONFIG_DIR/read.json" <<POLICY
{"Version":"2012-10-17","Statement":[
  {"Effect":"Allow","Action":[$bucket_actions],"Resource":["arn:aws:s3:::$run"]},
  {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::$run/*"]}
]}
POLICY
mc admin policy create lab "$run" "$MC_CONFIG_DIR/read.json" >/dev/null
mc admin policy attach lab "$run" --user "$READER" >/dev/null
echo "run=$run"
if [[ ${1:-} == write-contract || ${1:-} == editor-mount || ${1:-} == rust-editor || ${1:-} == recovery || ${1:-} == w05 ]]; then
  extra=''
  if [[ $1 == rust-editor || $1 == recovery ]]; then extra=',"s3:GetObjectTagging"'; fi
  if [[ $1 == w05 ]]; then extra=',"s3:GetObjectTagging","s3:PutObjectTagging"'; fi
  cat > "$MC_CONFIG_DIR/write.json" <<POLICY
{"Version":"2012-10-17","Statement":[
  {"Effect":"Allow","Action":["s3:PutObject","s3:DeleteObject","s3:AbortMultipartUpload"$extra],"Resource":["arn:aws:s3:::$run/*"]}
]}
POLICY
  mc admin policy create lab "$run-write" "$MC_CONFIG_DIR/write.json" >/dev/null
  mc admin policy attach lab "$run-write" --user "$READER" >/dev/null
  if [[ $1 == w05 ]]; then
    test -x "${RFF_BIN_DIR:?absolute Linux binary directory}/rustfs-fuse"
    volume=$(docker volume create)
    proxy=$(docker run -d --network "container:$server" -v "$volume:/counts" -v "$PWD/w05.conf:/etc/nginx/nginx.conf:ro" nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce nginx -g 'daemon off;')
    run_editor_lab() {
      docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" \
        -v "$volume:/counts:ro" -v "$PWD:/lab:ro" -v "$RFF_BIN_DIR/rustfs-fuse:/client:ro" \
        -e BUCKET -e READER -e READER_SECRET local/rff-editor:dev timeout 600 python3 -u /lab/w05.py "$1"
    }
    run_editor_lab "${2:-matrix}"
    if [[ ${2:-matrix} == matrix ]]; then
      mc version enable "lab/$run" >/dev/null
      run_editor_lab versioned
    fi
    exit 0
  fi
  if [[ $1 == recovery ]]; then
    test -x "${RFF_BIN_DIR:?absolute Linux binary directory}/rustfs-fuse"
    worker=$(docker run -d --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" \
      --tmpfs /scratch:size=2m,mode=1777 -v "$PWD:/lab:ro" -v "$RFF_BIN_DIR/rustfs-fuse:/client:ro" \
      -e BUCKET -e READER -e READER_SECRET local/rff-editor:dev timeout 180 python3 -u /lab/recovery.py)
    for step in revoke grant; do
      if ! docker exec "$worker" timeout 40 sh -ec 'until test -f "/tmp/request-$1"; do sleep .1; done' sh "$step"; then
        docker logs "$worker"
        exit 1
      fi
      action=detach
      if [[ $step == grant ]]; then action=attach; fi
      mc admin policy "$action" lab "$run-write" --user "$READER" >/dev/null
      docker exec "$worker" touch "/tmp/done-$step"
    done
    result=$(docker wait "$worker")
    docker logs "$worker"
    test "$result" = 0
    exit 0
  fi
  if [[ $1 == rust-editor ]]; then
    test -x "${RFF_BIN_DIR:?absolute Linux binary directory}/rustfs-fuse"
    docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" \
      -v "$PWD:/lab:ro" -v "$RFF_BIN_DIR/rustfs-fuse:/client:ro" -e BUCKET -e READER -e READER_SECRET \
      local/rff-editor:dev timeout 150 python3 -u /lab/rust_editor.py
    exit 0
  fi
  if [[ $1 == editor-mount ]]; then
    docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" -v "$PWD:/lab:ro" \
      -e BUCKET -e READER -e READER_SECRET local/rff-editor:dev timeout 90 python3 -u /lab/editor_mount.py
    exit 0
  fi
  docker run --rm -u tester --network "container:$server" -v "$PWD:/lab:ro" \
    -e BUCKET -e READER -e READER_SECRET local/rff-m1:dev timeout 90 python3 -u /lab/write_contract.py
  exit 0
fi
if [[ ${1:-} == candidate ]]; then
  dir=${2:?absolute candidate directory required}
  expected=${3:?full source commit or tree:ID required}
  [[ "$expected" =~ ^(tree:)?[a-f0-9]{40}$ ]]
  case $expected in
    tree:*) identity="tree=${expected#tree:}" ;;
    *) identity="commit=$expected" ;;
  esac
  stable=${4:?directory with verified v0.1.0 archive required}
  version=$(python3 -c 'import tomllib;print(tomllib.load(open("../Cargo.toml","rb"))["package"]["version"])')
  [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.]+)?$ ]]
  test -f "$dir/SHA256SUMS"
  test -f "$stable/rustfs-fuse-v0.1.0-linux-x86_64.tar.gz"
  worker=$(docker run -d --platform linux/amd64 --device /dev/fuse --cap-add SYS_ADMIN \
    --network "container:$server" -v "$dir:/package:ro" -v "$stable:/stable:ro" -v "$PWD:/lab:ro" \
    debian:13 sleep infinity)
  docker exec "$worker" sh -ec '
    test "$(uname -m)" = x86_64
    cat /etc/debian_version
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -qq --no-install-recommends fuse3 ca-certificates >/dev/null
    useradd -m tester
    cd /stable
    echo "2a2fb56e89b86492dead3998215004018066c84d12bb48d6666fdd3aa2f4c02c  rustfs-fuse-v0.1.0-linux-x86_64.tar.gz" | sha256sum -c -
    tar -xzf rustfs-fuse-v0.1.0-linux-x86_64.tar.gz -C /tmp
    cd /package
    name=rustfs-fuse-v$2-linux-x86_64
    test "$(cut -c67- SHA256SUMS)" = "$name.tar.gz"
    sha256sum -c SHA256SUMS
    tar -xzf "$name.tar.gz" -C /tmp
    cd "/tmp/$name"
    grep -Fx "$1" BUILDINFO
    grep -Fx "version=$2" BUILDINFO
    grep -Fx "target=x86_64-unknown-linux-gnu" BUILDINFO
    for file in LICENSE THIRD_PARTY.txt docs/w05/README.md docs/w04/README.md; do test -s "$file"; done
    ln -s "$PWD/rustfs-fuse" /client
  ' sh "$identity" "$version"
  smoke_package() {
    docker exec -u tester -e BUCKET -e READER -e READER_SECRET "$worker" timeout 60 sh /lab/candidate.sh "$1" "$2" "${3:-nested/test file}"
  }
  smoke_package empty "$version"
  openssl rand -out "$MC_CONFIG_DIR/blob" 1048601
  mc cp "$MC_CONFIG_DIR/blob" "lab/$run/nested/test file" >/dev/null
  digest=$(openssl dgst -sha256 "$MC_CONFIG_DIR/blob" | awk '{print $NF}')
  smoke_package "$digest" 0.1.0
  smoke_package "$digest" "$version"
  cat > "$MC_CONFIG_DIR/editor.json" <<POLICY
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:PutObject","s3:DeleteObject","s3:GetObjectTagging"],"Resource":["arn:aws:s3:::$run/*"]}]}
POLICY
  mc admin policy create lab "$run-editor" "$MC_CONFIG_DIR/editor.json" >/dev/null
  mc admin policy attach lab "$run-editor" --user "$READER" >/dev/null
  docker exec "$worker" sh -ec 'DEBIAN_FRONTEND=noninteractive apt-get install -qq --no-install-recommends python3-boto3 vim-nox >/dev/null'
  docker exec -u tester -e BUCKET -e READER -e READER_SECRET "$worker" timeout 180 python3 -u /lab/rust_editor.py
  mc admin policy detach lab "$run-editor" --user "$READER" >/dev/null
  smoke_package "$digest" 0.1.0
  smoke_package "$(mc cat "lab/$run/random" | openssl dgst -sha256 | awk '{print $NF}')" 0.1.0 random
  exit 0
fi
if [[ ${1:-} =~ ^(sdk|directory|metadata|coalesce|reuse|read|faults)$ ]]; then
  volume=$(docker volume create)
  if [[ -n ${RFF_BIN_DIR:-} ]]; then
    docker run --rm -v "$RFF_BIN_DIR/rustfs-fuse:/client:ro" -v "$RFF_BIN_DIR/sdk_probe:/probe:ro" \
      -v "$volume:/fixtures" local/rff-m1:dev sh -ec '
        cp /client /fixtures/rustfs-fuse
        cp /probe /fixtures/sdk_probe
      '
  else
    docker run --rm -v "$PWD/..:/source:ro" -v "$volume:/fixtures" local/rff-m1:dev sh -ec '
      mkdir /tmp/sdk && cd /tmp/sdk
      cp -r /source/Cargo.* /source/rust-toolchain.toml /source/src /source/examples .
      cargo build --locked --bin rustfs-fuse --example sdk_probe
      cp target/debug/rustfs-fuse target/debug/examples/sdk_probe /fixtures/
    '
  fi
  if [[ $1 == directory || $1 == metadata || $1 == coalesce || $1 == reuse ]]; then
    docker run --rm --network "container:$server" -v "$PWD:/lab:ro" \
      -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev \
      python3 /lab/seed.py directory >/dev/null
    if [[ $1 == metadata || $1 == coalesce || $1 == reuse ]]; then
      cat > "$MC_CONFIG_DIR/list.json" <<POLICY
{"Version":"2012-10-17","Statement":[
  {"Effect":"Allow","Action":[$bucket_actions],"Resource":["arn:aws:s3:::$run"]}
]}
POLICY
      mc admin policy create lab "$run-list" "$MC_CONFIG_DIR/list.json" >/dev/null
      mc admin policy attach lab "$run-list" --user "$READER" >/dev/null
      proxy=$(docker run -d --network "container:$server" -v "$volume:/counts" \
        -v "$PWD/read.conf:/etc/nginx/nginx.conf:ro" nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce nginx -g 'daemon off;')
      worker=$(docker run -d --device /dev/fuse --cap-add SYS_ADMIN -u tester \
        --network "container:$server" -v "$volume:/fixtures:ro" -v "$volume:/counts:ro" -v "$PWD:/lab:ro" \
        -e BUCKET -e READER -e READER_SECRET -e AWS_EC2_METADATA_DISABLED=true \
        -e RFF_EXPERIMENT="$1" local/rff-m1:dev timeout 150 python3 -u /lab/metadata.py)
      for step in replace delete conflict revoke restore; do
        if ! docker exec "$worker" timeout 90 sh -ec 'until test -f "/tmp/request-$1"; do sleep .1; done' sh "$step"; then
          docker logs "$worker"
          exit 1
        fi
        case "$step" in
          revoke) mc admin policy detach lab "$run" --user "$READER" >/dev/null ;;
          restore) mc admin policy attach lab "$run" --user "$READER" >/dev/null ;;
          *) docker run --rm --network "container:$server" -v "$PWD:/lab:ro" \
               -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY \
               local/rff-m1:dev python3 /lab/metadata.py "$step" ;;
        esac
        docker exec "$worker" touch "/tmp/done-$step"
      done
      result=$(docker wait "$worker")
      docker logs "$worker"
      test "$result" = 0
      exit 0
    fi
    docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester \
      --network "container:$server" -v "$volume:/fixtures:ro" -v "$PWD:/lab:ro" \
      -e BUCKET -e READER -e READER_SECRET -e AWS_EC2_METADATA_DISABLED=true \
      local/rff-m1:dev timeout 180 python3 -u /lab/directory.py
    exit 0
  fi
  seed() {
    docker run --rm --network "container:$server" -v "$volume:/fixtures" -v "$PWD:/lab:ro" \
      -e BUCKET -e READER -e READER_SECRET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY \
      local/rff-m1:dev python3 /lab/s3.py "$1"
  }
  reader() {
    docker run --rm -u tester --network "container:$server" -v "$volume:/fixtures:ro" \
      -e BUCKET -e READER -e READER_SECRET -e AWS_EC2_METADATA_DISABLED=true \
      local/rff-m1:dev sh -ec '
        export AWS_ACCESS_KEY_ID=$READER AWS_SECRET_ACCESS_KEY=$READER_SECRET
        if [ "$1" = current ]; then
          mkdir /tmp/mount
          check() {
            /fixtures/rustfs-fuse mount "$BUCKET" /tmp/mount --endpoint http://127.0.0.1:9000 --allow-http --check-s3
          }
          check
          if (export AWS_SECRET_ACCESS_KEY=invalid; check) 2>/tmp/denied; then exit 1; fi
          grep -q "S3 LIST failed" /tmp/denied
          echo "invalid credentials rejected"
        fi
        exec /fixtures/sdk_probe "$1"
      ' sh "$1"
  }
  if [[ $1 == faults ]]; then
    seed sdk
    docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester \
      --network "container:$server" -v "$volume:/fixtures:ro" -v "$PWD:/lab:ro" \
      -e BUCKET -e READER -e READER_SECRET -e AWS_EC2_METADATA_DISABLED=true \
      local/rff-m1:dev timeout 180 python3 -u /lab/faults.py
    exit 0
  fi
  if [[ $1 == read ]]; then
    seed sdk
    seed changes
    proxy=$(docker run -d --network "container:$server" -v "$volume:/counts" -v "$PWD/read.conf:/etc/nginx/nginx.conf:ro" nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce nginx -g 'daemon off;')
    worker=$(docker run -d --device /dev/fuse --cap-add SYS_ADMIN -u tester \
      --network "container:$server" -v "$volume:/fixtures:ro" -v "$PWD:/lab:ro" \
      -e BUCKET -e READER -e READER_SECRET -e AWS_EC2_METADATA_DISABLED=true \
      local/rff-m1:dev timeout 150 python3 -u /lab/read.py)
    for i in {1..120}; do
      if docker exec "$worker" test -f /tmp/opened 2>/dev/null; then
        seed mutate
        docker exec "$worker" touch /tmp/mutated
        break
      fi
      if [[ $(docker inspect -f '{{.State.Running}}' "$worker") != true ]]; then break; fi
      sleep 1
    done
    result=$(docker wait "$worker")
    docker logs "$worker"
    test "$result" = 0
    exit 0
  fi
  seed sdk
  reader current
  seed replace
  reader stale
  exit 0
fi
if [[ ${1:-} == p05-read || ${1:-} == p05 || ${1:-} == bench || ${1:-} == compare ]]; then
  mode=run
  client=()
  if [[ $1 == p05 || $1 == p05-read ]]; then
    mode=$1
    for variant in base p03 p04; do
      test -x "${RFF_BIN_DIR:?absolute Linux release directory required}/$variant"
      client+=(-v "$RFF_BIN_DIR/$variant:/client/$variant:ro")
    done
    if cmp -s "$RFF_BIN_DIR/base" "$RFF_BIN_DIR/p03" ||
       cmp -s "$RFF_BIN_DIR/p03" "$RFF_BIN_DIR/p04" ||
       cmp -s "$RFF_BIN_DIR/base" "$RFF_BIN_DIR/p04"; then
      echo "P05 expects three distinct binaries" >&2
      exit 1
    fi
    LC_ALL=C grep -aq RUSTFS_FUSE_LAB_COALESCE "$RFF_BIN_DIR/p03"
    LC_ALL=C grep -aq RUSTFS_FUSE_LAB_LIST_TTL_MS "$RFF_BIN_DIR/p04"
  elif [[ $1 == compare ]]; then
    mode=compare
    test -x "${RFF_BIN_DIR:?set RFF_BIN_DIR to the Linux release directory}/rustfs-fuse"
    client=(-v "$RFF_BIN_DIR/rustfs-fuse:/client/rustfs-fuse:ro")
  fi
  out=${2:?absolute output directory required}
  mkdir "$out"
  volume=$(docker volume create)
  proxy=$(docker run -d --network "container:$server" -v "$volume:/counts" -v "$PWD/nginx.conf:/etc/nginx/nginx.conf:ro" nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce nginx -g 'daemon off;')
  worker=$(docker run -d ${client[@]+"${client[@]}"} --name "$run-reader" --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" -v "$volume:/counts:ro" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET local/rff-m1:dev sleep infinity)
  docker run --rm --network "container:$server" -v "$PWD:/lab:ro" -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev python3 /lab/seed.py > "$out/manifest.txt"
  echo seeded
  docker exec "$worker" python3 /lab/bench.py "$mode" > "$out/raw.jsonl" 2> "$out/edge.log"
  if [[ $mode == p05-read ]]; then
    python3 summarize_p05.py "$out/raw.jsonl" --reads-only > "$out/summary.md"
  elif [[ $mode == p05 ]]; then
    python3 summarize_p05.py "$out/raw.jsonl" > "$out/summary.md"
  else
    python3 summarize.py "$out" > "$out/summary.md"
  fi
  exit 0
fi
docker run --rm --network "container:$server" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev python3 /lab/s3.py
if [[ ${1:-} == smoke ]]; then
  docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester \
    --network "container:$server" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET \
    local/rff-m1:dev timeout 120 python3 /lab/smoke.py
fi
