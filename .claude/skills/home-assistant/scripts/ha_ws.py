#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["websockets>=12"]
# ///
"""Send one Home Assistant WebSocket command and print its result as JSON.
Called by ./ha; reads HA_URL and HL_HA_TOKEN from the environment."""
import asyncio, json, os, ssl, sys

import websockets


async def main() -> int:
    base = os.environ["HA_URL"].rstrip("/")
    url = base.replace("http", "ws", 1) + "/api/websocket"
    msg = json.loads(sys.argv[1])
    ctx = None
    if url.startswith("wss") and os.environ.get("HL_INSECURE") == "1":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    async with websockets.connect(url, max_size=None, ssl=ctx) as ws:
        await ws.recv()  # auth_required
        await ws.send(json.dumps({"type": "auth", "access_token": os.environ["HL_HA_TOKEN"]}))
        if json.loads(await ws.recv()).get("type") != "auth_ok":
            print("Home Assistant rejected the token", file=sys.stderr)
            return 1
        msg["id"] = 1
        await ws.send(json.dumps(msg))
        while True:
            r = json.loads(await ws.recv())
            if r.get("id") == 1 and r.get("type") == "result":
                break
        if not r.get("success"):
            print(json.dumps(r.get("error")), file=sys.stderr)
            return 1
        print(json.dumps(r.get("result")))
        return 0


sys.exit(asyncio.run(main()))
