"""HTTP error translation shared by log and metrics queries."""

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import HTTPException
from pydantic import ValidationError

from .registry import ServiceNotFoundError


def _query_validation_error(exc: ValidationError) -> HTTPException:
    errors = exc.errors(include_url=False)
    for item in errors:
        context = item.get("ctx")
        if context and "error" in context:
            item["ctx"] = {**context, "error": str(context["error"])}
    return HTTPException(status_code=422, detail=errors)


@contextmanager
def _provider_errors(
    *, not_configured: type[Exception], invalid: type[Exception], unavailable: type[Exception]
) -> Iterator[None]:
    try:
        yield
    except ServiceNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except not_configured as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except invalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except unavailable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
