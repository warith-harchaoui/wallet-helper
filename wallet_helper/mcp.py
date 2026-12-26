"""wallet-helper: Model Context Protocol (MCP) surface (optional ``[mcp]`` extra).

A thin adapter that exposes the FastAPI app from :mod:`wallet_helper.api` as MCP
tools, so any MCP-aware host (an agent runtime, an IDE integration, a custom
shell) can call the centralized dedup server as first-class tools: claim, run,
and submit a lease; check /stats; fetch a stored /result; clear or evict the
store. Uses `fastmcp`
(https://github.com/tadata-org/fastmcp): one wrapper publishes the whole
existing HTTP surface, so the routes are never duplicated.

Install the extra to pull in ``fastmcp``::

    pip install "wallet-helper[mcp]"

Then run the server (HTTP API + MCP endpoint at ``/mcp``)::

    wallet-helper-mcp             # console entry point
    python -m wallet_helper.mcp   # equivalent

Author
------
Warith HARCHAOUI, https://linkedin.com/in/warith-harchaoui
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

try:
    from fastmcp import FastMCP
except ModuleNotFoundError as exc:  # pragma: no cover - only hit without the extra
    raise SystemExit(
        "The MCP surface needs the optional 'mcp' extra. Install it with\n  pip install 'wallet-helper[mcp]'"
    ) from exc

# Reuse the exact same FastAPI app: MCP is a thin wrapper on top, no new routes.
from wallet_helper.api import app

# Publish the HTTP endpoints (claim / submit / release / extend / result /
# stats / clear / evict) as MCP tools.
mcp = FastMCP.from_fastapi(
    app=app,
    name="wallet-helper",
    instructions=(
        "wallet-helper MCP tools: persistent, content-addressed memoization "
        "for expensive calls, with single-flight so concurrent identical "
        "calls collapse into one. Claim a lease, submit or fetch a result, "
        "inspect stats, clear or evict the store — entirely on the local "
        "machine (or a shared server you point every client at)."
    ),
)
_mcp_app = mcp.http_app(path="/mcp", json_response=True)
_orig_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _mcp_lifespan(target_app: Any) -> AsyncIterator[None]:
    """Run the API's own lifespan and FastMCP's together, the MCP one inside.

    FastMCP's session manager only starts in its app's lifespan, which a mounted
    sub-app never gets: without this wrapper ``/mcp`` has no session manager
    to serve its requests.
    """
    async with _orig_lifespan(target_app):
        async with _mcp_app.lifespan(target_app):
            yield


app.router.lifespan_context = _mcp_lifespan
for _route in _mcp_app.routes:
    app.router.routes.append(_route)


def main(argv: list[str] | None = None) -> None:
    """Console entry point (``wallet-helper-mcp``): serve the API + MCP endpoint.

    Boots the FastAPI app (now serving both the plain HTTP routes and the
    ``/mcp`` MCP endpoint) with uvicorn in a single worker.
    Local-first: binds to loopback by default (override with ``--host`` /
    ``--port`` or ``WALLET_HELPER_HOST`` / ``WALLET_HELPER_PORT``). A click command,
    so ``--help`` answers instead of starting the server.
    """
    import click

    @click.command(context_settings={"help_option_names": ["-h", "--help"]})
    @click.option("--host", envvar="WALLET_HELPER_HOST", default="127.0.0.1", show_default=True)
    @click.option("--port", envvar="WALLET_HELPER_PORT", default=8012, type=int, show_default=True)
    def serve(host: str, port: int) -> None:
        """Serve the wallet-helper HTTP API and its MCP endpoint (/mcp)."""
        import uvicorn

        print(f"wallet-helper API + MCP -> http://{host}:{port}  (MCP at /mcp)")
        uvicorn.run(app, host=host, port=port, workers=1)

    serve.main(args=argv, prog_name="wallet-helper-mcp")


if __name__ == "__main__":  # pragma: no cover
    main()
