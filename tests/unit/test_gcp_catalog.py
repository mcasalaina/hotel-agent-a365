"""Offline tests for the Knowledge Catalog (Dataplex) glossary, aspects and entry links."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gcp" / "catalog"))

import apply_catalog as cat  # noqa: E402

CFG = cat.semantic.load_config(ROOT / "gcp" / "config.example.json")
SPEC = cat.load_json(cat.GLOSSARY_FILE)
LINKS = cat.load_json(cat.LINKS_FILE)["links"]
ASPECTS = cat.load_json(cat.ASPECTS_FILE)["aspects"]
ID = re.compile(r"^[a-z][a-z0-9-]{0,62}$")


def test_glossary_ids_valid_and_categories_exist():
    cats = {c["id"] for c in SPEC["categories"]}
    terms = [t["id"] for t in SPEC["terms"]]
    assert len(terms) == len(set(terms))
    for tid in [SPEC["glossary"]["id"], *cats, *terms]:
        assert ID.match(tid), tid
    assert all(t["category"] in cats for t in SPEC["terms"])
    for acronym in ("occ", "adr", "revpar", "alos"):
        assert acronym in terms
    assert sum(t["category"] == "entities" for t in SPEC["terms"]) == 10


def test_links_and_related_terms_reference_known_terms_within_limit():
    terms = {t["id"] for t in SPEC["terms"]}
    assert all(link["term"] in terms for link in LINKS)
    assert all(a in terms and b in terms for a, b in SPEC["related_terms"])
    for table, linked in cat.terms_per_table(LINKS).items():
        assert len(linked) <= cat.MAX_TERMS_PER_TABLE, table


def test_aspect_values_match_templates():
    templates = {p.stem: cat.load_json(p) for p in cat.ASPECT_TYPES_DIR.glob("*.json")}
    for a in ASPECTS:
        fields = {f["name"]: f for f in templates[a["aspect_type"]]["recordFields"]}
        for key, value in a["data"].items():
            field = fields[key]
            if field["type"] == "enum":
                assert value in {e["name"] for e in field["enumValues"]}
            if field["type"] == "bool":
                assert isinstance(value, bool)
        required = {n for n, f in fields.items() if f.get("constraints", {}).get("required")}
        assert required <= set(a["data"])


def test_definition_link_request_shape():
    url, body = cat.definition_link_requests(CFG, SPEC, [{"term": "source-currency", "dataset": "guest_services",
                                                          "table": "folios", "column": "currency"}], "123")[0]
    assert url.startswith(f"{cat.DATAPLEX}/projects/123/locations/us-east4/entryGroups/@bigquery/entryLinks?entryLinkId=")
    src, tgt = body["entryReferences"]
    assert src == {"name": "projects/123/locations/us-east4/entryGroups/@bigquery/entries/bigquery.googleapis.com/"
                           "projects/your-gcp-project-id/datasets/hotel_guest_services/tables/folios",
                   "type": "SOURCE", "path": "Schema.currency"}
    assert tgt["type"] == "TARGET" and tgt["name"].endswith("/glossaries/hotel-glossary/terms/source-currency")
    assert body["entryLinkType"].endswith("/entryLinkTypes/definition")


def test_link_ids_are_valid_and_unique():
    ids = [u.split("entryLinkId=")[1] for u, _ in cat.definition_link_requests(CFG, SPEC, LINKS, "1")]
    assert len(ids) == len(set(ids))
    assert all(ID.match(i) for i in ids)
    assert len(cat.link_id("x" * 100)) <= 63


def test_glossary_commands_parent_terms_to_categories():
    cmds = cat.glossary_commands(CFG, SPEC, validate_only=False)
    assert len(cmds) == 1 + len(SPEC["categories"]) + len(SPEC["terms"])
    occ = next(c for c in cmds if c[4:5] == ["create"] and "occ" in c)
    assert "--parent=projects/your-gcp-project-id/locations/global/glossaries/hotel-glossary/categories/measures" in occ
    assert all(c[-1] == "--quiet" for c in cmds)
    assert "--validate-only" in cat.glossary_commands(CFG, SPEC, validate_only=True)[0]


def test_aspect_files_group_by_entry_with_column_paths(tmp_path):
    grouped = cat.aspect_files(CFG, ASPECTS)
    guests = grouped[("hotel_guest_services", "guests")]
    assert "your-gcp-project-id.global.hotel-pii@Schema.email" in guests
    assert "your-gcp-project-id.global.hotel-pii" in guests
    cmds = cat.aspect_commands(CFG, ASPECTS, tmp_path)
    assert len(cmds) == len(grouped)
    assert all("--entry-group=@bigquery" in c for c in cmds)


def test_description_statements_escape_and_skip_unknown():
    desc = {"tables": {"guests": 'Guest "profile"'}, "columns": {"guest_id": "Guest key"}}
    stmts = cat.description_statements(CFG, desc, {("ds", "guests"): ["guest_id", "x"], ("ds", "nope"): ["a"]})
    assert stmts[0].endswith('description = "Guest \\"profile\\"")')
    assert "ALTER COLUMN guest_id" in stmts[1] and "ALTER COLUMN x" not in stmts[1]
    assert len(stmts) == 2
