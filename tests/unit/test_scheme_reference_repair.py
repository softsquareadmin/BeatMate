from copy import deepcopy

import pytest

from backend.app.ai.orchestration.corrections import validate_response
from backend.app.core.errors import AppError

# Regression: the model omitted '1d' from the final group of a supplied UUID.
CATALOGUE_ID = "57015036-24c3-4eec-8c80-1d1769fbd233"
TRUNCATED_ID = "57015036-24c3-4eec-8c80-1769fbd233"


@pytest.fixture
def scheme_reference(business_analysis):
    scheme = business_analysis.schemes[0]
    scheme.catalogue_scheme_id = TRUNCATED_ID
    scheme.scheme_name = "Upma Semiya 15+1 Free Offer"
    scheme.accuracy = "mismatch"
    scheme.communicated_terms = "19 plus 1 free per pack."
    scheme.approved_terms = "1 piece free for 15 pieces of upma semiya."
    knowledge = {"schemes": [{
        "id": CATALOGUE_ID, "name": scheme.scheme_name, "terms": scheme.approved_terms,
    }]}
    return business_analysis, knowledge


def test_truncated_id_is_repaired_without_changing_the_finding_or_raw_response(config, scheme_reference):
    output, knowledge = scheme_reference
    raw = deepcopy(output.model_dump(mode="json"))
    frozen = deepcopy(knowledge)
    validated = validate_response(output, config, knowledge)
    expected = deepcopy(raw["schemes"][0])
    expected["catalogue_scheme_id"] = CATALOGUE_ID
    assert validated.schemes[0].model_dump(mode="json") == expected
    assert output.model_dump(mode="json") == raw
    assert knowledge == frozen


@pytest.mark.parametrize("change", [
    "valid_unknown_id", "substituted_character", "too_many_deletions", "different_name",
    "different_terms", "missing_terms", "ambiguous_name", "malformed_delimiters",
])
def test_other_unknown_references_still_fail_with_the_scheme_identified(config, scheme_reference, change):
    output, knowledge = scheme_reference
    scheme = output.schemes[0]
    if change == "valid_unknown_id":
        scheme.catalogue_scheme_id = CATALOGUE_ID[:-1] + "4"
    elif change == "substituted_character":
        scheme.catalogue_scheme_id = TRUNCATED_ID[:-1] + "4"
    elif change == "too_many_deletions":
        scheme.catalogue_scheme_id = TRUNCATED_ID[:-1]
    elif change == "different_name":
        scheme.scheme_name = "Another offer"
    elif change == "different_terms":
        scheme.approved_terms = "1 free for 19 pieces."
    elif change == "missing_terms":
        scheme.approved_terms = None
    elif change == "ambiguous_name":
        knowledge["schemes"].append({**knowledge["schemes"][0], "id": CATALOGUE_ID[:-1] + "4"})
    elif change == "malformed_delimiters":
        scheme.catalogue_scheme_id = TRUNCATED_ID.replace("-", "", 1)
    with pytest.raises(AppError, match="unknown catalogue scheme") as error:
        validate_response(output, config, knowledge)
    assert scheme.scheme_id in str(error.value)
    assert scheme.scheme_name in str(error.value)
    assert scheme.catalogue_scheme_id in str(error.value)


def test_uncatalogued_spoken_offer_is_not_automatically_matched(config, scheme_reference):
    output, knowledge = scheme_reference
    scheme = output.schemes[0]
    scheme.catalogue_scheme_id, scheme.approved_terms, scheme.accuracy = None, None, "not_assessable"
    validated = validate_response(output, config, knowledge)
    assert validated.schemes[0].catalogue_scheme_id is None
    assert validated.schemes[0].approved_terms is None
    assert validated.schemes[0].accuracy == "not_assessable"


def test_valid_reference_keeps_catalogue_authority_over_ai_approved_terms(config, scheme_reference):
    output, knowledge = scheme_reference
    output.schemes[0].catalogue_scheme_id = CATALOGUE_ID
    output.schemes[0].approved_terms = "Model rewritten terms"
    validated = validate_response(output, config, knowledge)
    assert validated.schemes[0].approved_terms == knowledge["schemes"][0]["terms"]


def test_missed_scheme_without_a_corroborating_name_is_not_repaired(config, scheme_reference):
    output, knowledge = scheme_reference
    raw = output.model_dump(mode="json")
    raw["schemes"] = []
    raw["missed_schemes"] = [{
        "missed_scheme_id": "missed-1", "catalogue_scheme_id": TRUNCATED_ID,
        "product_ids": [], "eligibility_status": "eligible", "reason": "Established requirement",
    }]
    output = type(output).model_validate(raw)
    with pytest.raises(AppError, match="unknown applicable catalogue scheme"):
        validate_response(output, config, knowledge)
