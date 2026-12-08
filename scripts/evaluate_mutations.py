"""Resumable, serial NexStock experiment; requires Docker Desktop and no AI calls.

Run from repository root: python scripts/evaluate_mutations.py --limit 3
Then omit --limit to resume all 362. Each completed record is written atomically.
"""

import argparse
import ast
import collections
import csv
import hashlib
import json
import re
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs/nexstock-mutations"
INPUT = ROOT / "eval/nexstock-mutations/input"
REV = "616e053ebda66294f5d3532dae4b3d752acc6cb0"
API = "apiguard-mutation-api"
RUNNER = "apiguard-mutation-runner"
NETWORK = "apiguard-nexstock_default"


def docker(*args, timeout=60, check=True):
    result = subprocess.run(
        ["docker", *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if check and result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    return (result.stdout + (result.stderr if args[0] == "logs" else "")).strip()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sources():
    archive = OUT / "pinned.tar.gz"
    if not archive.exists():
        urllib.request.urlretrieve(
            f"https://codeload.github.com/heetdadhania/NexStock/tar.gz/{REV}", archive
        )
    with tarfile.open(archive) as tf:
        return {
            m.name.split("/backend/app/", 1)[1]: tf.extractfile(m).read()
            for m in tf.getmembers()
            if "/backend/app/" in m.name and m.name.endswith(".py")
        }


def manifest_in(container):
    code = "import pathlib,hashlib,json; print(json.dumps({str(p.relative_to('/nexstock/backend/app')):hashlib.sha256(p.read_bytes()).hexdigest() for p in pathlib.Path('/nexstock/backend/app').rglob('*.py')}))"
    return json.loads(docker("exec", container, "python", "-c", code))


def patched(row, original):
    lines = original.decode().splitlines(keepends=True)
    patch = (INPUT / "patches" / (row["mutant"] + ".patch")).read_text().splitlines(keepends=True)
    output, position, index = [], 0, 2
    while index < len(patch):
        match = re.match(r"@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@", patch[index])
        assert match, patch[index]
        start = int(match[1]) - 1
        output.extend(lines[position:start])
        position = start
        index += 1
        while index < len(patch) and not patch[index].startswith("@@"):
            line = patch[index]
            if line[0] in " -":
                assert lines[position] == line[1:], (row["mutant"], position)
                position += 1
            if line[0] in " +":
                output.append(line[1:])
            index += 1
    data = "".join(output + lines[position:]).encode()
    assert sha(data) == row["mutated_file_sha256"]
    compile(data, row["file"], "exec")
    return data


def ready(host, seconds=30):
    code = (
        "import urllib.request; urllib.request.urlopen('http://"
        + host
        + ":8000/openapi.json',timeout=2).read()"
    )
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = subprocess.run(
            ["docker", "exec", RUNNER, "python", "-c", code],
            capture_output=True,
            timeout=5,
            check=False,
        )
        if result.returncode == 0:
            return True
        time.sleep(0.5)
    return False


def run(host, label):
    relative = "runs/nexstock-mutations/attempts/" + label
    try:
        docker("exec", RUNNER, "python", "scripts/mutation_worker.py", host, relative, timeout=160)
        result = json.loads((ROOT / relative / "result.json").read_text())
        expected = json.loads((ROOT / "suites/nexstock/20261128-020639/tests.json").read_text())
        assert {r["id"] for r in result["results"]} == {t["id"] for t in expected}
        assert len(result["results"]) == len(expected)
        result["artifact"] = relative
        return result
    except subprocess.TimeoutExpired:
        docker("restart", RUNNER)
        return {"error": "timeout", "artifact": relative}
    except (RuntimeError, OSError, ValueError, AssertionError) as exc:
        return {"error": str(exc), "artifact": relative}


def outcomes(result):
    return {r["id"]: r["outcome"] for r in result.get("results", [])}


def seed_database(database):
    docker(
        "exec",
        "-e",
        "PGPASSWORD=nexstock",
        "-e",
        "PGOPTIONS=-c client_min_messages=warning",
        RUNNER,
        "psql",
        "--host=db",
        "--username=nexstock",
        "--dbname=" + database,
        "-v",
        "ON_ERROR_STOP=1",
        "--quiet",
        "--output=/dev/null",
        "-f",
        "apps/nexstock/seed.sql",
    )


def classify(attempts, passing):
    if any(
        a.get("error") == "timeout"
        or any(
            r["outcome"] == "not_run" or "timed out" in str(r.get("detail", "")).lower()
            for r in a.get("results", [])
        )
        for a in attempts
    ):
        return "timeout", []
    if any("error" in a for a in attempts):
        return "inconclusive", []
    failures = [
        {r["id"] for r in a["results"] if r["id"] in passing and r["outcome"] == "failed"}
        for a in attempts
    ]
    detected = sorted(set.intersection(*failures))
    if detected:
        return "detected", detected
    if any(failures) or any(
        r["outcome"] == "error" and r["id"] in passing for a in attempts for r in a["results"]
    ):
        return "inconclusive", []
    return "survived", []


def main():
    global API, RUNNER
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=362)
    parser.add_argument("--shard", type=int)
    parser.add_argument("--shards", type=int, default=8)
    parser.add_argument("--batch", action="store_true")
    args = parser.parse_args()
    if args.batch:
        OUT.mkdir(parents=True, exist_ok=True)
        jobs = []
        for shard in range(args.shards):
            log = (OUT / f"shard-{shard}.log").open("w")
            process = subprocess.Popen(
                [sys.executable, __file__, "--shard", str(shard), "--shards", str(args.shards)],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            jobs.append((process, log))
        while any(p.poll() is None for p, _ in jobs):
            records = [json.loads(p.read_text()) for p in (OUT / "mutants").glob("*.json")]
            print(
                len(records),
                "/ 362",
                dict(collections.Counter(r["status"] for r in records)),
                flush=True,
            )
            time.sleep(30)
        for process, log in jobs:
            log.close()
            assert process.returncode == 0, "Shard failed; inspect shard logs and resume"
        assert len(list((OUT / "mutants").glob("*.json"))) == 362
        subprocess.run([sys.executable, __file__], check=True)
        return
    database = "nexstock"
    if args.shard is not None:
        API += "-" + str(args.shard)
        RUNNER += "-" + str(args.shard)
        database = "nexstock_mutation_" + str(args.shard)
    OUT.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader((INPUT / "manifest.csv").open()))
    assert len(rows) == 362
    original = sources()
    hashes = {p: sha(data) for p, data in original.items()}
    assert manifest_in("apiguard-nexstock-api-1") == hashes, "Original differs from pinned source"
    image = docker("inspect", "--format", "{{.Image}}", "apiguard-nexstock-api-1")
    runner_image = docker("image", "inspect", "--format", "{{.Id}}", "apiguard-runner:mutation")
    identity = {
        "revision": REV,
        "app_image": image,
        "runner_image": runner_image,
        "zip_sha256": sha((ROOT / "NexStock_mutants.zip").read_bytes()),
        "suite_hashes": {
            p.name: sha(p.read_bytes())
            for p in (ROOT / "suites/nexstock/20261128-020639").iterdir()
            if p.is_file()
        },
        "original_source_hashes": hashes,
    }
    if (OUT / "identity.json").exists():
        assert json.loads((OUT / "identity.json").read_text()) == identity, (
            "Experiment inputs changed"
        )
    else:
        save(OUT / "identity.json", identity)
    # Read only public, local fixture credentials from the original image, never AI credentials.
    seed = docker(
        "exec", "apiguard-nexstock-api-1", "cat", "/nexstock/backend/scripts/seed_users.py"
    )
    users = []
    for node in ast.walk(ast.parse(seed)):
        if isinstance(node, ast.Dict):
            values = {
                k.value: v.value
                for k, v in zip(node.keys, node.values)
                if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
            }
            if "email" in values and "password" in values:
                users.append(values)
    env = []
    if args.shard is not None:
        docker(
            "exec",
            "apiguard-nexstock-db-1",
            "psql",
            "-U",
            "nexstock",
            "-d",
            "postgres",
            "-c",
            "CREATE DATABASE " + database,
            check=False,
        )
        env += ["-e", "MUTATION_DB=" + database]
    for user in users:
        role = "ADMIN" if user["email"].startswith("admin") else "MANAGER"
        for field in ("email", "password"):
            env += ["-e", f"NEXSTOCK_{role}_{field.upper()}={user[field]}"]
    docker("rm", "-f", RUNNER, API, check=False)
    docker(
        "run",
        "-d",
        "--name",
        RUNNER,
        "--network",
        NETWORK,
        "-v",
        str(ROOT) + ":/work",
        "-w",
        "/work",
        *env,
        runner_image,
        "sleep",
        "infinity",
    )
    try:
        assert ready("api"), "Original not ready"
        basepath = OUT / "baseline.json"
        if not basepath.exists():
            baseline = [run("api", "baseline-1"), run("api", "baseline-2")]
            assert all("error" not in a for a in baseline), baseline
            assert outcomes(baseline[0]) == outcomes(baseline[1]), "Unstable baseline"
            save(basepath, baseline)
        baseline = json.loads(basepath.read_text())
        passing = {k for k, v in outcomes(baseline[0]).items() if v == "passed"}
        print("BASELINE", collections.Counter(outcomes(baseline[0]).values()), flush=True)
        if args.shard is not None:
            seed_database(database)
            docker(
                "run",
                "-d",
                "--name",
                API,
                "--network",
                NETWORK,
                "-e",
                "DATABASE_URL=postgresql+psycopg2://nexstock:nexstock@db:5432/" + database,
                "-e",
                "SECRET_KEY=apiguard-local-nexstock-test-key-0001",
                "-e",
                'CORS_ORIGINS=["*"]',
                image,
            )
            assert ready(API), "Lane control failed to start"
            control = run(API, "control-" + str(args.shard) + "-" + str(time.time_ns()))
            assert outcomes(control) == outcomes(baseline[0]), "Lane control differs from baseline"
            save(OUT / f"control-{args.shard}.json", control)
            docker("rm", "-f", API)
        for row in rows[: args.limit]:
            if args.shard is not None and (int(row["mutant"][1:]) - 1) % args.shards != args.shard:
                continue
            ident = row["mutant"]
            recordpath = OUT / "mutants" / (ident + ".json")
            if recordpath.exists():
                continue
            path = row["file"].removeprefix("backend/app/")
            data = patched(row, original[path])
            changed = OUT / ("current-" + str(args.shard) + ".py")
            changed.write_bytes(data)
            attempts, startup, evidence = [], [], []
            try:
                for repetition in (1, 2):
                    seed_database(database)
                    docker(
                        "create",
                        "--name",
                        API,
                        "--network",
                        NETWORK,
                        "-e",
                        "DATABASE_URL=postgresql+psycopg2://nexstock:nexstock@db:5432/" + database,
                        "-e",
                        "SECRET_KEY=apiguard-local-nexstock-test-key-0001",
                        "-e",
                        'CORS_ORIGINS=["*"]',
                        "-e",
                        "PYTHONPYCACHEPREFIX=/tmp/mutation-pycache",
                        image,
                    )
                    docker("cp", changed, API + ":/nexstock/backend/app/" + path)
                    docker("start", API)
                    healthy = ready(API)
                    startup.append(healthy)
                    if healthy:
                        loaded = manifest_in(API)
                        expected = {**hashes, path: sha(data)}
                        assert loaded == expected, "Unexpected loaded source"
                        evidence.append(
                            {
                                "changed_file_sha256": loaded[path],
                                "all_other_sources_original": True,
                                "container_id": docker("inspect", "--format", "{{.Id}}", API),
                                "process": docker("exec", API, "cat", "/proc/1/cmdline").replace(
                                    "\x00", " "
                                ),
                            }
                        )
                        attempts.append(run(API, ident + "-" + str(repetition)))
                    log = docker("logs", API, check=False)
                    logpath = OUT / "logs" / f"{ident}-{repetition}.log"
                    logpath.parent.mkdir(exist_ok=True)
                    logpath.write_text(log, encoding="utf-8")
                    docker("rm", "-f", API)
                    assert manifest_in("apiguard-nexstock-api-1") == hashes
                    assert ready("api"), "Original not restored"
                if not any(startup):
                    status, detected = "startup_failure", []
                elif not all(startup):
                    status, detected = "inconclusive", []
                else:
                    status, detected = classify(attempts, passing)
                save(
                    recordpath,
                    {
                        **row,
                        "status": status,
                        "detected_test_ids": detected,
                        "startup": startup,
                        "source_evidence": evidence,
                        "original_verified_between_attempts": True,
                        "attempts": attempts,
                    },
                )
                print(ident, status, len(detected), flush=True)
            finally:
                docker("rm", "-f", API, check=False)
        if args.shard is not None:
            return
        final = run("api", "restoration-" + str(time.time_ns()))
        assert outcomes(final) == outcomes(baseline[0]), "Restored baseline mismatch"
        seed_database("nexstock")
        save(OUT / "restoration.json", final)
        records = [json.loads(p.read_text()) for p in sorted((OUT / "mutants").glob("*.json"))]
        counts = dict(collections.Counter(r["status"] for r in records))
        denominator = counts.get("detected", 0) + counts.get("survived", 0)
        save(
            OUT / "summary.json",
            {
                "completed": len(records),
                "total": 362,
                "counts": counts,
                "mutation_score": {
                    "numerator": counts.get("detected", 0),
                    "denominator": denominator,
                    "value": counts.get("detected", 0) / denominator if denominator else None,
                    "definition": "detected / (detected + survived); excludes startup failures, timeouts and inconclusive",
                },
                "baseline_outcomes": outcomes(baseline[0]),
                "restoration_verified": True,
            },
        )
        print("SUMMARY", counts, flush=True)
    finally:
        docker("rm", "-f", API, RUNNER, check=False)


if __name__ == "__main__":
    main()
