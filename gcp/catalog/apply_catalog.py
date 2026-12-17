#!/usr/bin/env python3
"""Apply Knowledge Catalog (Dataplex Universal Catalog) metadata for the hotel estate.

Steps (each runnable alone with --only, all idempotent where the API allows):
  aspect-types   create the hotel-pii and hotel-certified aspect types (global)
  glossary       create the business glossary, its categories and terms (global)
  related        link related terms (REST, entry link type 'related')
  links          definition links from terms to BigQuery tables/columns (REST)
  aspects        attach aspect values to BigQuery entries (gcloud entries update)
  descriptions   set BigQuery table and column descriptions from
                 fabric/data-agent/schema-descriptions.json (ALTER ... SET OPTIONS)

--plan prints every command/request without calling any API. --validate-only passes
--validate-only to the gcloud commands that support it. Results are written to
gcp/catalog/results/ with the project ID scrubbed.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Sequence

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "semantic"))
import semantic  # noqa: E402

GLOSSARY_FILE = HERE / "glossary.json"
ASPECT_TYPES_DIR = HERE / "aspect_types"
ASPECTS_FILE = HERE / "aspects.json"
LINKS_FILE = HERE / "entry_links.json"
DESCRIPTIONS_FILE = REPO / "fabric" / "data-agent" / "schema-descriptions.json"
RESULTS_DIR = HERE / "results"
BUILD_DIR = HERE / "build"

DATAPLEX = "https://dataplex.googleapis.com/v1"
LINK_TYPE = "projects/dataplex-types/locations/global/entryLinkTypes/{kind}"
MAX_TERMS_PER_TABLE = 10
STEPS = ("aspect-types", "glossary", "related", "links", "aspects", "descriptions")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


# ---------------------------------------------------------------- pure builders

def glossary_name(project: str, glossary: dict[str, Any]) -> str:
    return f"projects/{project}/locations/{glossary['location']}/glossaries/{glossary['id']}"


def term_entry_name(project_number: str, glossary: dict[str, Any], term_id: str) -> str:
    loc = glossary["location"]
    return (f"projects/{project_number}/locations/{loc}/entryGroups/@dataplex/entries/"
            f"projects/{project_number}/locations/{loc}/glossaries/{glossary['id']}/terms/{term_id}")


def bigquery_entry_id(project: str, dataset: str, table: str) -> str:
    return f"bigquery.googleapis.com/projects/{project}/datasets/{dataset}/tables/{table}"


def bigquery_entry_name(project_number: str, location: str, project: str, dataset: str,
                        table: str) -> str:
    return (f"projects/{project_number}/locations/{location}/entryGroups/@bigquery/entries/"
            + bigquery_entry_id(project, dataset, table))


def link_id(*parts: str) -> str:
    """Entry-link IDs: lowercase letters, digits and hyphens, max 63 chars, starting with a letter."""
    raw = "-".join(parts).lower()
    clean = "".join(c if c.isalnum() else "-" for c in raw)
    while "--" in clean:
        clean = clean.replace("--", "-")
    clean = clean.strip("-")
    if not clean[:1].isalpha():
        clean = "l-" + clean
    if len(clean) > 63:
        import hashlib
        clean = clean[:54].rstrip("-") + "-" + hashlib.sha1(raw.encode()).hexdigest()[:8]
    return clean


def gcloud(*args: str) -> list[str]:
    return ["gcloud", *args, "--quiet"]


def aspect_type_commands(cfg: dict[str, Any], validate_only: bool) -> list[list[str]]:
    cmds = []
    for path in sorted(ASPECT_TYPES_DIR.glob("*.json")):
        tpl = load_json(path)
        cmd = gcloud("dataplex", "aspect-types", "create", tpl["name"], "--location=global",
                     f"--project={cfg['project_id']}",
                     f"--metadata-template-file-name={path}",
                     f"--display-name={tpl['annotations']['displayName']}",
                     f"--description={tpl['annotations']['description']}")
        if validate_only:
            cmd.insert(-1, "--validate-only")
        cmds.append(cmd)
    return cmds


def glossary_commands(cfg: dict[str, Any], spec: dict[str, Any],
                      validate_only: bool) -> list[list[str]]:
    project = cfg["project_id"]
    g = spec["glossary"]
    base = [f"--location={g['location']}", f"--project={project}"]
    create = gcloud("dataplex", "glossaries", "create", g["id"], *base,
                    f"--display-name={g['display_name']}", f"--description={g['description']}")
    if validate_only:
        create.insert(-1, "--validate-only")
        return [create]  # categories/terms have no --validate-only and need the glossary
    cmds = [create]
    gname = glossary_name(project, g)
    for cat in spec["categories"]:
        cmds.append(gcloud("dataplex", "glossaries", "categories", "create", cat["id"],
                           f"--glossary={g['id']}", *base, f"--parent={gname}",
                           f"--display-name={cat['display_name']}",
                           f"--description={cat['description']}"))
    for term in spec["terms"]:
        cmds.append(gcloud("dataplex", "glossaries", "terms", "create", term["id"],
                           f"--glossary={g['id']}", *base,
                           f"--parent={gname}/categories/{term['category']}",
                           f"--display-name={term['display_name']}",
                           f"--description={term['description']}"))
    return cmds


def related_requests(cfg: dict[str, Any], spec: dict[str, Any],
                     project_number: str) -> list[tuple[str, dict[str, Any]]]:
    g = spec["glossary"]
    reqs = []
    for a, b in spec.get("related_terms", []):
        url = (f"{DATAPLEX}/projects/{cfg['project_id']}/locations/{g['location']}/entryGroups/"
               f"@dataplex/entryLinks?entryLinkId={link_id('rel', a, b)}")
        body = {"entryLinkType": LINK_TYPE.format(kind="related"),
                "entryReferences": [
                    {"name": term_entry_name(project_number, g, a), "type": "UNSPECIFIED"},
                    {"name": term_entry_name(project_number, g, b), "type": "UNSPECIFIED"}]}
        reqs.append((url, body))
    return reqs


def definition_link_requests(cfg: dict[str, Any], spec: dict[str, Any], links: list[dict],
                             project_number: str) -> list[tuple[str, dict[str, Any]]]:
    g = spec["glossary"]
    loc = cfg["bigquery_location"]
    reqs = []
    for link in links:
        dataset = cfg["datasets"][link["dataset"]]
        source: dict[str, Any] = {
            "name": bigquery_entry_name(project_number, loc, cfg["project_id"], dataset,
                                        link["table"]),
            "type": "SOURCE"}
        if link.get("column"):
            source["path"] = f"Schema.{link['column']}"
        url = (f"{DATAPLEX}/projects/{project_number}/locations/{loc}/entryGroups/@bigquery/"
               f"entryLinks?entryLinkId="
               f"{link_id('def', link['term'], link['table'], link.get('column', ''))}")
        body = {"entryLinkType": LINK_TYPE.format(kind="definition"),
                "entryReferences": [source,
                                    {"name": term_entry_name(project_number, g, link["term"]),
                                     "type": "TARGET"}]}
        reqs.append((url, body))
    return reqs


def terms_per_table(links: list[dict]) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for link in links:
        out.setdefault(f"{link['dataset']}.{link['table']}", set()).add(link["term"])
    return out


def aspect_files(cfg: dict[str, Any], aspects: list[dict]) -> dict[tuple[str, str], dict]:
    """Group aspect values per BigQuery entry into gcloud --update-aspects maps."""
    grouped: dict[tuple[str, str], dict] = {}
    for a in aspects:
        dataset = cfg["datasets"][a["dataset"]]
        key = f"{cfg['project_id']}.global.{a['aspect_type']}"
        if a.get("column"):
            key += f"@Schema.{a['column']}"
        grouped.setdefault((dataset, a["table"]), {})[key] = {"data": a["data"]}
    return grouped


def aspect_commands(cfg: dict[str, Any], aspects: list[dict],
                    out_dir: Path = BUILD_DIR) -> list[list[str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cmds = []
    for (dataset, table), content in aspect_files(cfg, aspects).items():
        path = out_dir / f"aspects_{dataset}_{table}.json"
        path.write_text(json.dumps(content, indent=2) + "\n")
        cmds.append(gcloud("dataplex", "entries", "update",
                           bigquery_entry_id(cfg["project_id"], dataset, table),
                           "--entry-group=@bigquery", f"--location={cfg['bigquery_location']}",
                           f"--project={cfg['project_id']}", f"--update-aspects={path}"))
    return cmds


def _bq_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def description_statements(cfg: dict[str, Any], descriptions: dict[str, Any],
                           table_columns: dict[tuple[str, str], list[str]]) -> list[str]:
    """ALTER statements for each existing (dataset, table) with its columns."""
    stmts = []
    tables, columns = descriptions["tables"], descriptions["columns"]
    for (dataset, table), cols in sorted(table_columns.items()):
        if table not in tables:
            continue
        fq = f"`{cfg['project_id']}.{dataset}.{table}`"
        stmts.append(f"ALTER TABLE {fq} SET OPTIONS (description = {_bq_string(tables[table])})")
        alters = [f"ALTER COLUMN {c} SET OPTIONS (description = {_bq_string(columns[c])})"
                  for c in cols if c in columns]
        if alters:
            stmts.append(f"ALTER TABLE {fq}\n  " + ",\n  ".join(alters))
    return stmts


# ---------------------------------------------------------------- execution

Runner = Callable[[list[str]], subprocess.CompletedProcess]


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True, check=False)


def access_token() -> str:
    res = run(["gcloud", "auth", "print-access-token"])
    if res.returncode != 0:
        raise RuntimeError(res.stderr)
    return res.stdout.strip()


def project_number(cfg: dict[str, Any]) -> str:
    res = run(["gcloud", "projects", "describe", cfg["project_id"],
               "--format=value(projectNumber)", "--quiet"])
    if res.returncode != 0:
        raise RuntimeError(res.stderr)
    return res.stdout.strip()


def post(url: str, body: dict[str, Any], token: str, quota_project: str) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "x-goog-user-project": quota_project})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode()


class Recorder:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.entries: list[dict[str, Any]] = []

    def scrub(self, text: str) -> str:
        return text.replace(self.cfg["project_id"], "<project>")

    def add(self, step: str, target: str, ok: bool, detail: str) -> None:
        detail = self.scrub(detail.strip())
        self.entries.append({"step": step, "target": self.scrub(target), "ok": ok,
                             "detail": detail[-1500:]})
        print(f"[{step}] {'ok' if ok else 'ERROR'}: {self.scrub(target)}"
              + ("" if ok else f"\n    {detail[-600:]}"))

    def save(self, name: str) -> None:
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        (RESULTS_DIR / name).write_text(json.dumps(self.entries, indent=2) + "\n")


def _cmd_target(cmd: list[str]) -> str:
    return " ".join(cmd[1:5])


def run_commands(step: str, cmds: list[list[str]], rec: Recorder, plan: bool) -> None:
    for cmd in cmds:
        if plan:
            print(rec.scrub(" ".join(cmd)))
            continue
        res = run(cmd)
        already = "ALREADY_EXISTS" in res.stderr or "already exists" in res.stderr
        rec.add(step, _cmd_target(cmd), res.returncode == 0 or already,
                ("already exists: " if already else "") + (res.stderr or res.stdout))


def run_requests(step: str, reqs: list[tuple[str, dict]], rec: Recorder, plan: bool) -> None:
    if plan:
        for url, body in reqs:
            print(rec.scrub(f"POST {url}\n{json.dumps(body)}"))
        return
    token = access_token()
    for url, body in reqs:
        status, text = post(url, body, token, rec.cfg["project_id"])
        rec.add(step, url.split("entryLinkId=")[-1], status in (200, 409),
                f"HTTP {status} {text}")


def list_table_columns(cfg: dict[str, Any]) -> dict[tuple[str, str], list[str]]:
    out: dict[tuple[str, str], list[str]] = {}
    for key in ("operations", "guest_services"):
        ds = cfg["datasets"][key]
        sql = (f"SELECT table_name, column_name FROM `{cfg['project_id']}.{ds}`."
               "INFORMATION_SCHEMA.COLUMNS ORDER BY table_name, ordinal_position")
        for row in semantic.bq_query(cfg, sql):
            out.setdefault((ds, row["table_name"]), []).append(row["column_name"])
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=semantic.DEFAULT_CONFIG)
    parser.add_argument("--only", choices=STEPS, action="append",
                        help="run only these steps (repeatable); default all")
    parser.add_argument("--plan", action="store_true", help="print commands; call nothing")
    parser.add_argument("--validate-only", action="store_true",
                        help="pass --validate-only to gcloud create commands that support it")
    parser.add_argument("--tables", nargs="*",
                        help="descriptions step: limit to these table names")
    args = parser.parse_args(argv)
    cfg = semantic.load_config(args.config)
    steps = args.only or list(STEPS)
    spec = load_json(GLOSSARY_FILE)
    links = load_json(LINKS_FILE)["links"]
    rec = Recorder(cfg)
    pnum = "PROJECT_NUMBER" if args.plan else None

    def number() -> str:
        nonlocal pnum
        if pnum is None:
            pnum = project_number(cfg)
        return pnum

    if "aspect-types" in steps:
        run_commands("aspect-types", aspect_type_commands(cfg, args.validate_only), rec,
                     args.plan)
    if "glossary" in steps:
        run_commands("glossary", glossary_commands(cfg, spec, args.validate_only), rec,
                     args.plan)
    if "related" in steps and not args.validate_only:
        run_requests("related", related_requests(cfg, spec, number()), rec, args.plan)
    if "links" in steps and not args.validate_only:
        run_requests("links", definition_link_requests(cfg, spec, links, number()), rec,
                     args.plan)
    if "aspects" in steps and not args.validate_only:
        run_commands("aspects", aspect_commands(cfg, load_json(ASPECTS_FILE)["aspects"]), rec,
                     args.plan)
    if "descriptions" in steps and not args.validate_only and not args.plan:
        cols = list_table_columns(cfg)
        if args.tables:
            cols = {k: v for k, v in cols.items() if k[1] in args.tables}
        for stmt in description_statements(cfg, load_json(DESCRIPTIONS_FILE), cols):
            try:
                semantic.bq_query(cfg, stmt)
                rec.add("descriptions", stmt.split("`")[1], True, "")
            except RuntimeError as exc:
                rec.add("descriptions", stmt.split("`")[1], False, str(exc))
    if not args.plan:
        name = "apply" + ("" if not args.only else "_" + "_".join(steps))
        rec.save(name + ("_validate_only" if args.validate_only else "") + ".json")
    return 0 if all(e["ok"] for e in rec.entries) else 1


if __name__ == "__main__":
    sys.exit(main())
