"""Pure hardware effector: dispatches only when actual != desired."""

from __future__ import annotations

import logging
from typing import Protocol

from hausgeist.reasoner import DesiredAction, ReasoningResult

logger = logging.getLogger(__name__)


class HAConnection(Protocol):
    """Minimal interface needed by the effector (easy to mock in tests)."""

    async def set_state(
        self, entity_id: str, state: str, attributes: dict[str, object]
    ) -> None: ...

    async def call_service(
        self, domain: str, service: str, data: dict[str, object]
    ) -> None: ...


def _objective_entity_id(actuator_entity_id: str) -> str:
    slug = actuator_entity_id.replace(".", "_")
    return f"sensor.hausgeist_{slug}_objective"


async def apply_actions(
    ha: HAConnection,
    result: ReasoningResult,
    *,
    dry_run: bool = True,
    position_tolerance: int = 2,
) -> list[str]:
    """Publish inferred objectives to HA and dispatch cover commands when needed."""
    dispatched: list[str] = []

    if not result.shacl_conforms:
        logger.error("SHACL validation failed; blocking all actuation:\n%s", result.shacl_report)
        return dispatched

    for action in result.actions:
        obj_entity = _objective_entity_id(action.entity_id)
        await ha.set_state(
            obj_entity,
            action.situation,
            {
                "actuator": action.entity_id,
                "precedence": action.precedence,
                "target_position": action.target_position,
                "disengaged": action.disengaged,
                "dry_run": dry_run,
            },
        )

        if action.disengaged or action.target_position is None:
            logger.debug(
                "%s disengaged (%s); skipping hardware call",
                action.entity_id,
                action.situation,
            )
            continue

        if (
            action.current_position is not None
            and abs(action.current_position - action.target_position) <= position_tolerance
        ):
            logger.debug(
                "%s already at %s%% (target %s%%, situation=%s)",
                action.entity_id,
                action.current_position,
                action.target_position,
                action.situation,
            )
            continue

        domain = action.entity_id.split(".", 1)[0]
        if domain == "cover":
            msg = (
                f"{'[DRY-RUN] ' if dry_run else ''}cover.set_cover_position "
                f"{action.entity_id} -> {action.target_position}% (reason={action.situation})"
            )
            logger.info(msg)
            dispatched.append(msg)
            if not dry_run:
                await ha.call_service(
                    "cover",
                    "set_cover_position",
                    {
                        "entity_id": action.entity_id,
                        "position": action.target_position,
                    },
                )

    return dispatched
