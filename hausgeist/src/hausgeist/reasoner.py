"""SPARQL CONSTRUCT inference, SHACL validation, and precedence arbitration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyshacl import validate as shacl_validate
from rdflib import Graph

from hausgeist.ontology import HG, KnowledgeBase


@dataclass
class DesiredAction:
    """Resolved target state for a single Home Assistant actuator."""

    subject_uri: str
    entity_id: str
    situation: str
    precedence: int
    target_position: int | None
    disengaged: bool
    current_position: int | None


@dataclass
class ReasoningResult:
    """Full output of one reasoning cycle."""

    actions: list[DesiredAction]
    shacl_conforms: bool
    shacl_report: str
    inferred_triples: int


def load_rules(rules_dir: Path) -> list[tuple[str, str]]:
    """Load all *.sparql CONSTRUCT rule files sorted by filename."""
    if not rules_dir.exists():
        return []
    rules: list[tuple[str, str]] = []
    for path in sorted(rules_dir.glob("*.sparql")):
        rules.append((path.name, path.read_text(encoding="utf-8")))
    return rules


def reason(
    kb: KnowledgeBase,
    live_graph: Graph,
    rules: list[tuple[str, str]],
) -> ReasoningResult:
    """Materialize inferences, validate SHACL constraints, and arbitrate intentions."""
    inferred = Graph()
    for _name, query_text in rules:
        res = live_graph.query(query_text)
        for triple in res.graph:
            inferred.add(triple)

    for triple in inferred:
        live_graph.add(triple)

    shacl_conforms = True
    shacl_report = ""
    if kb.shapes_graph is not None and len(kb.shapes_graph) > 0:
        conforms, _results_graph, results_text = shacl_validate(
            data_graph=live_graph,
            shacl_graph=kb.shapes_graph,
            inference="none",
            abort_on_first=False,
        )
        shacl_conforms = bool(conforms)
        shacl_report = results_text

    # Arbitrate competing intentions per actuator
    candidates: dict[str, list[tuple[int, str, int | None, bool, str, int | None]]] = {}
    arbitration_query = """
    PREFIX hg: <http://hausgeist.local/ns#>
    SELECT ?actuator ?entityId ?situation ?precedence ?targetPos ?disengaged ?currentPos
    WHERE {
      ?actuator hg:entityId ?entityId ;
                hg:hasIntention ?intent .
      ?intent hg:situation ?situation ;
              hg:precedence ?precedence .
      OPTIONAL { ?intent hg:targetPosition ?targetPos . }
      OPTIONAL { ?intent hg:disengaged ?disengaged . }
      OPTIONAL { ?actuator hg:attr_current_position ?currentPos . }
    }
    """
    for row in live_graph.query(arbitration_query):
        entity_id = str(row.entityId)
        precedence = int(row.precedence)
        situation = str(row.situation)
        target_pos = int(float(row.targetPos)) if row.targetPos is not None else None
        disengaged = bool(row.disengaged) if row.disengaged is not None else False
        current_pos = int(float(row.currentPos)) if row.currentPos is not None else None

        candidates.setdefault(entity_id, []).append(
            (precedence, situation, target_pos, disengaged, str(row.actuator), current_pos)
        )

    actions: list[DesiredAction] = []
    for entity_id, opts in sorted(candidates.items()):
        # Highest precedence wins; deterministic tie-break on situation name
        opts.sort(key=lambda x: (x[0], x[1]), reverse=True)
        prec, sit, tgt, dis, subj_uri, cur = opts[0]
        actions.append(
            DesiredAction(
                subject_uri=subj_uri,
                entity_id=entity_id,
                situation=sit,
                precedence=prec,
                target_position=tgt,
                disengaged=dis,
                current_position=cur,
            )
        )

    return ReasoningResult(
        actions=actions,
        shacl_conforms=shacl_conforms,
        shacl_report=shacl_report,
        inferred_triples=len(inferred),
    )
