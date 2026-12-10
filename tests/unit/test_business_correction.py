from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from backend.app.ai.orchestration import pipeline as module
from backend.app.ai.validation.business import DuplicateProductConflict


@pytest.mark.parametrize("scenario", ["corrected", "corrected_second", "still_conflicting", "other_error", "valid"])
@pytest.mark.parametrize("effort", [None, "low"])
def test_duplicate_product_correction_is_bounded_and_tracks_each_request(
    monkeypatch, config, business_analysis, scenario, effort
):
    invalid = deepcopy(business_analysis)
    duplicate = invalid.products[0].model_copy(deep=True)
    duplicate.product_id = "P5"
    duplicate.order_details = "Conflicting quantity"
    invalid.products.append(duplicate)
    if scenario == "other_error":
        invalid.schemes[0].product_ids = ["missing-product"]
    responses = [
        business_analysis if scenario == "valid" else invalid,
        invalid if scenario in {"still_conflicting", "corrected_second"} else business_analysis,
        invalid if scenario == "still_conflicting" else business_analysis,
    ]
    requests, usage, prompts = [], [], []

    class LLM:
        def complete(self, alias, messages, schema, max_tokens, reasoning_effort=None):
            assert reasoning_effort == effort
            requests.append(deepcopy(messages))
            return deepcopy(responses[len(requests) - 1]), {"input_tokens": 100, "cost": 0.01}

    class Database:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def add(self, row):
            usage.append(row)

        def commit(self):
            pass

    monkeypatch.setattr(module, "Session", lambda *args: Database())
    monkeypatch.setattr(module, "fenced", lambda *args: None)
    pipeline = module.Pipeline(None, uuid4(), uuid4(), llm_client=LLM())
    monkeypatch.setattr(pipeline, "save_prompt", lambda *args: prompts.append(args))
    original_messages = [{"role": "user", "content": "Original conversation and knowledge"}]

    def analyze():
        return pipeline.analyze_business(
            "reasoning",
            original_messages,
            {"max_output_tokens": 1000, "reasoning_effort": effort},
            SimpleNamespace(id=uuid4(), knowledge_snapshot={}),
            SimpleNamespace(id=uuid4()),
            1,
            config,
            None,
        )

    if scenario == "still_conflicting":
        with pytest.raises(DuplicateProductConflict, match="order_details"):
            analyze()
    else:
        result, _ = analyze()
        assert len(result.products) == len(business_analysis.products)
    expected = 1 if scenario == "valid" else 3 if scenario in {"still_conflicting", "corrected_second"} else 2
    assert len(requests) == len(usage) == expected
    assert original_messages == [{"role": "user", "content": "Original conversation and knowledge"}]
    if expected > 1:
        assert len(prompts) == expected - 1
        assert requests[1][0] == requests[0][0]
        assert requests[1][-2]["role"] == "assistant"
        assert "Conflicting quantity" in requests[1][-2]["content"]
        assert "incorrect catalogue ID" in requests[1][-1]["content"]
        assert ("unknown product" if scenario == "other_error" else "order_details") in requests[1][-1]["content"]
        assert usage[0].status == "failed" and usage[0].details["validation_failure"]
        assert usage[-1].retry_count == expected - 1
        assert usage[-1].status == ("failed" if scenario == "still_conflicting" else "completed")
        assert sum(row.cost for row in usage) == expected * 0.01
