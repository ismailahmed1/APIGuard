"""Verify completed evidence and export machine-readable experiment results."""

import collections
import csv
import json

from evaluate_mutations import INPUT, OUT, ROOT, classify, outcomes, save, sha


def main():
    baseline = json.loads((OUT / "baseline.json").read_text())
    before = outcomes(baseline[0])
    assert before == outcomes(baseline[1]) and len(before) == 171
    passing = {ident for ident, outcome in before.items() if outcome == "passed"}
    assert len(passing) == 152
    identity = json.loads((OUT / "identity.json").read_text())
    for name, digest in identity["suite_hashes"].items():
        assert sha((ROOT / "suites/nexstock/20261128-020639" / name).read_bytes()) == digest
    assert sha((ROOT / "NexStock_mutants.zip").read_bytes()) == identity["zip_sha256"]
    controls = list(OUT.glob("control-*.json"))
    assert len(controls) == 8
    assert all(outcomes(json.loads(path.read_text())) == before for path in controls)
    manifest = list(csv.DictReader((INPUT / "manifest.csv").open()))
    assert len(list((OUT / "mutants").glob("*.json"))) == len(manifest) == 362
    exported = []
    for row in manifest:
        record = json.loads((OUT / "mutants" / (row["mutant"] + ".json")).read_text())
        assert all(record[key] == value for key, value in row.items())
        assert record["original_verified_between_attempts"]
        if all(record["startup"]):
            assert len(record["attempts"]) == len(record["source_evidence"]) == 2
            assert classify(record["attempts"], passing) == (
                record["status"],
                record["detected_test_ids"],
            )
            for evidence in record["source_evidence"]:
                assert evidence["changed_file_sha256"] == row["mutated_file_sha256"]
                assert evidence["all_other_sources_original"]
                assert "uvicorn" in evidence["process"]
        elif not any(record["startup"]):
            assert record["status"] == "startup_failure"
        else:
            assert record["status"] == "inconclusive"
        for attempt in record["attempts"]:
            if "error" not in attempt:
                assert set(outcomes(attempt)) == set(before)
                assert len(attempt["results"]) == len(before)
                assert not attempt["summary"]["ai_model_used"]
                assert attempt["summary"]["suite_id"] == "20261128-020639"
        compact = {k: v for k, v in record.items() if k != "attempts"}
        compact["attempts"] = [
            {k: v for k, v in attempt.items() if k != "results"}
            | {"test_outcomes": outcomes(attempt)}
            for attempt in record["attempts"]
        ]
        exported.append(compact)
    restored = json.loads((OUT / "restoration.json").read_text())
    assert outcomes(restored) == before
    counts = collections.Counter(r["status"] for r in exported)
    denominator = counts["detected"] + counts["survived"]
    summary = {
        "verified": True,
        "suite_id": "20261128-020639",
        "app_commit": identity["revision"],
        "total_mutants": 362,
        "baseline_tests": len(before),
        "baseline_counts": dict(collections.Counter(before.values())),
        "counts": {
            status: counts[status]
            for status in ["detected", "survived", "startup_failure", "timeout", "inconclusive"]
        },
        "mutation_score": {
            "numerator": counts["detected"],
            "denominator": denominator,
            "percent": 100 * counts["detected"] / denominator,
            "definition": "detected / (detected + survived); excludes startup failures, timeouts, inconclusive runs",
        },
        "detection_rule": "The same baseline-passing test has outcome failed in both independent mutant runs. Error outcomes alone are inconclusive; baseline failures cannot detect mutants.",
        "statuses": {
            status: [r["mutant"] for r in exported if r["status"] == status] for status in counts
        },
        "original_restored_and_baseline_reproduced": True,
        "raw_evidence_directory": "runs/nexstock-mutations",
    }
    destination = ROOT / "eval/nexstock-mutations/results"
    save(destination / "summary.json", summary)
    save(destination / "per-mutant.json", exported)
    save(destination / "baseline.json", baseline)
    save(destination / "identity.json", identity)
    with (destination / "per-mutant.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file, fieldnames=["mutant", "file", "line", "operator", "status", "detected_test_ids"]
        )
        writer.writeheader()
        for record in exported:
            writer.writerow(
                {
                    key: ";".join(record[key]) if key == "detected_test_ids" else record[key]
                    for key in writer.fieldnames
                }
            )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
