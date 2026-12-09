from apiguard.differential import compare_faults


def make_fault(fault_id, apiguard, schemathesis):
    return {
        "id": fault_id,
        "category": "Example fault",
        "operation": "GET /api/products",
        "apiguard": {"detected": apiguard},
        "schemathesis": {"detected": schemathesis},
    }


def test_all_differential_outcomes():
    evaluation = {
        "suite_id": "example",
        "faults": [
            make_fault("F01", True, True),
            make_fault("F02", True, False),
            make_fault("F03", False, True),
            make_fault("F04", False, False),
        ],
    }

    report = compare_faults(evaluation)

    assert report["counts"] == {
        "both_detected": 1,
        "apiguard_only": 1,
        "schemathesis_only": 1,
        "neither_detected": 1,
    }

    assert report["disagreement_count"] == 2
    assert report["total_faults"] == 4

    assert {item["fault_id"] for item in report["disagreements"]} == {"F02", "F03"}


def test_agreement_does_not_create_candidate():
    report = compare_faults(
        {
            "suite_id": "example",
            "faults": [
                make_fault("F01", True, True),
                make_fault("F02", False, False),
            ],
        }
    )

    assert report["disagreement_count"] == 0
    assert report["disagreements"] == []


def test_empty_evaluation():
    report = compare_faults(
        {
            "suite_id": "empty",
            "faults": [],
        }
    )

    assert report["total_faults"] == 0
    assert report["disagreement_count"] == 0
