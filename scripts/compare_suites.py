"""Compare suites generated from the same specification, to measure run-to-run variation.

For each suite: test count, tests per type, operations covered. For each pair of suites:
how many tests are the same. Two keys are used:

- strict: method, path, type, role, expected status, parameters, body and checks;
- loose: method, path, type, role and expected status.

Run from the repository root:

    python scripts/compare_suites.py SUITE_ID SUITE_ID [SUITE_ID ...] [--app nexstock]
"""

import argparse
import json
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

TYPES = [
    "happy_path",
    "schema_validation",
    "authentication",
    "authorization",
    "boundary_value",
    "fuzz",
    "stateful_workflow",
]


def requests(test):
    """The requests of a test: the test itself, or its workflow steps."""
    return test.get("steps") or [test]


def strict_key(test):
    parts = [
        (
            r.get("method"),
            r.get("path"),
            r.get("role"),
            r.get("expected_status"),
            json.dumps(r.get("path_params") or {}, sort_keys=True),
            json.dumps(r.get("query_params") or {}, sort_keys=True),
            json.dumps(r.get("body"), sort_keys=True),
            json.dumps(r.get("checks") or [], sort_keys=True),
        )
        for r in requests(test)
    ]
    return (test["type"], tuple(parts))


def loose_key(test):
    parts = [
        (r.get("method"), r.get("path"), r.get("role"), r.get("expected_status"))
        for r in requests(test)
    ]
    return (test["type"], tuple(parts))


def operations(test):
    return {f"{r.get('method')} {r.get('path')}" for r in requests(test)}


def load(app, suite_id):
    folder = Path("suites") / app / suite_id
    meta = json.loads((folder / "suite.json").read_text(encoding="utf-8"))
    tests = json.loads((folder / "tests.json").read_text(encoding="utf-8"))
    tests = tests if isinstance(tests, list) else tests["tests"]
    return meta, tests


def overlap(a, b):
    """Shared items and Jaccard index of two multisets."""
    shared = sum((a & b).values())
    union = sum((a | b).values())
    return shared, (shared / union if union else 1.0)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("suites", nargs="+", help="Suite IDs to compare.")
    parser.add_argument("--app", default="nexstock")
    parser.add_argument("--json", help="Also save the comparison to this file.")
    args = parser.parse_args()

    data = {s: load(args.app, s) for s in args.suites}
    out = {"suites": {}, "pairs": []}
    for sid, (meta, tests) in data.items():
        ops = set().union(*(operations(t) for t in tests)) if tests else set()
        out["suites"][sid] = {
            "tests": len(tests),
            "excluded": meta["counts"].get("excluded", 0),
            "by_type": {t: sum(x["type"] == t for x in tests) for t in TYPES},
            "operations": len(ops),
            "operation_list": sorted(ops),
            "ai_usage": meta.get("ai_usage"),
            "generation_seconds": meta.get("generation_seconds"),
        }

    keys = {
        sid: {
            "strict": Counter(strict_key(t) for t in tests),
            "loose": Counter(loose_key(t) for t in tests),
        }
        for sid, (_, tests) in data.items()
    }
    for a, b in combinations(args.suites, 2):
        row = {"a": a, "b": b}
        for kind in ("strict", "loose"):
            shared, jac = overlap(keys[a][kind], keys[b][kind])
            row[kind] = {"shared": shared, "jaccard": round(jac, 3)}
        out["pairs"].append(row)
    for kind in ("strict", "loose"):
        common = keys[args.suites[0]][kind]
        for sid in args.suites[1:]:
            common = common & keys[sid][kind]
        out[f"in_all_{kind}"] = sum(common.values())
    all_ops = [set(out["suites"][s]["operation_list"]) for s in args.suites]
    out["operations_in_all"] = len(set.intersection(*all_ops))
    out["operations_in_any"] = len(set.union(*all_ops))

    print("SUITE            TESTS  OPS  " + "  ".join(t[:6].upper() for t in TYPES) + "  COST")
    for sid, s in out["suites"].items():
        cost = (s["ai_usage"] or {}).get("cost_usd")
        types = "  ".join(f"{s['by_type'][t]:>6}" for t in TYPES)
        print(f"{sid:<16} {s['tests']:>5}  {s['operations']:>3}  {types}  {cost}")
    print()
    for p in out["pairs"]:
        print(
            f"{p['a']} vs {p['b']}: strict {p['strict']['shared']} shared "
            f"(Jaccard {p['strict']['jaccard']}), loose {p['loose']['shared']} shared "
            f"(Jaccard {p['loose']['jaccard']})"
        )
    print(
        f"\nTests in every suite: strict {out['in_all_strict']}, loose {out['in_all_loose']}"
        f"\nOperations covered by every suite: {out['operations_in_all']} "
        f"(by any suite: {out['operations_in_any']})"
    )
    if args.json:
        Path(args.json).write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"Saved to {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
