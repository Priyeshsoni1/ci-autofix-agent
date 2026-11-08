"""Serve one of the agent's MCP servers over stdio for external MCP clients.

Examples::

    python -m app.mcp_servers repository /path/to/checkout
    python -m app.mcp_servers logs ./ci.log
"""

from __future__ import annotations

import sys
from pathlib import Path

from app.mcp_servers.servers import ToolContext, logs_server, repository_server
from app.repo.local import LocalRepo


def main() -> None:
    if len(sys.argv) < 3 or sys.argv[1] not in {"repository", "logs"}:
        print(__doc__)
        raise SystemExit(2)
    kind, target = sys.argv[1], sys.argv[2]
    if kind == "repository":
        srv = repository_server(ToolContext(repo=LocalRepo(target)))
    else:
        srv = logs_server(ToolContext(logs=Path(target).read_text(errors="replace")))
    srv.run("stdio")


if __name__ == "__main__":
    main()
