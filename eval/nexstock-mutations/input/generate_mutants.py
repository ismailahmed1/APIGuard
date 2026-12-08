"""Generate individual, reproducible mutation patches for the pinned NexStock revision."""

import ast
import csv
import difflib
import hashlib
import io
import pathlib
import subprocess
import sys
import zipfile
from collections import Counter

REV = "616e053ebda66294f5d3532dae4b3d752acc6cb0"
SCOPES = ["backend/app/" + name for name in ("api", "services", "repositories", "schemas")]
repo = pathlib.Path(sys.argv[1]).resolve()
git = ["git", "--git-dir=" + str(repo / ".git")]
paths = subprocess.check_output(
    git + ["ls-tree", "-r", "--name-only", REV, *SCOPES], text=True
).splitlines()
rows = []
seen = set()
out = pathlib.Path(sys.argv[2])


def replacements(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.If, ast.IfExp, ast.While)):
            yield node.test, "negate_condition", lambda s: "not (" + s + ")"
        if isinstance(node, ast.Compare):
            yield node, "negate_comparison", lambda s: "(not (" + s + "))"
        if isinstance(node, ast.Constant):
            if type(node.value) is bool:
                yield node, "flip_boolean", lambda s, value=node.value: str(not value)
            elif type(node.value) is int:
                for delta in (-1, 1):
                    yield (
                        node,
                        "integer_boundary",
                        lambda s, value=node.value, d=delta: str(value + d),
                    )
        if (
            isinstance(node, ast.Return)
            and node.value
            and not (isinstance(node.value, ast.Constant) and node.value.value is None)
        ):
            yield node.value, "return_none", lambda s: "None"


with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
    archive.write(__file__, "generate_mutants.py")
    for path in sorted(paths):
        if not path.endswith(".py"):
            continue
        raw = subprocess.check_output(git + ["show", REV + ":" + path])
        source = raw.decode("utf-8")
        offsets = [0]
        for line in raw.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        for node, operator, replace in replacements(ast.parse(source)):
            start = offsets[node.lineno - 1] + node.col_offset
            end = offsets[node.end_lineno - 1] + node.end_col_offset
            old = raw[start:end].decode("utf-8")
            new = replace(old)
            changed = (raw[:start] + new.encode() + raw[end:]).decode()
            digest = hashlib.sha256(changed.encode()).hexdigest()
            if changed == source or (path, digest) in seen:
                continue
            try:
                compile(changed, path, "exec")
            except SyntaxError:
                continue
            seen.add((path, digest))
            ident = f"M{len(rows) + 1:04d}"
            patch = "".join(
                difflib.unified_diff(
                    source.splitlines(True), changed.splitlines(True), "a/" + path, "b/" + path
                )
            )
            archive.writestr("patches/" + ident + ".patch", patch)
            rows.append((ident, path, node.lineno, operator, digest))
    manifest = io.StringIO()
    writer = csv.writer(manifest)
    writer.writerow(("mutant", "file", "line", "operator", "mutated_file_sha256"))
    writer.writerows(rows)
    archive.writestr("manifest.csv", manifest.getvalue())
    archive.writestr(
        "README.txt",
        f"NexStock revision {REV}\n{len(rows)} distinct single-edit mutants. Apply each patch separately to the clean pinned revision. All mutated files compiled. Detection was not measured.\nRegenerate with: python generate_mutants.py PATH_TO_NEXSTOCK_CLONE mutants.zip\n",
    )
print(
    len(rows), "mutants in", len({r[1] for r in rows}), "files", dict(Counter(r[3] for r in rows))
)
with zipfile.ZipFile(out) as archive:
    assert archive.testzip() is None
