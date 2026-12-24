# Shell helpers of the CI single-node rehearsal (#1520), sourced by each step of the job "Stack de um nó
# pelo setup" in .github/workflows/ci.yml. HOST is the public address of the instance (in /etc/hosts of
# the runner), and the instance keeps one project name, "one", from the setup to the cluster.

one() {
  docker compose -p one --env-file "$RUNNER_TEMP/one.env" -f compose.standalone.yaml -f compose.proxy.yaml \
    -f "$RUNNER_TEMP/compose.ci.yaml" -f "$RUNNER_TEMP/compose.one.yaml" "$@"
}

# node <one|two>: the same instance as a cluster; "one" is the node the setup installed.
node() {
  name=$1
  shift
  docker compose -p "$name" --env-file "$RUNNER_TEMP/node-$name.env" -f compose.yaml \
    -f "$RUNNER_TEMP/compose.ci.yaml" "$@"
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
in_release='cd /releases/current && SKELETON_PROJECT_ROOT=$PWD SKELETON_DEPLOYMENT_INVENTORY=$PWD/inventory.json PYTHONPATH=$PWD exec .venv/bin/python "$@"'

# The root of the proxy's own authority, once it has made one.
proxy_ca() {
  for _ in $(seq 1 30); do
    one cp proxy:/data/caddy/pki/authorities/local/root.crt "$RUNNER_TEMP/proxy-ca.crt" 2>/dev/null && return 0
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
