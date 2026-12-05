"""Render kabi platformalarda port talab qilinadi — kichik health server."""

from __future__ import annotations

import asyncio
import logging

from aiohttp import web

log = logging.getLogger(__name__)


async def serve_health(port: int) -> None:
    async def handle(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    app = web.Application()
    app.router.add_get("/", handle)
    app.router.add_get("/health", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    log.info("Health server: 0.0.0.0:%s", port)


def start_health_server(port: int) -> asyncio.Task:
    return asyncio.create_task(serve_health(port))
