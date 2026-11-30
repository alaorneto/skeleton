# Shell helpers of the CI update rehearsal (#1004), sourced by each step of the job in
# .github/workflows/ci.yml after `python tools/upgrade_rehearsal.py packages` set STACK and NEXT_TREE.
# The node runs the images of the next tree (this pull request at the next version), the agent sees
# the packages at /rehearsal, and the data server's superuser reads the rows (bypassing RLS).

node() {
  docker compose -p rehearsal --env-file "$RUNNER_TEMP/node.env" --project-directory "$NEXT_TREE" \
    -f "$NEXT_TREE/compose.yaml" -f "$RUNNER_TEMP/compose.ci.yaml" "$@"
}

agent() {
  node exec -T agent python -m deployment_agent.entry --config /agent/private/agent.json "$@"
}

sql() {
  docker compose -p ci-data --env-file "$RUNNER_TEMP/data.env" -f deploy/data-server/compose.yaml --profile pooler \
    exec -T postgres psql -U postgres -d skeleton -v ON_ERROR_STOP=1 -Atc "$1"
}

healthy() {
  for _ in $(seq 1 240); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$(node ps -q "$1")")" = healthy ] && return 0
    sleep 5
  done
  node logs --no-color "$1" | tail -200
  return 1
}

ready() {
  for _ in $(seq 1 120); do
    curl -fsS -o /dev/null -H 'Host: localhost' http://127.0.0.1:8000/health/ready/ && return 0
    sleep 5
  done
  echo "the web never got ready" >&2
  return 1
}

release_is() {
  body=$(curl -fsS -H 'Host: localhost' http://127.0.0.1:8000/health/release/)
  echo "$body"
  [ "$(echo "$body" | jq -r .core.version)" = "$1" ]
}

# update <package file>: upload, preview, submit and wait; prints the final operation (JSON).
update() {
  core=$(agent upload "/rehearsal/$1" | jq -r .core.digest)
  plan=$(agent preview core_update --artifact "$core")
  echo "$plan" | jq -c '{id, migration_mode, migration_mode_reason, migrations: (.migrations | length)}' >&2
  operation_id=$(python -c 'import uuid; print(uuid.uuid4())')
  agent submit --plan-id "$(echo "$plan" | jq -r .id)" --plan-digest "$(echo "$plan" | jq -r .digest)" \
    --generation "$(echo "$plan" | jq -r .generation)" --operation-id "$operation_id" \
    --actor-id "$(python -c 'import uuid; print(uuid.uuid4())')" \
    --request-id "$(python -c 'import uuid; print(uuid.uuid4())')" >/dev/null
  for _ in $(seq 1 240); do
    state=$(agent operation "$operation_id" | jq -r .state)
    case "$state" in
      succeeded | failed | cancelled | restored | interrupted) break ;;
    esac
    sleep 5
  done
  agent operation "$operation_id"
}
