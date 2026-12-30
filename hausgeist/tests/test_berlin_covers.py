"""Scenario tests for Hausgeist using the Berlin apartment ontology and rules."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

from hausgeist.effector import apply_actions
from hausgeist.ontology import EntitySnapshot, KnowledgeBase
from hausgeist.reasoner import load_rules, reason

BERLIN_CONFIG = Path("/Users/Florent/Documents/antigravity/homeAssistant.git/hausgeist")


class FakeHA:
    def __init__(self) -> None:
        self.published_states: dict[str, tuple[str, dict]] = {}
        self.service_calls: list[tuple[str, str, dict]] = []

    async def set_state(self, entity_id: str, state: str, attributes: dict) -> None:
        self.published_states[entity_id] = (state, attributes)

    async def call_service(self, domain: str, service: str, data: dict) -> None:
        self.service_calls.append((domain, service, data))


def _base_states() -> dict[str, EntitySnapshot]:
    return {
        "cover.velux_internal_cover_blinds": EntitySnapshot(
            "cover.velux_internal_cover_blinds", "open", {"current_position": 100}
        ),
        "cover.living_room_ceiling_blind": EntitySnapshot(
            "cover.living_room_ceiling_blind", "open", {"current_position": 100}
        ),
        "cover.velux_internal_cover_blinds_2": EntitySnapshot(
            "cover.velux_internal_cover_blinds_2", "open", {"current_position": 100}
        ),
        "sensor.openweathermap_temperature": EntitySnapshot(
            "sensor.openweathermap_temperature", "10.0", {}
        ),
        "sensor.northeast_windows_sun_exposure_percent": EntitySnapshot(
            "sensor.northeast_windows_sun_exposure_percent", "0.0", {}
        ),
        "sensor.southwest_windows_sun_exposure_percent": EntitySnapshot(
            "sensor.southwest_windows_sun_exposure_percent", "0.0", {}
        ),
        "sun.sun": EntitySnapshot("sun.sun", "above_horizon", {"elevation": 20.0}),
        "binary_sensor.workday_sensor": EntitySnapshot("binary_sensor.workday_sensor", "on", {}),
        "select.harmony_hub_activities": EntitySnapshot(
            "select.harmony_hub_activities", "power_off", {}
        ),
        "input_boolean.guest_homeexchange_mode": EntitySnapshot(
            "input_boolean.guest_homeexchange_mode", "off", {}
        ),
        "input_boolean.covers_override_living_room": EntitySnapshot(
            "input_boolean.covers_override_living_room", "off", {}
        ),
        "input_boolean.covers_override_tally_office": EntitySnapshot(
            "input_boolean.covers_override_tally_office", "off", {}
        ),
    }


def _run(states: dict[str, EntitySnapshot], hour: int, minute: int = 0):
    kb = KnowledgeBase(BERLIN_CONFIG / "ontology.ttl", BERLIN_CONFIG / "shapes.ttl")
    rules = load_rules(BERLIN_CONFIG / "rules")
    now = datetime(2026, 1, 15, hour, minute, tzinfo=timezone.utc)
    live = kb.build_live_graph(states, now=now)
    res = reason(kb, live, rules)
    assert res.shacl_conforms, res.shacl_report
    return {a.entity_id: a for a in res.actions}, res


def test_guest_mode_disengages_everything() -> None:
    states = _base_states()
    states["input_boolean.guest_homeexchange_mode"] = EntitySnapshot(
        "input_boolean.guest_homeexchange_mode", "on", {}
    )
    states["select.harmony_hub_activities"] = EntitySnapshot(
        "select.harmony_hub_activities", "Watch fire tv cube", {}
    )
    actions, res = _run(states, hour=14)
    for action in actions.values():
        assert action.situation == "guest_hold"
        assert action.disengaged is True

    ha = FakeHA()
    asyncio.run(apply_actions(ha, res, dry_run=False))
    assert ha.service_calls == []


def test_movie_end_at_night_stays_closed() -> None:
    states = _base_states()
    states["sun.sun"] = EntitySnapshot("sun.sun", "below_horizon", {"elevation": -15.0})
    states["sensor.openweathermap_temperature"] = EntitySnapshot(
        "sensor.openweathermap_temperature", "2.0", {}
    )
    # Movie ends at 23:00
    actions, _ = _run(states, hour=23)
    assert actions["cover.velux_internal_cover_blinds"].situation == "night_insulation"
    assert actions["cover.velux_internal_cover_blinds"].target_position == 0
    assert actions["cover.living_room_ceiling_blind"].target_position == 0


def test_workday_monitor_glare_in_tally_office_only() -> None:
    states = _base_states()
    states["sensor.openweathermap_temperature"] = EntitySnapshot(
        "sensor.openweathermap_temperature", "8.0", {}
    )
    states["sensor.northeast_windows_sun_exposure_percent"] = EntitySnapshot(
        "sensor.northeast_windows_sun_exposure_percent", "25.0", {}
    )
    states["sun.sun"] = EntitySnapshot("sun.sun", "above_horizon", {"elevation": 15.0})

    actions, _ = _run(states, hour=9, minute=30)
    assert actions["cover.velux_internal_cover_blinds_2"].situation == "monitor_glare"
    assert actions["cover.velux_internal_cover_blinds_2"].target_position == 50
    assert actions["cover.velux_internal_cover_blinds"].situation == "daytime_schedule"
    assert actions["cover.velux_internal_cover_blinds"].target_position == 100


def test_heatwave_shading_steps() -> None:
    states = _base_states()
    states["sensor.openweathermap_temperature"] = EntitySnapshot(
        "sensor.openweathermap_temperature", "27.5", {}
    )
    states["sensor.northeast_windows_sun_exposure_percent"] = EntitySnapshot(
        "sensor.northeast_windows_sun_exposure_percent", "35.0", {}
    )
    actions, _ = _run(states, hour=11)
    assert actions["cover.velux_internal_cover_blinds"].situation == "heatwave_full_shade"
    assert actions["cover.velux_internal_cover_blinds"].target_position == 0

    states["sensor.northeast_windows_sun_exposure_percent"] = EntitySnapshot(
        "sensor.northeast_windows_sun_exposure_percent", "18.0", {}
    )
    actions, _ = _run(states, hour=12)
    assert actions["cover.velux_internal_cover_blinds"].situation == "heatwave_diffuse_shade"
    assert actions["cover.velux_internal_cover_blinds"].target_position == 25


def test_effector_idempotency_skips_already_positioned_cover() -> None:
    states = _base_states()
    # Already at 0% at 23:00
    states["cover.velux_internal_cover_blinds"] = EntitySnapshot(
        "cover.velux_internal_cover_blinds", "closed", {"current_position": 0}
    )
    states["cover.living_room_ceiling_blind"] = EntitySnapshot(
        "cover.living_room_ceiling_blind", "open", {"current_position": 100}
    )
    states["cover.velux_internal_cover_blinds_2"] = EntitySnapshot(
        "cover.velux_internal_cover_blinds_2", "closed", {"current_position": 0}
    )
    _, res = _run(states, hour=23)
    ha = FakeHA()
    asyncio.run(apply_actions(ha, res, dry_run=False))
    # Only the ceiling blind (at 100%) should receive a service call
    assert len(ha.service_calls) == 1
    assert ha.service_calls[0][2]["entity_id"] == "cover.living_room_ceiling_blind"
    assert ha.service_calls[0][2]["position"] == 0
