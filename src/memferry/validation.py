"""Offline validation of the original JSON, before any model defaults are applied."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any, get_args

from memferry.schema import PROFILE_VERSION, SECTION_OF_TYPE, Method, SourceRef


def pam_schema() -> dict[str, Any]:
    path = files("memferry").joinpath("data").joinpath("portable-ai-memory.schema.json")
    schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return schema


def _check(data: object, schema: dict[str, Any], prefix: str = "") -> list[str]:
    from jsonschema import Draft202012Validator, FormatChecker

    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    errors = []
    for error in validator.iter_errors(data):
        if error.validator == "required":
            message = error.message
        elif error.validator in ("type", "const", "format"):
            message = f"expected {error.validator} {error.validator_value!r}"
        else:
            message = f"does not satisfy {error.validator}"
        path = prefix + error.json_path[1:] if prefix else error.json_path
        errors.append(f"{path}: {message}")
    return errors


def validation_errors(data: object) -> list[str]:
    """Check the raw interchange format before checking optional memferry extensions."""
    errors = _check(data, pam_schema())
    if errors or not isinstance(data, dict):
        return errors

    for i, memory in enumerate(data["memories"]):
        metadata = memory.get("metadata") or {}
        if "memferry" not in metadata:
            continue
        section = SECTION_OF_TYPE[memory["type"]]
        profile = {
            "type": "object",
            "required": ["profile_version", "section", "method", "mentions", "sources"],
            "properties": {
                "profile_version": {"const": PROFILE_VERSION},
                "section": {"const": section},
                "method": {"enum": list(get_args(Method))},
                "mentions": {"type": "integer", "minimum": 1},
                "sources": {"type": "array", "items": SourceRef.model_json_schema()},
                "terms": {"type": "array", "items": {"type": "string"}},
            },
        }
        path = f"$.memories[{i}].metadata.memferry"
        errors.extend(_check(metadata["memferry"], profile, path))
    return errors
