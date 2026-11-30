import hashlib

from step3.candidate_anchors import candidate_anchor_contract


def test_candidate_anchor_contract_uses_minimal_current_fields():
    anchor_text = '{"anchor_id":"a"}\n{"anchor_id":"b"}\n'
    summary = {
        "clips": {
            "processed": 4,
            "with_selected_anchors": 3,
            "without_selected_anchors": 1,
        },
        "anchors": {"selected_total": 2},
    }
    contract = candidate_anchor_contract(
        anchor_text=anchor_text,
        summary=summary,
    )
    assert set(contract) == {
        "record_count",
        "input_sha256",
        "output_sha256",
    }
    assert contract["record_count"] == 2
    assert contract["output_sha256"] == hashlib.sha256(
        anchor_text.encode("utf-8")
    ).hexdigest()
    assert len(contract["input_sha256"]) == 64


def test_candidate_anchor_contract_is_deterministic():
    summary = {
        "clips": {
            "processed": 1,
            "with_selected_anchors": 1,
            "without_selected_anchors": 0,
        },
        "anchors": {"selected_total": 1},
    }
    first = candidate_anchor_contract(
        anchor_text='{"anchor_id":"a"}\n',
        summary=summary,
    )
    second = candidate_anchor_contract(
        anchor_text='{"anchor_id":"a"}\n',
        summary=summary,
    )
    assert first == second
