"""Offline validation of the original JSON, before any model defaults are applied."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any


def pam_schema() -> dict[str, Any]:
    path = files("memferry").joinpath("data").joinpath("portable-ai-memory.schema.json")
    schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return schema


def validation_errors(data: object) -> list[str]:
    """Return JSON paths and schema failures without printing memory values."""
    from jsonschema import Draft202012Validator, FormatChecker

    validator = Draft202012Validator(pam_schema(), format_checker=FormatChecker())
    errors = []
    for error in validator.iter_errors(data):
        if error.validator == "required":
            message = error.message
        elif error.validator in ("type", "const", "format"):
            message = f"expected {error.validator} {error.validator_value!r}"
        else:
            message = f"does not satisfy {error.validator}"
        errors.append(f"{error.json_path}: {message}")
    return errors
