#!/usr/bin/env bash
# Sourced only in the disposable cluster.sh lab with a fresh bucket.
set -euo pipefail
pkg=${RFF_PACKAGES:?directory containing verified alpha and stable downloads}
test -d "$pkg"
route=$2
case $route in
  N1) target=9000; routes=() ;;
  A) target=9101; routes=(-e RFF_LAYOUT=D1 -e RFF_MOUNT=A) ;;
  proxy) target=9105; routes=(-e RFF_LAYOUT=D1 -e RFF_MOUNT=proxy) ;;
  *) exit 2 ;;
esac
suite=${3:-W09}
case $suite in W09|bench|faults|w15|w16|w17client) ;; *) exit 2 ;; esac
echo "$suite $route $run"
counts=$(docker volume create --label "$label")
config=w05.conf
if [[ $suite == w15 || $suite == w16 ]]; then config=w15.conf; fi
if [[ $suite == w17client ]]; then config=w17_client.conf; fi
sed "s/127.0.0.1:9000/127.0.0.1:$target/" "$config" > "$MC_CONFIG_DIR/count.conf"
if [[ $suite == w16 && ${W16_POLICY:-} =~ ^(barrier|buffered|linked)$ ]]; then
  sed -i.bak 's/\$uri/\$uri \$upstream_header_time \$upstream_response_time/' "$MC_CONFIG_DIR/count.conf"
fi
if [[ $suite == w16 && $W16_GROUP == safety ]]; then
  sed -i.bak -e '/^http {/a\
  map "$uri:$http_range" $deny { default 0; ~/denied:bytes= 1; }
' -e '/location \/ {/a\
      if ($deny) { return 403; }
' "$MC_CONFIG_DIR/count.conf"
fi
docker run -d --label "$label" --network "container:$gateway" -v "$counts:/counts" \
  -v "$MC_CONFIG_DIR/count.conf:/etc/nginx/nginx.conf:ro" "$proxy" >/dev/null
platform=linux/amd64
arm_mount=()
if [[ ${RFF_ARM_TRIAL:-} == 1 ]]; then
  [[ $suite == w16 || ( $suite == w17client && $W17_SMART =~ ^(8|9|reuse|park|aligned|slots|tail|interior)$ ) ]]
  platform=linux/arm64
  if [[ $suite == w16 && ${RFF_ARM_VOLUME:-} == 1 ]]; then
    stage_volume=$(docker volume create --label "$label")
    arm_mount=(-v "$stage_volume:/arm-stage" -e TMPDIR=/arm-stage)
  fi
fi
worker=$(docker run -d --platform "$platform" "${arm_mount[@]}" --label "$label" --tmpfs /scratch:size=2m,mode=1777 --device /dev/fuse --cap-add SYS_ADMIN \
  --security-opt apparmor=unconfined --network "container:$gateway" \
  -v "$counts:/counts:ro" -v "$PWD:/lab:ro" -v "$pkg:/pkg:ro" \
  -e RFF_VERIFY_ALL=1 -e RFF_ARM_TRIAL -e BASE_DIGEST -e BUCKET -e READER -e READER_SECRET "${routes[@]}" "${RFF_TEST_IMAGE:-local/rff-w89:dev}" sleep infinity)
version=0.2.0-alpha.1
digest=755fbe1d3a20b6d642b8e5cf430746cdfd8f21b16973ff51e62bba3dfab7b666
if [[ -n ${W11_SHA256:-} ]]; then
  [[ $W11_SHA256 =~ ^[0-9a-f]{64}$ ]]
  version=0.2.0-alpha.2
  digest=$W11_SHA256
fi
if [[ ${RFF_ARM_TRIAL:-} == 1 ]]; then
  version=0.2.0-alpha.2
  [[ $BASE_DIGEST =~ ^[a-f0-9]{64}$ ]]
  docker exec -u 0 -e BASE_DIGEST "$worker" sh -ec '
    test "$(uname -m)" = aarch64
    if [ "${TMPDIR:-}" = /arm-stage ]; then
      chown tester /arm-stage
      chmod 700 /arm-stage
      fs=$(stat -f -c %T /arm-stage)
      test "$fs" != tmpfs && test "$fs" != overlayfs || exit 1
      echo "stage volume $fs"
    fi
    echo "$BASE_DIGEST  /pkg/base" | sha256sum -c -
    install -m755 /pkg/base /client
    install -m755 /pkg/base /tmp/arm-base
    /client --version | grep -Fx "rustfs-fuse 0.2.0-alpha.2"
  '
else
docker exec -u 0 -e version="$version" -e digest="$digest" "$worker" sh -ec '
  cd /pkg
  echo "$digest  rustfs-fuse-v$version-linux-x86_64.tar.gz" | sha256sum -c -
  echo "2a2fb56e89b86492dead3998215004018066c84d12bb48d6666fdd3aa2f4c02c  rustfs-fuse-v0.1.0-linux-x86_64.tar.gz" | sha256sum -c -
  for v in 0.1.0 "$version"; do
    tar -xzf rustfs-fuse-v$v-linux-x86_64.tar.gz -C /tmp
  done
  ln -s "/tmp/rustfs-fuse-v$version-linux-x86_64/rustfs-fuse" /client
  /client --version | grep -Fx "rustfs-fuse $version"
'
fi
check() {
  docker exec -u tester "$worker" timeout 360 python3 -Bu "/lab/$1.py" "$2"
}
grant() {
  echo '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":['"$2"'],"Resource":["arn:aws:s3:::'"$run$3"'"]}]}' > "$MC_CONFIG_DIR/$1.json"
  mc admin policy create lab "$run-$1" "$MC_CONFIG_DIR/$1.json" >/dev/null
  mc admin policy attach lab "$run-$1" --user "$READER" >/dev/null
}
grant list '"s3:ListBucket","s3:GetBucketLocation"' ''
grant read '"s3:GetObject","s3:GetObjectTagging"' '/*'
grant write '"s3:PutObject","s3:PutObjectTagging","s3:DeleteObject"' '/*'
if [[ $suite == W09 ]]; then check w05 unknown; fi
grant version '"s3:GetBucketVersioning"' ''
if [[ $suite == w17client ]]; then
  [[ $version == 0.2.0-alpha.2 && $W17_DIGEST =~ ^[a-f0-9]{64}$ ]]
  grant parts '"s3:AbortMultipartUpload"' '/*'
  grant pending '"s3:ListBucketMultipartUploads"' ''
  docker exec -u 0 -e W17_DIGEST "$worker" sh -ec '
    echo "$W17_DIGEST  /pkg/w17" | sha256sum -c -
    rm /client
    install -m755 /pkg/w17 /client
  '
  if [[ ${W17_SMART:-} =~ ^([6789]|reuse|park|aligned|slots|tail|interior)$ ]]; then
    FUSE_CYCLE=1 python3 -Bu server_host.py "$run" "$route" "$gateway" "$W17_MODE" "$W17_ROUND" \
      docker exec -i -u tester -e W17_SMART -e W17_MODE -e W17_ROUND -e BENCH_ROUTE="$route" "$worker" \
      timeout 1800 python3 -Bu /lab/edit_cycle.py
    echo 'PASS verified full edit cycles'
    docker exec -u tester -e W17_SMART_ORIG="$W17_SMART" -e W17_MODE -e W17_ROUND -e BENCH_ROUTE="$route" "$worker" \
      timeout 600 python3 -Bu /lab/edit_faults.py
  else
    script=w17_client.py
    if [[ ${W17_SMART:-} =~ ^[12345]$ ]]; then script=w17_smart.py; fi
    docker exec -u tester -e RFF_VERIFY_ALL=0 -e RUSTFS_FUSE_LAB_COPY=w17-adaptive -e W17_MODE -e W17_DIGEST \
      -e W17_SMART -e W17_ROUND -e BENCH_ROUTE="$route" "$worker" timeout 2100 python3 -Bu /lab/"$script"
  fi
elif [[ $suite == w16 ]]; then
  [[ $version == 0.2.0-alpha.2 && $W16_DIGEST =~ ^[a-f0-9]{64}$ ]]
  docker exec -u 0 -e W16_DIGEST "$worker" sh -ec '
    echo "$W16_DIGEST  /pkg/w16" | sha256sum -c -
    rm /client
    install -m755 /pkg/w16 /client
  '
  script=w16.py
  if [[ $W16_GROUP == regression ]]; then
    [[ $route == N1 && $W16_MODE == smoke ]]
    script=write_regression.py
  fi
  docker exec -u tester -e RFF_VERIFY_ALL=0 -e RFF_PUT_HASH -e RFF_SYNC_TRACE="${W16_POLICY:-pipeline}" -e W16_GROUP -e W16_DIGEST -e W16_MODE -e W16_ROUND \
    -e BENCH_ROUTE="$route" "$worker" timeout 2100 python3 -Bu /lab/"$script"
elif [[ $suite == faults ]]; then
  source ./w10_control.sh
elif [[ $suite == w15 ]]; then
  [[ $version == 0.2.0-alpha.2 ]]
  # Include setup and verification in coarse node counters, separate from nginx.
  counters() {
    local id node=0
    for id in "${servers[@]}"; do
      node=$((node+1))
      docker exec "$id" sh -c 'cat /proc/net/dev; cat /sys/fs/cgroup/io.stat 2>/dev/null || true' |
        awk -v phase="$1" -v node="$node" '
          /:/ && $1 ~ /:$/ { rx+=$2; tx+=$10 }
          /rbytes=/ { for(i=2;i<=NF;i++) {
            split($i,a,"=")
            if(a[1]=="rbytes") r+=a[2]
            if(a[1]=="wbytes") w+=a[2]
          }}
          END { printf "NODE %s %d %.0f %.0f %s %s\n",phase,node,rx,tx,
                        (r==""?"na":sprintf("%.0f",r)),(w==""?"na":sprintf("%.0f",w)) }'
    done
  }
  servers=("$gateway")
  if [[ $route != N1 ]]; then servers=("$run-1" "$run-2" "$run-3" "$run-4"); fi
  counters before
  docker exec -u tester -e RFF_VERIFY_ALL=0 -e BENCH_ROUTE="$route" -e W15_GROUP -e W15_ROUND -e W15_MODE \
    "$worker" timeout 2100 python3 -Bu /lab/w15.py
  counters after
elif [[ $suite == bench ]]; then
  docker exec -u tester -e RFF_VERIFY_ALL=0 -e BENCH_ROUTE="$route" "$worker" \
    timeout 900 python3 -Bu /lab/w05.py w10
else
check w05 matrix
check rust_editor matrix
check rename_probe matrix
check w09 boundary
mc admin policy detach lab "$run-write" --user "$READER" >/dev/null
check w09 rollback
mc version enable "lab/$run" >/dev/null
check w05 versioned
mc version suspend "lab/$run" >/dev/null
check w05 suspended
fi
docker exec -u tester "$worker" sh -ec '! grep -q " - fuse" /proc/self/mountinfo'
if [[ $route != N1 ]]; then
  docker logs "$gateway" 2>&1 | awk -v port="$target" '
    $1==port && $2=="PUT" && $4==200 { backends[$3]=1 }
    END {
      if (port==9101 ? length(backends)!=1 : length(backends)<2) exit 1
      print "PASS successful PUT backends",length(backends)
    }'
fi
echo "PASS $route complete, no remaining mounts"
