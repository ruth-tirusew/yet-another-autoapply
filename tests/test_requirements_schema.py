"""Extraction must not be allowed to answer ``{}``: that left jobs never evaluated."""

from __future__ import annotations

from unittest import mock

import pytest
from pydantic import ValidationError

from src.matching import requirements as req_mod


def test_constrained_schema_requires_at_least_one_requirement():
    schema = req_mod._ExtractionSchema.model_json_schema()
    assert "requirements" in schema["required"]
    assert schema["properties"]["requirements"]["minItems"] == 1
    with pytest.raises(ValidationError):
        req_mod._ExtractionSchema()  # the empty object a small model emitted
    with pytest.raises(ValidationError):
        req_mod._ExtractionSchema(requirements=[])


def test_lenient_parse_schema_still_accepts_partial_answers():
    parsed = req_mod._ExtractionResponse(**{})
    assert parsed.requirements == [] and parsed.seniority == ""


def test_llm_extract_sends_the_constrained_schema_to_the_model():
    job = {"id": 1, "title": "Backend Engineer", "company": "Acme", "description_full": "Python and Go required."}
    reply = {"seniority": "senior", "years_required": 5, "requirements": [{"text": "Python", "kind": "must"}]}
    with mock.patch.object(req_mod, "chat_json", return_value=reply) as chat_json, mock.patch.object(
        req_mod, "get_merged_config", return_value={"quality_model": "m"}
    ):
        result = req_mod.llm_extract(job)

    assert chat_json.call_args.kwargs["schema"] is req_mod._ExtractionSchema
    assert chat_json.call_args.kwargs["num_predict"] == req_mod.EXTRACT_NUM_PREDICT
    assert [r.text for r in result.requirements] == ["Python"]


def test_the_output_budget_is_configurable_for_hosted_reasoning_models():
    job = {"id": 1, "title": "Backend Engineer", "company": "Acme", "description_full": "Python and Go required."}
    reply = {"seniority": "senior", "years_required": 5, "requirements": [{"text": "Python", "kind": "must"}]}
    for matching, expected in (({}, req_mod.EXTRACT_NUM_PREDICT), ({"extract_num_predict": 2500}, 2500)):
        with mock.patch.object(req_mod, "chat_json", return_value=reply) as chat_json, mock.patch.object(
            req_mod, "get_merged_config", return_value={"quality_model": "m", "matching": matching}
        ):
            req_mod.llm_extract(job)
        assert chat_json.call_args.kwargs["num_predict"] == expected
