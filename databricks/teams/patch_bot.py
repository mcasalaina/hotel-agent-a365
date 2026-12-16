"""Apply guest-facing changes to a checkout of the Databricks Teams bot sample.

The sample's license doesn't allow redistribution here, so deploy_teams_bot.sh clones it at a
pinned commit and this script edits the local copy:
- Keep the guest's original capitalization (the sample lowercases every message).
- Don't post tool calls and raw tool results as cards; they contain internal identifiers that the
  guest-facing rules forbid showing. Set SHOW_TOOL_CARDS=true to restore them for debugging.
"""

import sys
from pathlib import Path

path = Path(sys.argv[1]) / "dialogs" / "main_dialog.py"
text = path.read_text(encoding="utf-8")
replacements = {
    "input_text = step_context.context.activity.text.lower()":
        "input_text = step_context.context.activity.text.strip()",
    "                activity = MessageFactory.attachment(\n":
        "                if os.environ.get(\"SHOW_TOOL_CARDS\", \"\").lower() != \"true\":\n"
        "                    continue\n"
        "                activity = MessageFactory.attachment(\n",
}
for old, new in replacements.items():
    if text.count(old) != 1:
        raise SystemExit(f"Unexpected sample code; patch target not found once: {old!r}")
    text = text.replace(old, new)
if "\nimport os\n" not in text:
    text = "import os\n" + text
path.write_text(text, encoding="utf-8")
print("patched", path)
