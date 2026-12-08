"""Check generated test definitions against the specification before they are saved (FR-05)."""

import json
import re

from jsonschema import Draft202012Validator

TEST_TYPES = (
    "happy_path",
    "schema_validation",
    "authentication",
    "authorization",
    "boundary_value",
    "fuzz",
    "stateful_workflow",
)
MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")


def changes_data(test):
    """True when the test or one of its workflow steps can change the application data."""
    return any(step["method"] in MUTATING_METHODS for step in [test, *test.get("steps", [])])


ANONYMOUS = "anonymous"
FIELDS = {
    "id": str,
    "type": str,
    "description": str,
    "method": str,
    "path": str,
    "role": str,
    "path_params": list,
    "query_params": list,
    "body_json": str,
    "expected_status": int,
}
STEP_FIELDS = {
    k: FIELDS[k]
    for k in (
        "method",
        "path",
        "role",
        "path_params",
        "query_params",
        "body_json",
        "expected_status",
    )
}
# A value from an earlier response in a workflow: {{r0.data.id}} is data.id of the first response.
RESPONSE_REF = re.compile(r"\{\{r(\d+)\.([^{}]+)\}\}")
# A response path: names, list indexes and [*] for every element, such as data[*].category_id.
CHECK_PATH = re.compile(r"(?:[A-Za-z_][\w-]*|\[\d+\]|\[\*\])(?:\.[A-Za-z_][\w-]*|\[\d+\]|\[\*\])*")


class InvalidTest(Exception):
    """The reason that a generated test cannot be saved."""


def validate_tests(raw_tests, operations, roles):
    """Return (valid tests in runner format, excluded tests with reasons)."""
    by_key = {(operation.method, operation.path): operation for operation in operations}
    valid, excluded, seen = [], [], set()
    for raw in raw_tests:
        try:
            test = _validate(raw, by_key, roles)
            if test["id"] in seen:
                raise InvalidTest(f"duplicate test id '{test['id']}'")
            seen.add(test["id"])
            valid.append(test)
        except InvalidTest as exc:
            excluded.append({"test": raw, "reason": str(exc)})
    return valid, excluded


def _validate(raw, by_key, roles):
    if not isinstance(raw, dict):
        raise InvalidTest("test is not an object")
    _check_fields(raw, FIELDS)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", raw["id"]):
        raise InvalidTest("test id may only contain letters, digits, '.', '_' and '-'")
    if raw["type"] not in TEST_TYPES:
        raise InvalidTest(f"unsupported test type '{raw['type']}'")

    test = {
        "id": raw["id"],
        "type": raw["type"],
        "description": raw["description"],
        **_request(raw, raw["type"], by_key, roles, first=True),
    }
    steps = raw.get("steps") or []
    if not isinstance(steps, list):
        raise InvalidTest("field 'steps' must be a list")
    if raw["type"] == "stateful_workflow" and not steps:
        raise InvalidTest("a stateful workflow test needs one or more steps")
    if raw["type"] != "stateful_workflow" and steps:
        raise InvalidTest("only stateful workflow tests can have steps")
    test["steps"] = []
    for number, step in enumerate(steps, start=1):
        if not isinstance(step, dict):
            raise InvalidTest(f"step {number} is not an object")
        try:
            _check_fields(step, STEP_FIELDS)
            request = _request(step, "workflow_step", by_key, roles, first=False, count=number)
        except InvalidTest as exc:
            raise InvalidTest(f"step {number}: {exc}") from exc
        test["steps"].append(request)
    return test


def _check_fields(raw, fields):
    for field, kind in fields.items():
        if field not in raw:
            raise InvalidTest(f"missing required field '{field}'")
        if not isinstance(raw[field], kind) or (kind is int and isinstance(raw[field], bool)):
            raise InvalidTest(f"field '{field}' must be a {kind.__name__}")


def _request(raw, test_type, by_key, roles, first, count=0):
    """Validate one request of a test, and return it in runner format."""
    method = raw["method"].upper()
    operation = by_key.get((method, raw["path"]))
    if operation is None:
        raise InvalidTest(f"no operation {method} {raw['path']} in the specification")
    if raw["role"] != ANONYMOUS and raw["role"] not in roles:
        raise InvalidTest(f"unknown role '{raw['role']}'")

    path_params = _pairs(raw["path_params"], "path_params")
    query_params = _pairs(raw["query_params"], "query_params")
    references = json.dumps([path_params, query_params, raw["body_json"]])
    for match in RESPONSE_REF.finditer(references):
        if first or int(match.group(1)) >= count:
            raise InvalidTest(f"{match.group(0)} names a response that does not exist yet")
    uses_responses = bool(RESPONSE_REF.search(references))

    declared = {p.location: set() for p in operation.parameters}
    for parameter in operation.parameters:
        declared[parameter.location].add(parameter.name)
    expected_path = declared.get("path", set())
    if set(path_params) != expected_path:
        missing = sorted(expected_path - set(path_params))
        unknown = sorted(set(path_params) - expected_path)
        raise InvalidTest(
            f"missing path parameter '{missing[0]}'"
            if missing
            else f"unknown path parameter '{unknown[0]}'"
        )
    unknown_query = sorted(set(query_params) - declared.get("query", set()))
    if unknown_query:
        raise InvalidTest(f"unknown query parameter '{unknown_query[0]}'")

    body = _body(raw["body_json"], operation, test_type)
    checks = _checks(raw.get("checks") or [])
    for match in RESPONSE_REF.finditer(json.dumps(checks)):
        if first or int(match.group(1)) >= count:
            raise InvalidTest(f"{match.group(0)} names a response that does not exist yet")

        if not CHECK_PATH.fullmatch(match.group(2)):
            raise InvalidTest(f"{match.group(0)} contains an invalid response path")

    status = raw["expected_status"]
    if test_type == "authentication":
        if not operation.requires_auth:
            raise InvalidTest("authentication test for an operation that does not require a token")
        if raw["role"] != ANONYMOUS or status not in (401, 403):
            raise InvalidTest("authentication tests must send no token and expect 401 or 403")
    elif test_type == "authorization":
        if raw["role"] == ANONYMOUS or not operation.requires_auth:
            raise InvalidTest(
                "authorization tests must use a role on an operation that needs a token"
            )
        if status != 403:
            raise InvalidTest("authorization tests must expect 403 for a role without permission")
    else:
        if operation.requires_auth and raw["role"] == ANONYMOUS:
            raise InvalidTest("operation requires a token; use a role or an authentication test")
        documented = str(status) in operation.responses or "default" in operation.responses
        # FastAPI rarely documents 404, but a missing resource is a normal expected result.
        if not documented and not (status == 404 and expected_path):
            raise InvalidTest(f"expected status {status} is not documented for this operation")
        if test_type == "fuzz" and not 400 <= status < 500:
            raise InvalidTest("fuzz tests must expect a 4xx rejection, not a crash or a success")
        # The expected result must agree with the documented schema. This catches miscounted
        # values, such as a "256-character" string with 250 characters. Values from earlier
        # responses are not known until the test runs.
        rejection = test_type in ("schema_validation", "boundary_value") and status == 422
        success = test_type in ("happy_path", "boundary_value") and 200 <= status < 300
        if (rejection or success) and not uses_responses:
            matches = _inputs_match_schema(operation, path_params, query_params, body)
            if rejection and matches:
                raise InvalidTest(
                    "expects 422, but every input matches the documented schema "
                    "(check the values against the limits)"
                )
            if success and not matches:
                raise InvalidTest(
                    f"expects {status}, but an input breaks the documented schema "
                    "(check the values against the limits)"
                )
    if checks and not 200 <= status < 300:
        raise InvalidTest("response value checks need a success status")

    return {
        "method": method,
        "path": raw["path"],
        "role": raw["role"],
        "path_params": path_params,
        "query_params": query_params,
        "body": body,
        "expected_status": status,
        "checks": checks,
    }


def _checks(items):
    """Return response value checks as [{"path": ..., "equals": value}]."""
    if not isinstance(items, list):
        raise InvalidTest("field 'checks' must be a list")
    checks = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise InvalidTest("each check needs a path and an expected value")
        if not CHECK_PATH.fullmatch(item["path"]):
            raise InvalidTest(f"check path '{item['path']}' is not valid")
        try:
            expected = json.loads(item.get("equals_json", ""))
        except (TypeError, json.JSONDecodeError) as exc:
            raise InvalidTest(f"check '{item['path']}' needs a JSON value in equals_json") from exc
        checks.append({"path": item["path"], "equals": _expand(expected)})
    return checks


def _pairs(items, field):
    result = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise InvalidTest(f"each entry in '{field}' needs a name and a value")
        if not isinstance(item.get("value"), str) or not item["value"]:
            raise InvalidTest(f"'{field}' entry '{item['name']}' needs a nonempty value")
        result[item["name"]] = item["value"]
    return result


def _body(body_json, operation, test_type):
    """Return the parsed JSON body, or None when the test sends no body."""
    if not body_json.strip():
        if operation.request_body and operation.request_body.required and test_type == "happy_path":
            raise InvalidTest("happy-path test is missing the required request body")
        return None
    if operation.request_body is None:
        raise InvalidTest("operation does not accept a request body")
    if "application/json" not in operation.request_body.content:
        formats = ", ".join(operation.request_body.content) or "none"
        raise InvalidTest(f"unsupported request format (operation accepts: {formats})")
    try:
        return _expand(json.loads(body_json))
    except json.JSONDecodeError as exc:
        raise InvalidTest(f"request body is not valid JSON: {exc.msg}") from exc


REPEAT = re.compile(r"\{\{repeat:(.):(\d{1,5})\}\}")
PLACEHOLDER = re.compile(r"\{\{[a-z_]+\.(email|password)\}\}")
SAMPLE = {"email": "user@example.com", "password": "Sample-Password-1"}


def _expand(value):
    """Replace {{repeat:X:N}} markers: the model miscounts long strings that it types out."""
    if isinstance(value, str):
        return REPEAT.sub(lambda m: m.group(1) * int(m.group(2)), value)
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def _sample(value):
    """Credential placeholders are filled at run time; check them as typical values."""
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda m: SAMPLE[m.group(1)], value)
    if isinstance(value, list):
        return [_sample(item) for item in value]
    if isinstance(value, dict):
        return {key: _sample(item) for key, item in value.items()}
    return value


def _matches(schema, value):
    validator = Draft202012Validator(
        schema or {}, format_checker=Draft202012Validator.FORMAT_CHECKER
    )
    return validator.is_valid(value)


def _parameter_value(text):
    """Parameter values arrive as text; read '3' as a number, as the API would."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _inputs_match_schema(operation, path_params, query_params, body):
    """True when the test sends no input that the specification forbids."""
    values = {"path": path_params, "query": query_params}
    for parameter in operation.parameters:
        given = values.get(parameter.location, {})
        if parameter.name not in given:
            if parameter.required and parameter.location in values:
                return False
            continue
        if not _matches(parameter.schema, _parameter_value(given[parameter.name])):
            return False
    if operation.request_body is None:
        return True
    if body is None:
        return not operation.request_body.required
    return _matches(operation.request_body.content.get("application/json"), _sample(body))
