"""Common base class of the models and readable validation messages."""

import json
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

Identifier = Annotated[str, Field(min_length=1)]


class DataError(ValueError):
    """Invalid input data; the message is shown to the user."""


class StrictModel(BaseModel):
    """Immutable model without unknown fields and without implicit type conversion.

    Strict mode is essential: a pin number written as ``01`` without quotes must be reported and not
    silently converted to ``1``.
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)

    @classmethod
    def from_plain(cls, data: Any, source: str) -> Self:
        """Validate parsed JSON, YAML or TOML and raise DataError with a readable message."""
        try:
            return cls.model_validate_json(json.dumps(data, ensure_ascii=False))
        except ValidationError as exc:
            raise DataError(f"{source}: {describe_errors(exc)}") from exc
        except (TypeError, ValueError, RecursionError) as exc:  # not serializable by json.dumps
            raise DataError(f"{source}: unsupported value: {exc}") from exc


def describe_errors(exc: ValidationError) -> str:
    """Convert a pydantic error to one message per problem: ``pins.0.number: ...``."""
    lines = []
    for error in exc.errors(include_url=False):
        where = ".".join(str(part) for part in error["loc"]) or "(root)"
        hint = " (write the value in quotes)" if error["type"] == "string_type" else ""
        lines.append(f"{where}: {error['msg'].removeprefix('Value error, ')}{hint}")
    return "; ".join(lines)
