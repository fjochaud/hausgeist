"""Home Assistant Supervisor REST & WebSocket client."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp
import websockets

from hausgeist.ontology import EntitySnapshot

logger = logging.getLogger(__name__)


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


class HomeAssistantClient:
    """Connects to HA Core via Supervisor proxy using SUPERVISOR_TOKEN."""

    def __init__(
        self,
        token: str | None = None,
        rest_url: str = "http://supervisor/core/api",
        ws_url: str = "ws://supervisor/core/websocket",
    ) -> None:
        if token:
            self.token = token
        elif "SUPERVISOR_TOKEN" in os.environ:
            self.token = os.environ["SUPERVISOR_TOKEN"]
        else:
            s6_token = Path("/run/s6/container_environment/SUPERVISOR_TOKEN")
            if s6_token.exists():
                self.token = s6_token.read_text(encoding="utf-8").strip()
            else:
                raise KeyError("SUPERVISOR_TOKEN not found in env or s6 container_environment")
        self.rest_url = rest_url.rstrip("/")
        self.ws_url = ws_url
        self._msg_id = 1
        self._session: aiohttp.ClientSession | None = None

    async def __aenter__(self) -> "HomeAssistantClient":
        self._session = aiohttp.ClientSession(
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            }
        )
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._session:
            await self._session.close()

    async def fetch_states(self, filter_ids: set[str] | None = None) -> dict[str, EntitySnapshot]:
        assert self._session is not None
        async with self._session.get(f"{self.rest_url}/states") as resp:
            resp.raise_for_status()
            items = await resp.json()

        result: dict[str, EntitySnapshot] = {}
        for item in items:
            eid = item["entity_id"]
            if filter_ids is not None and eid not in filter_ids:
                continue
            result[eid] = EntitySnapshot(
                entity_id=eid,
                state=str(item["state"]),
                attributes=dict(item.get("attributes", {})),
                last_changed=_parse_iso(item.get("last_changed")),
            )
        return result

    async def set_state(
        self, entity_id: str, state: str, attributes: dict[str, Any]
    ) -> None:
        assert self._session is not None
        payload = {"state": state, "attributes": attributes}
        async with self._session.post(f"{self.rest_url}/states/{entity_id}", json=payload) as resp:
            if resp.status >= 400:
                text = await resp.text()
                logger.warning("Failed to publish state %s: %s %s", entity_id, resp.status, text)

    async def call_service(
        self, domain: str, service: str, data: dict[str, Any]
    ) -> None:
        assert self._session is not None
        async with self._session.post(
            f"{self.rest_url}/services/{domain}/{service}", json=data
        ) as resp:
            resp.raise_for_status()

    async def listen_state_changes(
        self,
        tracked_ids: set[str],
        on_change: Callable[[EntitySnapshot], Awaitable[None]],
    ) -> None:
        """Subscribe to state_changed events and invoke callback for tracked entities."""
        async with websockets.connect(self.ws_url) as ws:
            hello = json.loads(await ws.recv())
            if hello.get("type") != "auth_required":
                raise RuntimeError(f"Unexpected WS greeting: {hello}")

            await ws.send(json.dumps({"type": "auth", "access_token": self.token}))
            auth_res = json.loads(await ws.recv())
            if auth_res.get("type") != "auth_ok":
                raise RuntimeError(f"WS auth failed: {auth_res}")

            sub_id = self._msg_id
            self._msg_id += 1
            await ws.send(
                json.dumps(
                    {
                        "id": sub_id,
                        "type": "subscribe_events",
                        "event_type": "state_changed",
                    }
                )
            )

            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("type") != "event":
                    continue
                data = msg.get("event", {}).get("data", {})
                eid = data.get("entity_id")
                if eid not in tracked_ids:
                    continue
                new_state = data.get("new_state")
                if not new_state:
                    continue
                snap = EntitySnapshot(
                    entity_id=eid,
                    state=str(new_state["state"]),
                    attributes=dict(new_state.get("attributes", {})),
                    last_changed=_parse_iso(new_state.get("last_changed")),
                )
                await on_change(snap)
