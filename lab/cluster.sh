#!/usr/bin/env bash
# One D1 cycle. Never use a caller-supplied cluster or credentials.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
run=rff-$(openssl rand -hex 8)
label="rff.run=$run"
image=$(sed -n 's/^image=//p' s3.sh)
proxy=nginx@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce
MC_CONFIG_DIR=$(mktemp -d)
export MC_CONFIG_DIR
export RUSTFS_ACCESS_KEY=admin$(openssl rand -hex 6) RUSTFS_SECRET_KEY=$(openssl rand -hex 24)
export READER=reader$(openssl rand -hex 6) READER_SECRET=$(openssl rand -hex 24) BUCKET=$run
cleanup() {
  local id
  for id in $(docker ps -aq --filter "label=$label"); do docker rm -fv "$id" >/dev/null; done
  for id in $(docker volume ls -q --filter "label=$label"); do docker volume rm "$id" >/dev/null; done
  for id in $(docker network ls -q --filter "label=$label"); do docker network rm "$id" >/dev/null; done
  rm -rf "$MC_CONFIG_DIR"
  test -z "$(docker ps -aq --filter "label=$label")"
  for kind in volume network; do
    test -z "$(docker "$kind" ls -q --filter "label=$label")"
  done
  echo "PASS cleanup $run"
}

trap cleanup EXIT
trap 'exit 130' INT TERM
echo "lab=${1:-volumes} $run"
docker network create --label "$label" "$run" >/dev/null
start_cluster() {
local n d i dest addr attempt drives paths vol conf
case ${1:-volumes} in
  volumes) drives=1; paths=/data1 ;;
  ram4) drives=1; paths=/data1 ;;
  memory) drives=4; paths='/data{1...4}' ;;
  *) exit 2 ;;
esac
for n in 1 2 3 4; do
  mounts=()
  if [[ $1 == ram4 ]]; then
    mounts=(--tmpfs /data1:rw,size=512m,uid=10001,gid=10001,mode=750)
  elif [[ $drives == 1 ]]; then
    vol="$run-$n"
    docker volume create --label "$label" "$vol" >/dev/null
    mounts=(-v "$vol:/data1")
    docker run --rm --label "$label" --network none "${mounts[@]}" -u 0 --entrypoint sh "$image" \
      -c 'chown 10001:10001 /data1'
  else
    for d in 1 2 3 4; do
      mounts+=(--tmpfs "/data$d:rw,size=512m,uid=10001,gid=10001,mode=750")
    done
  fi
  docker run -d --label "$label" --name "$run-$n" --network "$run" --network-alias "node$n" \
    --hostname "node$n" "${mounts[@]}" -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY \
    -e RUSTFS_VOLUMES="http://node{1...4}:9000$paths" "$image" >/dev/null
done
conf="$MC_CONFIG_DIR/nginx.conf"
cat >"$conf" <<'NGINX'
events {}
http {
  log_format route '$server_port $request_method $upstream_addr $status';
  access_log /dev/stdout route;
  client_max_body_size 80m;
  proxy_set_header Host $http_host;
  proxy_next_upstream off;
  proxy_cache off;
  proxy_http_version 1.1;
  proxy_request_buffering off;
  upstream pool { server node1:9000; server node2:9000; server node3:9000; server node4:9000; }
NGINX
ports=()
for i in 1 2 3 4 5; do
  dest="node$i:9000"
  if [[ $i == 5 ]]; then dest=pool; fi
  echo "server { listen 910$i; location / { proxy_pass http://$dest; } }" >>"$conf"
  ports+=(-p "127.0.0.1::910$i")
done
echo '}' >>"$conf"
docker run -d --label "$label" --name "$run-gw" --network "$run" "${ports[@]}" \
  -v "$conf:/etc/nginx/nginx.conf:ro" "$proxy" >/dev/null
for i in 1 2 3 4 5; do
  addr=$(docker port "$run-gw" "910$i/tcp")
  [[ $addr == 127.0.0.1:* ]]
  for attempt in {1..90}; do
    if curl --max-time 2 -fs "http://$addr/health/ready" >/dev/null; then break; fi
    sleep 1
  done
  curl --max-time 3 -fsS "http://$addr/health/ready" >/dev/null
  export "MC_HOST_n$i=http://$READER:$READER_SECRET@$addr"
  if [[ $i == 1 ]]; then export MC_HOST_lab="http://$RUSTFS_ACCESS_KEY:$RUSTFS_SECRET_KEY@$addr"; fi
done
mc admin info lab --json > "$MC_CONFIG_DIR/info"
jq '.info | {backend,servers:[.servers[]|{state,version,endpoint,drives:(.drives|length)}]}' "$MC_CONFIG_DIR/info"
jq -e --argjson d "$drives" '
  .info | (.backend.backendType=="Erasure" and .backend.onlineDisks==4*$d and
    .backend.offlineDisks==0 and .backend.totalSets==[1] and
    .backend.totalDrivesPerSet==[4*$d] and
    ([.servers[].endpoint]|sort)==["node1:9000","node2:9000","node3:9000","node4:9000"] and
    all(.servers[]; .state=="online" and (.drives|length)==$d))
' "$MC_CONFIG_DIR/info" >/dev/null
}
if [[ ${1:-} =~ ^(single|ram)$ && ${2:-} == N1 ]]; then
  mounts=()
  if [[ $1 == ram ]]; then mounts+=(--tmpfs /data:rw,size=512m,uid=10001,gid=10001,mode=750); fi
  gateway=$(docker run -d "${mounts[@]}" --label "$label" --network "$run" -p 127.0.0.1::9000 \
    -e RUSTFS_ACCESS_KEY -e RUSTFS_SECRET_KEY "$image")
  addr=$(docker port "$gateway" 9000/tcp)
  for attempt in {1..90}; do
    if curl --max-time 2 -fs "http://$addr/health/ready" >/dev/null; then break; fi
    sleep 1
  done
  export MC_HOST_lab="http://$RUSTFS_ACCESS_KEY:$RUSTFS_SECRET_KEY@$addr"
else
  start_cluster "$@"
  gateway="$run-gw"
fi
mc mb "lab/$run" >/dev/null
mc admin user add lab "$READER" "$READER_SECRET" >/dev/null
if [[ ${3:-} == storage && $2 =~ ^(N1|A|B)$ ]]; then
  source ./storage.sh
  exit 0
fi
case ${2:-} in
  A|proxy|N1)
    source ./w09.sh
    exit 0 ;;

  w08|'') ;;
  *) exit 2 ;;
esac
cat >"$MC_CONFIG_DIR/policy" <<POLICY
{"Version":"2012-10-17","Statement":[
{"Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation","s3:GetBucketVersioning"],"Resource":["arn:aws:s3:::$run"]},
{"Effect":"Allow","Action":["s3:GetObject","s3:GetObjectTagging","s3:PutObject","s3:DeleteObject","s3:AbortMultipartUpload"],"Resource":["arn:aws:s3:::$run/*"]}]}
POLICY
mc admin policy create lab "$run" "$MC_CONFIG_DIR/policy" >/dev/null
mc admin policy attach lab "$run" --user "$READER" >/dev/null
if [[ ${2:-} == w08 ]]; then
  docker run --rm --label "$label" --network "container:$run-gw" -v "$PWD:/lab:ro" \
    -e RFF_LAYOUT=D1 -e BUCKET -e READER -e READER_SECRET -u tester "${RFF_TEST_IMAGE:-local/rff-m1:dev}" timeout 900 python3 -Bu /lab/w08.py
  exit 0
fi
for i in 1 2 3 4 5; do
  data=$(openssl rand -hex 32)
  echo "$data" | mc --json pipe "n$i/$run/marker-$i" >/dev/null
  for j in 1 2 3 4 5; do
    test "$(mc cat "n$j/$run/marker-$i")" = "$data"
  done
  echo "PASS writer=$i reads=5"
done
# Use the same loopback routes and restricted account as the FUSE worker.
docker run --rm --label "$label" --network "container:$run-gw" -v "$PWD:/lab:ro" \
  -e RFF_LAYOUT=D1 -e BUCKET -e READER -e READER_SECRET debian:13 sh -ec '
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -qq --no-install-recommends python3-boto3 >/dev/null
    python3 -B /lab/cluster_probe.py
  '
docker logs "$run-gw" 2>&1 | awk '
  /^910[1-5] (GET|PUT) / && $4==200 {
    if ($1==9105) pool[$3]=1
    else {
      if ($1 in dest && dest[$1]!=$3) exit 1
      dest[$1]=$3
      direct[$3]=1
    }
  }
  END {
    if (length(direct)!=4 || length(pool)<2) exit 1
    for (addr in pool) if (!(addr in direct)) exit 1
    for (port in dest) print port,dest[port]
    print "PASS direct=4 proxy_backends=" length(pool)
  }'
