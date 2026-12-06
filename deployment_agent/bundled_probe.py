"""Executed only in a verified active release, never in the agent process (#1153).

Prints nothing; writes to ``argv[2]`` the app IDs the release's core provides to its apps (the
opted-in first-party apps of ``argv[1]``, a JSON list of names, and every library). An agent
installed from its own package has no core beside it, and a core older than ``plan-check``
answers only this way.
"""

import json
import sys
from pathlib import Path


def main() -> None:
    names, output = json.loads(sys.argv[1]), Path(sys.argv[2])
    from skeleton.conf.bundled import bundled_app_ids, library_app_ids

    ids = list(dict.fromkeys((*bundled_app_ids(tuple(names)), *library_app_ids())))
    output.write_text(json.dumps(ids), encoding="utf-8")


if __name__ == "__main__":
    main()
