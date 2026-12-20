"""Exercise an isolated server over loopback without touching configured databases."""

import asyncio
import secrets
import socket
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import uvicorn
from network_core import HTTPClient, NetworkRequest
from storage_core import Database

from .accounts import Directory, Role
from .api import build
from .config import Config
from .migration import migrate


async def exercise(client: HTTPClient, password: str) -> None:
    async def call(path: str, method: str = "GET", data: object | None = None) -> Any:
        request = (
            NetworkRequest.json_request(path, data, method=method, headers=headers)
            if data is not None
            else NetworkRequest(path, method=method, headers=headers)
        )
        result = await client.send(request)
        return result.json() if result.data else None

    headers: dict[str, str] = {}
    await call("/health/ready")
    pair = await call(
        "/api/v1/auth/login", "POST", {"tenant": "sample", "login": "manager", "password": password}
    )
    headers["Authorization"] = "Bearer " + pair["access_token"]
    floors = "/api/v1/organizations/sample/floors"
    await call(floors, "POST", {"id": "lobby", "name": "Lobby", "location": "West"})
    wall = {"kind": "wall", "start": {"x": 0, "y": 0}, "end": {"x": 4, "y": 0}}
    await call(
        floors + "/lobby/revisions", "POST", {"version": 1, "geometry": {"segments": [wall]}}
    )
    await call(floors + "/lobby/revisions/1/publish", "POST", {"version": 2})
    plan = await call(floors + "/lobby/plan")
    if plan["data"]["geometry"]["segments"] != [wall]:
        raise RuntimeError("Published geometry differs from the submitted plan.")
    await call("/api/v1/auth/logout", "POST")


async def smoke() -> None:
    with TemporaryDirectory() as folder, socket.socket() as sock:
        config = Config(f"sqlite:///{Path(folder) / 'smoke.sqlite'}", secrets.token_bytes(32))
        password = secrets.token_urlsafe(24)
        async with Database(config.url) as db:
            await migrate(db)
            await Directory(db).add("sample", "manager", Role.ADMIN, password)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(
                build(config), log_level="warning", proxy_headers=False, access_log=False, ws="none"
            )
        )
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if task.done():
                        raise RuntimeError("Server failed to start.")
                    await asyncio.sleep(0.01)
                async with HTTPClient(f"http://127.0.0.1:{port}", retries=0) as client:
                    await exercise(client, password)
        finally:
            server.should_exit = True
            await task
    print("Loopback smoke test passed. Signed in, published and read a plan, then signed out.")
