"""Hausgeist App entrypoint: loads options, syncs HA ABox, reasons, and dispatches."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from hausgeist.effector import apply_actions
from hausgeist.ha_client import HomeAssistantClient
from hausgeist.ontology import EntitySnapshot, KnowledgeBase
from hausgeist.reasoner import load_rules, reason

logger = logging.getLogger("hausgeist")


def load_options(path: Path = Path("/data/options.json")) -> dict[str, Any]:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {
        "config_dir": "/homeassistant/hausgeist",
        "reconcile_interval_seconds": 60,
        "dry_run": True,
        "log_level": "info",
    }


async def run_loop() -> None:
    opts = load_options()
    level_name = str(opts.get("log_level", "info")).upper()
    logging.basicConfig(
        level=getattr(logging, level_name, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    config_dir = Path(opts["config_dir"])
    ontology_path = config_dir / "ontology.ttl"
    shapes_path = config_dir / "shapes.ttl"
    rules_dir = config_dir / "rules"
    dry_run = bool(opts.get("dry_run", True))
    interval = int(opts.get("reconcile_interval_seconds", 60))

    logger.info("Starting Hausgeist (config_dir=%s, dry_run=%s)", config_dir, dry_run)
    kb = KnowledgeBase(ontology_path=ontology_path, shapes_path=shapes_path)
    rules = load_rules(rules_dir)
    logger.info("Loaded %d tracked entities and %d SPARQL rules", len(kb.tracked_entity_ids), len(rules))

    async with HomeAssistantClient() as ha:
        states = await ha.fetch_states(kb.tracked_entity_ids)
        lock = asyncio.Lock()

        async def reconcile() -> None:
            async with lock:
                now = datetime.now().astimezone()
                live = kb.build_live_graph(states, now=now)
                res = reason(kb, live, rules)
                await apply_actions(ha, res, dry_run=dry_run)

        async def on_state_change(snap: EntitySnapshot) -> None:
            states[snap.entity_id] = snap
            await reconcile()

        # Initial reconciliation on startup
        await reconcile()

        async def periodic_tick() -> None:
            while True:
                await asyncio.sleep(interval)
                await reconcile()

        await asyncio.gather(
            ha.listen_state_changes(kb.tracked_entity_ids, on_state_change),
            periodic_tick(),
        )


def main() -> None:
    asyncio.run(run_loop())


if __name__ == "__main__":
    main()
