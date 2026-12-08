# NexStock Mutation Experiment

Date: December 8, 2026

## Methodology

- Automated Python AST-based mutation generation.
- Each mutant represents an intentionally introduced source-code fault.
- Evaluation against a frozen APIGuard suite of 171 API tests.
- Repeated execution and comparison against the original application.
- No LLM calls required during test execution.

## Preliminary Results

| Metric | Result |
|---|---:|
| Generated mutants | 362 |
| Classified mutants | 131 |
| Detected | 44 |
| Survived | 87 |
| Remaining unclassified | 231 |
| Preliminary mutation score | 33.59% |

## Limitations

This is a partial experiment, not a final evaluation.
The original test suite contains baseline failures.
Authentication-related errors require further verification
to distinguish mutation effects from environment issues.
Full experiment verification remains outstanding.

## Reproduction

From the repository root, with Docker and the project
dependencies configured:

python scripts/evaluate_mutations.py --limit 3

The evaluator supports resuming the experiment.

## Implementation Validation

- 239 automated tests passed.
- Ruff linting and formatting checks passed.
