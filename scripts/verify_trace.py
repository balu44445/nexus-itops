"""Verify an exported NEXUS trace or a current demo report without contacting any service."""

import argparse
import json

from common import ROOT  # noqa: F401 -- source-tree import bootstrap

from nexus.trace import check_trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="Exported trace JSON or current demo report")
    args = parser.parse_args()
    try:
        with open(args.path) as file:
            data = json.load(file)
        if isinstance(data, dict) and "audit" in data and "incident" in data:
            data = {
                "schema": "nexus.trace.v1",
                "incident": data["incident"],
                "events": data["audit"],
            }
        result = check_trace(data)
    except (OSError, ValueError, TypeError):
        result = {"valid": False, "violations": [{"code": "invalid_input_file"}]}
    print(json.dumps(result, indent=2))
    if not result["valid"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
