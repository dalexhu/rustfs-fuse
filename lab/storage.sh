# Sourced only after cluster.sh has created the per-run identity and bucket.
[[ $(docker info --format '{{.Architecture}}') =~ ^(aarch64|arm64)$ ]]
case "$1-$2" in
  single-N1|ram-N1) nodes=("$gateway"); target=/data ;;
  volumes-A|volumes-B|ram4-A|memory-A) nodes=("$run-1" "$run-2" "$run-3" "$run-4"); target=/data1 ;;
  *) exit 2 ;;
esac
for server in "${nodes[@]}"; do
  fs=$(docker exec "$server" stat -f -c %T "$target")
  echo "storage $fs"
done
echo '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:PutObject","s3:GetObject"],"Resource":["arn:aws:s3:::'"$run"'/*"]}]}' > "$MC_CONFIG_DIR/storage.json"
mc admin policy create lab "$run-storage" "$MC_CONFIG_DIR/storage.json" >/dev/null
mc admin policy attach lab "$run-storage" --user "$READER" >/dev/null
routes=()
if [[ $2 == B ]]; then [[ $5 == costs && $RFF_ROLES =~ ^(meta|dispatch)$ ]]; fi
if [[ $2 =~ ^(A|B)$ ]]; then routes=(-e RFF_LAYOUT=D1 -e RFF_WRITER="$2" -e RFF_READ="$2"); fi
if [[ ${5:-} == costs ]]; then
  if [[ ${RFF_ROLES:-} == dispatch && ${RFF_PAYLOAD_MIB:-} == 8 ]]; then
    routes+=(-e RFF_PAYLOAD_MIB=8)
  fi
  python3 -Bu cost_host.py "$run" "$2" "$gateway" "${4:?round}" \
    docker run --rm -i --label "$label" --network "container:$gateway" --platform linux/arm64 \
    -v "$PWD:/lab:ro" -u tester -e BUCKET -e READER -e READER_SECRET "${routes[@]}" \
    local/rff-editor:dev timeout 600 python3 -Bu /lab/cost_worker.py "$2" "$4"
else
  FUSE_CYCLE=1 RFF_STORAGE=1 python3 -Bu server_host.py "$run" "$2" "$gateway" full "${4:?round}" \
    docker run --rm -i --label "$label" --network "container:$gateway" --platform linux/arm64 \
    -v "$PWD:/lab:ro" -u tester -e BUCKET -e READER -e READER_SECRET "${routes[@]}" \
    local/rff-editor:dev timeout 600 python3 -Bu /lab/storage.py "$2" "$4"
fi
echo "PASS verified conditional PUT and stale precondition"
