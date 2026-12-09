"""Replay an identical API input through APIGuard and Schemathesis."""

import json
import os
import subprocess
import sys
from pathlib import Path

SUITE = Path("suites/nexstock/20261128-020639")
FAULT = "F05-products-ignore-category-filter"
TEST_ID = "products-list-filter-category-3"

COMPOSE = ["docker", "compose", "-f", "apps/nexstock/compose.yaml"]


def schemathesis_replay():
    import schemathesis
    from schemathesis.checks import (
        content_type_conformance,
        not_a_server_error,
        response_schema_conformance,
        status_code_conformance,
    )
    from schemathesis.core.failures import FailureGroup

    schema = schemathesis.openapi.from_path(str(SUITE / "openapi.yaml"))

    case = schema["/api/products"]["GET"].Case(
        query={"category_id": "3"},
        headers={"Authorization": f"Bearer {os.environ['REPLAY_TOKEN']}"},
    )

    response = case.call(
        base_url="http://api:8000",
        timeout=10,
    )

    checks = [
        not_a_server_error,
        status_code_conformance,
        content_type_conformance,
        response_schema_conformance,
    ]

    outcome = "passed"

    try:
        case.validate_response(response, checks=checks)
    except (AssertionError, FailureGroup):
        outcome = "failed"

    categories = [product["category_id"] for product in response.json()["data"]]

    print(
        json.dumps(
            {
                "outcome": outcome,
                "status": response.status_code,
                "checks": [check.__name__ for check in checks],
                "product_count": len(categories),
                "returned_categories": sorted(set(categories)),
                "incorrect_category_count": sum(category != 3 for category in categories),
            }
        )
    )


def start(fault):
    env = {**os.environ, "NEXSTOCK_FAULT": fault}

    subprocess.run(
        [
            *COMPOSE,
            "up",
            "--detach",
            "--build",
            "--force-recreate",
            "--wait",
            "api",
        ],
        env=env,
        check=True,
    )


def main():
    from dotenv import load_dotenv

    from apiguard.baseline import SCHEMATHESIS_IMAGE
    from apiguard.config import load_config
    from apiguard.openapi import load_spec
    from apiguard.operations import extract_operations
    from apiguard.runner import get_token, reset_app, run_suite

    load_dotenv(".env")

    config = load_config("configs/nexstock.yaml")

    metadata = json.loads((SUITE / "suite.json").read_text(encoding="utf-8"))

    tests = json.loads((SUITE / "tests.json").read_text(encoding="utf-8"))

    test = next(t for t in tests if t["id"] == TEST_ID)

    assert test["method"] == "GET"
    assert test["path"] == "/api/products"
    assert test["role"] == "admin"
    assert test["query_params"] == {"category_id": "3"}

    spec = load_spec(str(SUITE / "openapi.yaml"), 10)
    operations = extract_operations(spec.document)

    metadata["suite_id"] = "differential-replay"

    records = []

    try:
        for fault in ("", FAULT):
            label = fault or "original"
            start(fault)

            _, summary, results = run_suite(
                config,
                metadata,
                [test],
                operations,
                "runs/differential",
                label=label,
            )

            result = results[0]

            if result["outcome"] not in ("passed", "failed"):
                raise RuntimeError("APIGuard did not complete the test.")

            reset_app(config)

            env = {
                **os.environ,
                "REPLAY_TOKEN": get_token(config, "admin"),
            }

            completed = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    config["baseline"]["docker_network"],
                    "--volume",
                    f"{Path.cwd()}:/work:ro",
                    "--workdir",
                    "/work",
                    "--env",
                    "REPLAY_TOKEN",
                    "--entrypoint",
                    "python",
                    SCHEMATHESIS_IMAGE,
                    "scripts/differential_replay.py",
                    "--schemathesis",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )

            baseline = json.loads(completed.stdout.strip().splitlines()[-1])

            record = {
                "application": label,
                "request": "GET /api/products?category_id=3",
                "role": "admin",
                "apiguard": result["outcome"],
                "apiguard_run_id": summary["run_id"],
                "schemathesis": baseline,
                "disagreement": (result["outcome"] != baseline["outcome"]),
            }

            records.append(record)
            print(json.dumps(record, indent=2))

    finally:
        start("")
        reset_app(config)

    destination = Path("eval/nexstock-differential-replay.json")

    destination.write_text(
        json.dumps(records, indent=2) + "\n",
        encoding="utf-8",
    )

    print(f"Saved results to {destination}")


if __name__ == "__main__":
    if "--schemathesis" in sys.argv:
        schemathesis_replay()
    else:
        main()
