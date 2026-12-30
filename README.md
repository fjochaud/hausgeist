# Hausgeist

An ontological RDF/OWL/SHACL reasoner and pure hardware effector packaged as a Home Assistant App (Add-on).

## Architecture

1. **Static Ontology (`ontology.ttl`)**: Declares physical topology (rooms, facades, thermal zones, covers, precedence rules).
2. **Dynamic Fact Stream (ABox)**: Subscribes to Home Assistant `state_changed` events via WebSocket and updates an in-memory RDF graph.
3. **Reasoner (`reasoner.py`)**:
   - Runs declarative SPARQL `CONSTRUCT` inference rules to derive active situations (`HeatwaveShading`, `MonitorGlare`, `MovieMode`, etc.).
   - Arbitrates competing intentions per actuator using declared `hg:precedence` ranks.
   - Validates structural invariants with SHACL (`shapes.ttl`) before emitting any command.
4. **Pure Effector (`effector.py`)**: Publishes inferred states back to Home Assistant (`sensor.hausgeist_*`) and dispatches hardware service calls only when `actual != desired`.

## Installation

1. Push this repository to GitHub (update `url` in `repository.yaml`).
2. In Home Assistant: **Settings → Apps → App Store → ⋮ → Repositories**, add your repository URL.
3. Install **Hausgeist**, keep `dry_run: true` initially to inspect logs, then set `dry_run: false` when ready.
