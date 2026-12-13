from copy import deepcopy

import pytest
from pydantic import BaseModel, ConfigDict

from backend.app.integrations.litellm.response_schema import response_json_schema
from backend.app.schemas.business_analysis import BusinessAnalysisResponse


@pytest.mark.parametrize("model", ["openai/gpt-6.1-sol", "openai/responses/gpt-6-luna"])
def test_openai_schema_requires_nullable_label_without_changing_historical_parsing(model, business_analysis):
    before = deepcopy(BusinessAnalysisResponse.model_json_schema())
    outgoing = response_json_schema(BusinessAnalysisResponse, model)
    objection = outgoing["$defs"]["CompetitiveObjection"]
    assert set(objection["required"]) == set(objection["properties"])
    label = objection["properties"]["objection_label"]
    assert {"type": "null"} in label["anyOf"]
    assert "default" not in label
    assert BusinessAnalysisResponse.model_json_schema() == before
    historical = business_analysis.model_dump(mode="json")
    historical["competitive_objections"][0].pop("objection_label", None)
    loaded = BusinessAnalysisResponse.model_validate(historical)
    assert loaded.competitive_objections[0].objection_label is None


@pytest.mark.parametrize("model", ["gemini/gemini-4-hydrogen", "anthropic/test"])
def test_other_provider_schemas_are_unchanged(model):
    assert response_json_schema(BusinessAnalysisResponse, model) == BusinessAnalysisResponse.model_json_schema()


def test_nested_definitions_arrays_and_properties_named_default_are_preserved():
    class Child(BaseModel):
        default: str | None = None

    class Parent(BaseModel):
        model_config = ConfigDict(extra="forbid")
        children: list[Child] | None = None

    schema = response_json_schema(Parent, "openai/test")
    assert schema["required"] == ["children"]
    child = schema["$defs"]["Child"]
    assert child["required"] == ["default"]
    assert child["additionalProperties"] is False
    assert "default" in child["properties"]
    assert "default" not in child["properties"]["default"]
