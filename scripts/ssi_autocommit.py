"""Why the first stress run saw an I3 violation under SERIALIZABLE.

    DATABASE_URL=postgres://localhost/bountyboard python scripts/ssi_autocommit.py

Django's isolation_level option applies to transactions, not to statements in autocommit, and
hide_bounty saves in autocommit. Writes docs/report/data/ssi_autocommit.json.
"""
import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.harness import common  # noqa: E402

OUT = common.ROOT / "docs" / "report" / "data" / "ssi_autocommit.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=OUT)
    out = parser.parse_args().out
    common.require_postgres()
    with tempfile.TemporaryDirectory() as work:
        tree = Path(work) / "tree"
        common.copy_tree(tree, "ser_nolocks")
        result = subprocess.run(
            [sys.executable, "scripts/harness/ssi_child.py"], cwd=tree, env=common.child_env("ser_nolocks"),
            capture_output=True, text=True, timeout=600,
        )
    if result.returncode:
        sys.exit(result.stderr[-4000:])
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **common.git_state(), "machine": common.machine(), "config": "ser_nolocks",
        **json.loads(result.stdout.strip().splitlines()[-1]),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n")
    for variant in report["variants"]:
        actors = {name: (a["status"], a["attempts"]) for name, a in variant["actors"].items()}
        print(f"{variant['variant']:<24} {actors} violations={variant['violations']}")


if __name__ == "__main__":
    main()
