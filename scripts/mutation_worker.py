"""Container entry point for the frozen NexStock mutation experiment."""

import json
import os
import sys
from pathlib import Path

from apiguard.config import load_config
from apiguard.openapi import load_spec
from apiguard.operations import extract_operations
from apiguard.runner import load_suite, run_suite

config = load_config("configs/nexstock.yaml")
config["base_url"] = "http://" + sys.argv[1] + ":8000"
config["reset"]["command"] = config["docker_run"]["reset_command"]
if sys.argv[1] != "api" and os.environ.get("MUTATION_DB"):
    config["reset"]["command"] = [
        "--dbname=" + os.environ["MUTATION_DB"] if arg.startswith("--dbname=") else arg
        for arg in config["reset"]["command"]
    ]
os.environ.update(config["docker_run"]["environment"])
directory, metadata, tests = load_suite("suites", "nexstock", "20261128-020639")
operations = extract_operations(load_spec(str(directory / "openapi.yaml"), 10).document)
out, summary, results = run_suite(config, metadata, tests, operations, sys.argv[2])
Path(sys.argv[2], "result.json").write_text(
    json.dumps({"summary": summary, "results": results}, indent=2)
)
print(json.dumps(summary), flush=True)
