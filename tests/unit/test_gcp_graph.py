"""Offline tests for the GCP property graph DDL and traversal queries."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "graph"))
sys.path.insert(0, str(ROOT / "gcp" / "semantic"))

import graph  # noqa: E402
import semantic  # noqa: E402

VALUES = semantic.template_values(semantic.load_config(ROOT / "gcp" / "config.example.json"))
ONTOLOGY = ROOT / "fabric" / "ontology"


def ontology_names(kind: str) -> set[str]:
    names = set()
    for path in ONTOLOGY.rglob("definition.json"):
        if f"/{kind}/" in str(path):
            names.add(json.loads(path.read_text())["name"])
    return names


def test_ddl_declares_every_node_and_edge():
    ddl = graph.ddl(VALUES)
    assert "{{" not in ddl
    assert "PROPERTY GRAPH `your-gcp-project-id.hotel_semantic.hotel_graph`" in ddl
    for label, (_, table, key, _) in graph.NODES.items():
        assert re.search(rf"\.{table}`\s+AS\s+{label}\s+KEY\s*\({key}\)", ddl), label
        assert f"LABEL {label}" in ddl
    for label, (_, _, src, fk, dst, col) in graph.EDGES.items():
        assert re.search(rf"AS\s+{label}\b", ddl), label
        assert f"SOURCE KEY ({fk}) REFERENCES {src}" in ddl
        assert f"DESTINATION KEY ({col}) REFERENCES {dst}" in ddl


def test_graph_matches_fabric_ontology():
    entities = ontology_names("EntityTypes")
    relationships = ontology_names("RelationshipTypes")
    assert set(graph.NODES) == entities
    assert set(graph.EDGES) == relationships
    assert len(graph.NODES) == 10 and len(graph.EDGES) == 8


def test_guest_email_not_exposed_in_graph():
    guest = graph.ddl(VALUES).split("AS Guest", 1)[1].split("AS Reservation", 1)[0]
    assert "email" not in guest


def test_every_gql_query_has_plain_sql_check():
    pairs = graph.query_pairs(VALUES)
    assert len(pairs) >= 4
    for name, gql, check in pairs:
        assert "hotel_graph" in gql and "MATCH" in gql, name
        assert "MATCH" not in check and "GRAPH" not in check.upper().replace("GRAPH_", ""), name


def test_count_sql_covers_all_elements():
    nodes, edges = graph.node_count_sql(VALUES), graph.edge_count_sql(VALUES)
    for label in graph.NODES:
        assert f"'{label}'" in nodes
    for label in graph.EDGES:
        assert f"'{label}'" in edges


def test_scrub_removes_project_id():
    cfg = {"project_id": "secret-proj"}
    assert "secret-proj" not in graph._scrub("Access denied on secret-proj.ds", cfg)
