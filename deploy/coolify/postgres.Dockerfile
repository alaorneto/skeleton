# PostgreSQL of the Coolify sandbox (#369): the pinned image of compose.yaml plus the reviewed
# bootstrap, applied by the entrypoint only when the data volume is created.
FROM postgres:16.16@sha256:8c56a5f8982cf54400049fdfa1887ac6c3894f9a3c2e1c96646a69a7b9751084
COPY deploy/postgres/bootstrap.sql /opt/skeleton/bootstrap.sql
# Executable, so the entrypoint runs it in its own shell instead of sourcing it.
COPY --chmod=0755 deploy/coolify/postgres-init.sh /docker-entrypoint-initdb.d/10-skeleton.sh
