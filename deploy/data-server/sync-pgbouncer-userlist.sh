#!/bin/sh
# Sync the SCRAM-SHA-256 verifier of skeleton_runtime from pg_authid into PgBouncer's userlist (#922).
# No plaintext password is ever written to disk.
set -eu

target="/var/lib/postgresql/skeleton/pgbouncer_userlist.txt"
verifier="$(psql -h /var/run/postgresql -U "${POSTGRES_USER:-postgres}" -d "${POSTGRES_DB:-skeleton}" -Atc \
    "SELECT rolpassword FROM pg_authid WHERE rolname = 'skeleton_runtime'")"

case "$verifier" in
    SCRAM-SHA-256\$*)
        ;;
    *)
        echo "skeleton_runtime does not have a SCRAM-SHA-256 verifier" >&2
        exit 1
        ;;
esac

line="\"skeleton_runtime\" \"${verifier}\""
if [ -f "$target" ] && [ "$(cat "$target")" = "$line" ]; then
    exit 0
fi

umask 077
tmp="${target}.tmp.$$"
printf '%s\n' "$line" > "$tmp"
chown 70:70 "$tmp"
chmod 0600 "$tmp"
mv -f "$tmp" "$target"
