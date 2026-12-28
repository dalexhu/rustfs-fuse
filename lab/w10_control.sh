# Run only from cluster.sh with this run's new four-volume cluster.
[[ $1 == volumes && $route == A ]]
for i in 3 4; do
  id=$(docker inspect -f '{{.Id}}' "$run-$i")
  test "$(docker inspect -f '{{index .Config.Labels "rff.run"}}' "$id")" = "$run"
  test "$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data1"}}{{.Name}}{{end}}{{end}}' "$id")" = "$run-$i"
  ids[$i]=$id
done
docker exec -u tester "$worker" timeout 1800 python3 -Bu /lab/w10_faults.py |
while IFS= read -r line; do
  echo "$line"
  [[ $line == CONTROL* ]] || continue
  step=${line#CONTROL }
  case $step in
    down3|up3) targets=("${ids[4]}") ;;
    down2|up2) targets=("${ids[3]}" "${ids[4]}") ;;
    revoke) mc admin policy detach lab "$run-write" --user "$READER" >/dev/null ;;
    grant) mc admin policy attach lab "$run-write" --user "$READER" >/dev/null ;;
    *) exit 2 ;;
  esac
  case $step in
    down*) docker stop -t 3 "${targets[@]}" >/dev/null; running=false ;;
    up*) docker start "${targets[@]}" >/dev/null; running=true ;;
  esac
  if [[ $step == down* || $step == up* ]]; then
    for id in "${targets[@]}"; do
      test "$(docker inspect -f '{{.State.Running}}' "$id")" = "$running"
    done
  fi
  docker exec -u tester "$worker" touch "/tmp/ack-$step"
done
