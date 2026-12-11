"""Run from backend: python tools/check_api_contract.py [--write | --against FILE]."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bond_agent.api_contract import compatibility_errors
from mobile_api import app

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / "api/openapi-v1.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Export schema; never use to erase a v1 breaking change")
    parser.add_argument("--against", type=Path, default=CONTRACT, help="Historical/base-branch contract to protect")
    args = parser.parse_args()
    current = app.openapi()
    if args.write:
        CONTRACT.write_text(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        print(f"Exported {CONTRACT}")
        return
    errors = compatibility_errors(json.loads(args.against.read_text()), current)
    if errors:
        print("v1 compatibility broken:\n" + "\n".join(errors), file=sys.stderr)
        sys.exit(1)
    if json.loads(CONTRACT.read_text()) != current:
        sys.exit("api/openapi-v1.json is stale. Export additive changes with --write, then rerun checks.")
    count = sum(len(set(item) & {"get", "put", "post", "delete", "patch"}) for item in current["paths"].values())
    print(f"v1 contract compatible: {count} operations; requests, responses, auth, SSE")


if __name__ == "__main__":
    main()
