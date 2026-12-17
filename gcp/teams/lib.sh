# Shared helpers for the gcp/teams and gcp/teams_relay scripts. Source, don't execute.
# Values come from gcp/config.json (gitignored); environment variables override them.

GCP_DIR=${GCP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
CONFIG=${CONFIG:-$GCP_DIR/config.json}

# config_get teams.tenant_id -> value, or empty when the file or key is missing.
config_get() {
  python3 - "$CONFIG" "$1" <<'PY' 2>/dev/null || true
import json, sys
value = json.load(open(sys.argv[1]))
for key in sys.argv[2].split("."):
    value = value.get(key) if isinstance(value, dict) else None
print("" if value is None else value)
PY
}

# config_set teams.bot_app_id VALUE -> writes the key into gcp/config.json if the file exists.
config_set() {
  [ -f "$CONFIG" ] || return 0
  python3 - "$CONFIG" "$1" "$2" <<'PY'
import json, sys
path, dotted, new = sys.argv[1:]
data = json.load(open(path))
node = data
*parents, leaf = dotted.split(".")
for key in parents:
    node = node.setdefault(key, {})
node[leaf] = new
with open(path, "w") as f:
    json.dump(data, f, indent=2)
    f.write("\n")
PY
}

