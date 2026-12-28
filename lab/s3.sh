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
cat > "$MC_CONFIG_DIR/read.json" <<POLICY
{"Version":"2012-10-17","Statement":[
  {"Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation"],"Resource":["arn:aws:s3:::$run"]},
  {"Effect":"Allow","Action":["s3:GetObject"],"Resource":["arn:aws:s3:::$run/*"]}
]}
POLICY
mc admin policy create lab "$run" "$MC_CONFIG_DIR/read.json" >/dev/null
mc admin policy attach lab "$run" --user "$READER" >/dev/null
echo "run=$run"
if [[ ${1:-} == sdk || ${1:-} == directory || ${1:-} == read ]]; then
  volume=$(docker volume create)
  docker run --rm -v "$PWD/..:/source:ro" -v "$volume:/fixtures" local/rff-m1:dev sh -ec '
    mkdir /tmp/sdk && cd /tmp/sdk
    cp -r /source/Cargo.* /source/rust-toolchain.toml /source/src /source/examples .
    cargo build --locked --bin rustfs-fuse --example sdk_probe
    cp target/debug/rustfs-fuse target/debug/examples/sdk_probe /fixtures/
  '
  if [[ $1 == directory ]]; then
    docker run --rm --network "container:$server" -v "$PWD:/lab:ro" \
      -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev \
      python3 /lab/seed.py directory >/dev/null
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
if [[ ${1:-} == bench ]]; then
  out=${2:?absolute output directory required}
  mkdir "$out"
  volume=$(docker volume create)
  proxy=$(docker run -d --network "container:$server" -v "$volume:/counts" -v "$PWD/nginx.conf:/etc/nginx/nginx.conf:ro" nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce nginx -g 'daemon off;')
  worker=$(docker run -d --name "$run-reader" --device /dev/fuse --cap-add SYS_ADMIN -u tester --network "container:$server" -v "$volume:/counts:ro" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET local/rff-m1:dev sleep infinity)
  docker run --rm --network "container:$server" -v "$PWD:/lab:ro" -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev python3 /lab/seed.py > "$out/manifest.txt"
  echo seeded
  docker exec "$worker" python3 /lab/bench.py run > "$out/raw.jsonl" 2> "$out/edge.log"
  python3 summarize.py "$out" > "$out/summary.md"
  exit 0
fi
docker run --rm --network "container:$server" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY local/rff-m1:dev python3 /lab/s3.py
if [[ ${1:-} == smoke ]]; then
  docker run --rm --device /dev/fuse --cap-add SYS_ADMIN -u tester \
    --network "container:$server" -v "$PWD:/lab:ro" -e READER -e READER_SECRET -e BUCKET \
    local/rff-m1:dev timeout 120 python3 /lab/smoke.py
fi
