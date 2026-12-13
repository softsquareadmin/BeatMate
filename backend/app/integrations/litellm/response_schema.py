"""Provider-specific JSON Schema formatting, independent of stored result models."""


def response_json_schema(schema, model):
    result = schema.model_json_schema()
    if not model.startswith("openai/"):
        return result

    def strict(node):
        if isinstance(node, dict):
            # OpenAI strict output requires every property, including nullable
            # fields which remain optional when reading historical reports.
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            node.pop("default", None)
            for key, value in node.items():
                if key in {"properties", "$defs", "definitions", "patternProperties"} and isinstance(value, dict):
                    for child in value.values():
                        strict(child)
                else:
                    strict(value)
        elif isinstance(node, list):
            for value in node:
                strict(value)

    strict(result)
    return result
