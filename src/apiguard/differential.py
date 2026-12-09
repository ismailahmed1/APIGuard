"""Identify disagreements between API testing tools."""

import argparse
import json
from pathlib import Path


def compare_faults(evaluation):
    counts = {
        "both_detected": 0,
        "apiguard_only": 0,
        "schemathesis_only": 0,
        "neither_detected": 0,
    }

    disagreements = []

    for fault in evaluation["faults"]:
        a = fault["apiguard"]["detected"]
        s = fault["schemathesis"]["detected"]

        if a and s:
            category = "both_detected"
        elif a:
            category = "apiguard_only"
        elif s:
            category = "schemathesis_only"
        else:
            category = "neither_detected"

        counts[category] += 1

        if a != s:
            disagreements.append(
                {
                    "fault_id": fault["id"],
                    "category": fault["category"],
                    "operation": fault["operation"],
                    "apiguard_detected": a,
                    "schemathesis_detected": s,
                    "classification": category,
                    "requires_investigation": True,
                }
            )

    return {
        "suite_id": evaluation["suite_id"],
        "total_faults": len(evaluation["faults"]),
        "counts": counts,
        "disagreement_count": len(disagreements),
        "disagreements": disagreements,
    }


def main():
    parser = argparse.ArgumentParser(description="Compare APIGuard and Schemathesis findings.")
    parser.add_argument("input", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    evaluation = json.loads(args.input.read_text(encoding="utf-8"))
    report = compare_faults(evaluation)

    output = json.dumps(report, indent=2)
    print(output)

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
