"""Knowledge graph loader and live HA ABox state projection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rdflib import BNode, Graph, Literal, Namespace, RDF, XSD

HG = Namespace("http://hausgeist.local/ns#")


@dataclass
class EntitySnapshot:
    """Point-in-time state of a Home Assistant entity."""

    entity_id: str
    state: str
    attributes: dict[str, Any]
    last_changed: datetime | None = None


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class KnowledgeBase:
    """Holds the static ontology (TBox + topology) and builds live ABox graphs."""

    def __init__(self, ontology_path: Path, shapes_path: Path | None = None) -> None:
        self.static_graph = Graph()
        self.static_graph.bind("hg", HG)
        self.static_graph.parse(str(ontology_path), format="turtle")

        self.shapes_graph: Graph | None = None
        if shapes_path and shapes_path.exists():
            self.shapes_graph = Graph()
            self.shapes_graph.parse(str(shapes_path), format="turtle")

        # Map entity_id -> list of subject URIs declared in the static ontology
        self.entity_map: dict[str, list[Any]] = {}
        for subj, _, obj in self.static_graph.triples((None, HG.entityId, None)):
            eid = str(obj)
            self.entity_map.setdefault(eid, []).append(subj)

    @property
    def tracked_entity_ids(self) -> set[str]:
        return set(self.entity_map.keys())

    def build_live_graph(
        self,
        states: dict[str, EntitySnapshot],
        now: datetime | None = None,
    ) -> Graph:
        """Clone the static graph and assert dynamic ABox triples for the current tick."""
        now = now or datetime.now(timezone.utc)
        g = Graph()
        for prefix, ns in self.static_graph.namespaces():
            g.bind(prefix, ns)
        for triple in self.static_graph:
            g.add(triple)

        # Assert current wall-clock time on hg:Clock
        clock = HG.Clock
        g.add((clock, RDF.type, HG.ClockType))
        g.add((clock, HG.hour, Literal(now.hour, datatype=XSD.integer)))
        g.add((clock, HG.minute, Literal(now.minute, datatype=XSD.integer)))
        g.add((clock, HG.minutesOfDay, Literal(now.hour * 60 + now.minute, datatype=XSD.integer)))

        # Assert dynamic entity states
        for entity_id, subjects in self.entity_map.items():
            snap = states.get(entity_id)
            if snap is None:
                continue

            is_unavailable = snap.state in ("unavailable", "unknown", "")
            num_val = _to_float(snap.state)
            stable_sec = (
                max(0, int((now - snap.last_changed).total_seconds()))
                if snap.last_changed is not None
                else 0
            )

            for subj in subjects:
                g.add((subj, HG.state, Literal(snap.state, datatype=XSD.string)))
                g.add((subj, HG.available, Literal(not is_unavailable, datatype=XSD.boolean)))
                g.add((subj, HG.stableSeconds, Literal(stable_sec, datatype=XSD.integer)))

                if snap.state in ("on", "off"):
                    g.add((subj, HG.isActive, Literal(snap.state == "on", datatype=XSD.boolean)))

                if num_val is not None:
                    g.add((subj, HG.numericValue, Literal(num_val, datatype=XSD.double)))

                # Project selected numeric/boolean/string attributes cleanly
                for attr_key, attr_val in snap.attributes.items():
                    safe_key = "".join(c if c.isalnum() or c == "_" else "_" for c in attr_key)
                    pred = HG[f"attr_{safe_key}"]
                    if isinstance(attr_val, bool):
                        g.add((subj, pred, Literal(attr_val, datatype=XSD.boolean)))
                    elif isinstance(attr_val, (int, float)):
                        g.add((subj, pred, Literal(float(attr_val), datatype=XSD.double)))
                    elif isinstance(attr_val, str):
                        g.add((subj, pred, Literal(attr_val, datatype=XSD.string)))

        return g
