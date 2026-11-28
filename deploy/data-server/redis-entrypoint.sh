#!/bin/sh
# Entrypoint of the Redis of one instance on the data server (#922).
# Writes a 0600 redis.conf with TLS required (port 0, tls-port 6379) and requirepass inside the
# private config file instead of passing the password on the command line (argv / ps).
set -eu

: "${REDIS_PASSWORD:?Define the Redis password}"
nl='
'
cr="$(printf '\r')"
case "$REDIS_PASSWORD" in
    *\"*|*\'*|*\\*|*"$nl"*|*"$cr"*)
        echo "Invalid characters in REDIS_PASSWORD" >&2
        exit 1
        ;;
esac
maxmemory="${REDIS_MAXMEMORY:-256mb}"
case "$maxmemory" in
    *[!0-9a-zA-Z]*)
        echo "Invalid REDIS_MAXMEMORY" >&2
        exit 1
        ;;
esac

mkdir -p /run/redis
cp /opt/data-server/tls/server.crt /run/redis/server.crt
cp /opt/data-server/tls/server.key /run/redis/server.key
ca_line=""
if [ -f /opt/data-server/tls/ca.crt ]; then
    cp /opt/data-server/tls/ca.crt /run/redis/ca.crt
    ca_line="tls-ca-cert-file /run/redis/ca.crt"
fi

umask 077
cat > /run/redis/redis.conf <<EOF
port 0
tls-port 6379
tls-cert-file /run/redis/server.crt
tls-key-file /run/redis/server.key
tls-auth-clients no
${ca_line}
maxmemory ${maxmemory}
maxmemory-policy volatile-lru
requirepass "${REDIS_PASSWORD}"
EOF

chown -R redis:redis /run/redis
chmod 0700 /run/redis
chmod 0600 /run/redis/server.key /run/redis/redis.conf
chmod 0644 /run/redis/server.crt
if [ -f /run/redis/ca.crt ]; then
    chmod 0644 /run/redis/ca.crt
fi

exec docker-entrypoint.sh redis-server /run/redis/redis.conf
