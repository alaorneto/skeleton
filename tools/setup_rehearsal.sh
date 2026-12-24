# Shell helpers of the CI production rehearsal (#1520, #1521), sourced by each step of the job "Stack de um nó
# pelo setup" in .github/workflows/ci.yml. HOST is the public address of the instance (in /etc/hosts of
# the runner), and the instance keeps one project name, "one", from the setup to the second node.

one() {
  docker compose -p one --env-file "$RUNNER_TEMP/one.env" -f compose.standalone.yaml -f compose.proxy.yaml \
    -f "$RUNNER_TEMP/compose.ci.yaml" -f "$RUNNER_TEMP/compose.one.yaml" "$@"
}

# node <one|two>: the same instance with one configuration for its nodes. "one" is the node the setup
# installed, still behind its proxy; "two" gets nothing of the rehearsal, not even the package.
node() {
  node_name=$1
  shift
  set -- -f "$RUNNER_TEMP/compose.hosts.yaml" "$@"
  if [ "$node_name" = one ]; then
    set -- -f compose.proxy.yaml -f "$RUNNER_TEMP/compose.ci.yaml" -f "$RUNNER_TEMP/compose.one.yaml" "$@"
  fi
  docker compose -p "$node_name" --env-file "$RUNNER_TEMP/node-$node_name.env" -f compose.node.yaml "$@"
}

# both_nodes: the accounts, each one's sessions on the other and the old attachment open on both nodes, whose
# configuration passes the checks.
both_nodes() {
  python tools/setup_rehearsal.py login --url http://127.0.0.1:8000 --host "$HOST" --also-at http://127.0.0.1:8001
  python tools/setup_rehearsal.py login --url http://127.0.0.1:8001 --host "$HOST" --also-at http://127.0.0.1:8000
  for project in one two; do
    [ "$(node "$project" exec -T web cat /files/ci-probe)" = kept ]
    node "$project" exec -T web sh -c "$in_release" sh manage.py check --deploy --fail-level ERROR
  done
}

# from_email <one|two>: the sender the settings of this node resolve now.
from_email() {
  node "$1" exec -T web sh -c "$in_release" sh manage.py shell -c \
    'from django.conf import settings; print(settings.DEFAULT_FROM_EMAIL)' | tail -n 1 | tr -d '\r'
}

# key_hash <one|two>: a digest of the node's keys. By line: the setup's file has no newline at its end.
key_hash() {
  node "$1" exec -T web cat /instance/keys/master.key | grep . | sha256sum | cut -d ' ' -f 1
}

# same <what> <got> <expected>: under set -e a bare [ ] would end the step without a word.
same() {
  [ "$2" = "$3" ] || { echo "$1: '$2', esperado '$3'" >&2; return 1; }
}

# watch_site / site_stayed_up: at each second, at least one of the two nodes was ready (as a balancer sees).
watch_site() {
  : > "$RUNNER_TEMP/site-down"
  (
    while :; do
      up=no
      for port in 8000 8001; do
        if curl -fsS -m 5 -o /dev/null -H "Host: $HOST" "http://127.0.0.1:$port/health/ready/" 2>/dev/null; then up=yes; fi
      done
      [ "$up" = yes ] || date >> "$RUNNER_TEMP/site-down"
      sleep 1
    done
  ) &
  watcher=$!
}

site_stayed_up() {
  kill "$watcher"
  if [ -s "$RUNNER_TEMP/site-down" ]; then
    echo "nenhum nó atendia em:" >&2
    cat "$RUNNER_TEMP/site-down" >&2
    return 1
  fi
}

data() {
  docker compose -p data --env-file "$RUNNER_TEMP/data.env" -f deploy/data-server/compose.yaml "$@"
}

# healthy <service> <compose command...>
healthy() {
  service=$1
  shift
  for _ in $(seq 1 240); do
    [ "$(docker inspect -f '{{.State.Health.Status}}' "$("$@" ps -q "$service")")" = healthy ] && return 0
    sleep 5
  done
  "$@" logs --no-color "$service" | tail -200
  return 1
}

# The screens at the public address, through the TLS of the proxy.
public() {
  step=$1
  shift
  python tools/setup_rehearsal.py "$step" --url "https://$HOST" --host "$HOST" --cafile "$RUNNER_TEMP/proxy-ca.crt" "$@"
}

# release <web command...>: a command of the active release, as docs/backup-recovery.md runs it.
# With several nodes the switches of the apps come from the agent, in the control volume (#1528).
in_release='[ ! -f /control/node.env ] || { set -a; . /control/node.env; set +a; }; cd /releases/current && SKELETON_PROJECT_ROOT=$PWD SKELETON_DEPLOYMENT_INVENTORY=$PWD/inventory.json PYTHONPATH=$PWD exec .venv/bin/python "$@"'

# The root of the proxy's own authority, once it has made one.
proxy_ca() {
  for _ in $(seq 1 30); do
    # Readable by the agent of the second node too, which runs as another user.
    one cp proxy:/data/caddy/pki/authorities/local/root.crt "$RUNNER_TEMP/proxy-ca.crt" 2>/dev/null &&
      chmod 0644 "$RUNNER_TEMP/proxy-ca.crt" && return 0
    sleep 2
  done
  return 1
}

# no_owner <compose command...>: the owner credential never reaches the application services. A known
# variable has to show up in the same reading, or an unreadable /proc would pass as a clean one.
no_owner() {
  for service in web worker scheduler; do
    environment=$("$@" exec -T "$service" sh -c 'cat /proc/[0-9]*/environ 2>/dev/null | tr "\0" "\n"')
    if ! printf '%s\n' "$environment" | grep -q '^DJANGO_SETTINGS_MODULE='; then
      echo "ambiente de $service ilegível" >&2
      return 1
    fi
    if printf '%s\n' "$environment" | grep -E 'skeleton_owner|OWNER_DB_PASSWORD|MIGRATION_DATABASE_URL=.'; then
      echo "owner no ambiente de $service" >&2
      return 1
    fi
  done
}
