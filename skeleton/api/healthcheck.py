"""Container healthcheck: ``python -m skeleton.api.healthcheck`` (#148).

Requests ``/health/live/`` on the local port with a Host the instance accepts, resolved
without starting Django (a setup-mode Django would issue tokens): ``DJANGO_HEALTH_HOST``,
the stored ``health_host`` or the first ``allowed_hosts`` entry, environment first; in setup
mode, ``localhost``.

A maintenance is healthy too (#1543): the launcher then holds the port and answers 503 with
``X-Skeleton-Maintenance``. Docker asks whether the process of the container is alive, and it is; an
unhealthy container leaves the proxy of a panel, with the maintenance page and the rescue console
in it. Who asks whether the application is up (the agent, a balancer) reads the 503.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAINTENANCE_HEADER = "X-Skeleton-Maintenance"  # Sent only by deployment_agent.launcher.


def health_host(base_dir: Path) -> str:
    from skeleton.instance.resolve import LayeredEnviron, _stored, instance_paths
    from skeleton.instance.store import InstanceStore
    from skeleton.setup.mode import setup_required

    if setup_required(base_dir):
        return "localhost"
    database, key = instance_paths(base_dir)
    layered = LayeredEnviron(os.environ, _stored(InstanceStore(database), os.environ), key)
    explicit = (layered.get("DJANGO_HEALTH_HOST") or "").strip()
    if explicit and explicit != "*":
        return explicit
    for entry in layered.get("DJANGO_ALLOWED_HOSTS", "").split(","):
        candidate = entry.strip().lstrip(".")
        if candidate and candidate != "*":
            return candidate
    return "localhost"


def main() -> int:
    base_dir = Path(os.environ.get("SKELETON_PROJECT_ROOT") or Path.cwd())
    port = os.environ.get("SKELETON_HEALTHCHECK_PORT", "8000")
    request = urllib.request.Request(f"http://127.0.0.1:{port}/health/live/", headers={"Host": health_host(base_dir)})
    try:
        with urllib.request.urlopen(request, timeout=3) as response:  # noqa: S310 - fixed local URL
            return 0 if response.status == 200 else 1
    except urllib.error.HTTPError as error:
        with error:
            return 0 if error.code == 503 and error.headers.get(MAINTENANCE_HEADER) else 1


if __name__ == "__main__":
    sys.exit(main())
