# Repeatability of AI test generation on NexStock

Run on 2026-12-10. The raw result is in [nexstock-repeatability.json](nexstock-repeatability.json).

## Question

The AI model can give a different suite each time. Does a new generation from the same
specification give the same tests, the same number of tests and the same detected faults?

## Conditions

- Three generations, one after the other, with
  `apiguard generate nexstock --tag Authentication --tag Categories --tag Products --tag Inventory`.
- Same specification for all three (SHA-256 `b4aacb45…`, the same as suite `20261128-020639`).
- Same prompt, application context and role permissions; `claude-opus-5-5`, effort `medium`.
- Temperature is not set. `claude-opus-5-5` does not accept `temperature`, `top_p` or `top_k`
  (the API returns HTTP 400), so a temperature-0 run is not possible with this model.
- Each suite was then evaluated with `python scripts/evaluate_faults.py --suite <id>`:
  the original app and the six seeded faults F01–F06, the same seed data before each run.
- Suite comparison: `python scripts/compare_suites.py 20261210-052108 20261210-052449 20261210-052833`.

## Results

| Measure | Run 1 (`052108`) | Run 2 (`052449`) | Run 3 (`052833`) | Range |
|---|---|---|---|---|
| Saved tests | 162 (1 excluded) | 173 | 171 | 162–173 (mean 168.7, SD 5.9) |
| Happy path | 30 | 34 | 32 | 30–34 |
| Schema validation | 27 | 30 | 28 | 27–30 |
| Authentication | 16 | 16 | 16 | 16 |
| Authorization | 2 | 2 | 2 | 2 |
| Boundary value | 48 | 48 | 51 | 48–51 |
| Fuzz | 30 | 33 | 32 | 30–33 |
| Stateful workflow | 9 | 10 | 10 | 9–10 |
| Operations covered | 17 | 17 | 17 | 17 |
| Original app: passed / failed | 146 / 16 | 159 / 14 | 154 / 17 | 14–17 failed |
| Operations failing on the original app | 6 | 6 | 6 | 6 |
| Seeded faults detected | 6/6 | 6/6 | 6/6 | 6/6 |
| New failures on other operations (workflow effects, see below) | 0 | 2 (F05, F06) | 2 (F05, F06) | 0–2 |
| Model calls | 7 | 6 | 6 | 6–7 |
| Generation time | 213.7 s | 220.0 s | 222.8 s | 214–223 s |
| Estimated cost | $0.65 | $0.66 | $0.66 | $0.65–0.66 |

Schemathesis (seed 4907) detected 1/6 faults in all three evaluations.

### Same tests in different runs

| Pair | Same test, strict key | Same test, loose key |
|---|---|---|
| Run 1 and run 2 | 79 (Jaccard 0.31) | 144 (Jaccard 0.75) |
| Run 1 and run 3 | 68 (Jaccard 0.26) | 138 (Jaccard 0.71) |
| Run 2 and run 3 | 73 (Jaccard 0.27) | 149 (Jaccard 0.76) |
| In all three runs | 54 | 133 |

- Strict key: method, path, test type, role, expected status, parameters, body and checks.
- Loose key: method, path, test type, role and expected status.

## Findings

- The number of tests changes by up to 11 between runs (about 7%). Authentication and
  authorization counts and the 17 covered operations do not change.
- Most tests check the same request type and expected status in each run (71–76% loose overlap),
  but only about one test in four is exactly the same. The model selects different input values,
  bodies and response checks each time.
- Fault detection did not change: each suite detected 6/6 faults. The new failures on
  `POST /api/products` in runs 2 and 3 come from stateful workflow tests that create a product
  and then use the faulty operation: the category filter (F05) or delete and read back (F06).
  The evaluator records a workflow under its first operation, so these failures are effects of
  the same fault, not false alarms.
- The previously reported suite `20261128-020639` (171 tests, 6/6 faults) is inside these ranges.
- Three runs on one application is a small sample. The variation on other applications and with
  new faults is not measured yet.
