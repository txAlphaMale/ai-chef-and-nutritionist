"""Run the lab-report parser on a local file, offline, and print what it found.

    cd backend && .venv/bin/python scripts/check_lab_report.py /path/to/report.pdf [--mask]

No network, no model, nothing saved, nothing leaves this machine. Use it
to see how a real portal export parses before importing it in the app.

--mask  also prints the report's text with every digit replaced by '#'.
        That output carries the LAYOUT (labels, columns, units) but none of
        the patient's numbers, so it is safe to paste into a bug report or a
        chat when a row fails to parse; the layout is what the parser needs.
"""

from __future__ import annotations

import os
import re
import sys
import tempfile

# The services import the secrets module, which wants a writable key
# location; this script never touches it.
_tmp = tempfile.mkdtemp(prefix="chef-labcheck-")
os.environ.setdefault("SECRETS_KEY_FILE", os.path.join(_tmp, "k"))
os.environ.setdefault("SECRETS_KEYRING_FILE", os.path.join(_tmp, "r"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_tmp}/t.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import lab_parse_service as lab
from app.services.health_service import extract_bloodwork_text


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    path = args[0]
    with open(path, "rb") as f:
        raw = f.read()
    text = extract_bloodwork_text(raw, os.path.basename(path), "application/pdf" if path.lower().endswith(".pdf") else "")
    if not text.strip():
        print("No text layer found: this looks like a scanned/image PDF. In the app it would be read by the vision model.")
        return 1
    results = lab.parse_lab_lines(text)
    d, dwarn = lab.find_report_date(text)
    entry = lab.build_entry(results, d.isoformat() if d else None, [*dwarn, *lab.report_notes(text)])
    print(f"Date: {entry['entry_date']}")
    print(f"Recognised {len(results)} result row(s); the app skips the AI when it finds 3 or more.\n")
    for r in results:
        shown = "-" if r.value is None and r.systolic is None else (f"{r.systolic}/{r.diastolic}" if r.key == "bp" else r.value)
        print(f"  {r.label!r:40} printed={r.raw_value!r:10} {r.unit_printed or '':8} -> {r.key}: {shown}")
    if entry["warnings"]:
        print("\nWarnings:")
        for w in entry["warnings"]:
            print("  -", w)
    if "--mask" in sys.argv:
        print("\n--- layout (digits masked) ---")
        print(re.sub(r"\d", "#", text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
