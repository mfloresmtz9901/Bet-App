import json
from http import HTTPStatus
from urllib.error import HTTPError
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request
from urllib.request import urlopen

from django.core.management.base import CommandError

API_URL = "https://v3.football.api-sports.io"


class TransientProviderError(CommandError):
    pass


def fetch(api_key, endpoint, *, request_timeout=30, **filters):
    url = f"{API_URL}/{endpoint}"
    if filters:
        url = f"{url}?{urlencode(filters)}"
    request = Request(url, headers={"x-apisports-key": api_key})  # noqa: S310
    try:
        with urlopen(request, timeout=request_timeout) as response:  # noqa: S310
            if response.status == HTTPStatus.NO_CONTENT:
                return []
            payload = json.load(response)
    except HTTPError as exc:
        msg = f"API-Football /{endpoint} returned HTTP {exc.code}."
        error = (
            TransientProviderError
            if exc.code == HTTPStatus.TOO_MANY_REQUESTS
            or exc.code >= HTTPStatus.INTERNAL_SERVER_ERROR
            else CommandError
        )
        raise error(msg) from exc
    except (URLError, TimeoutError) as exc:
        msg = f"Could not read API-Football /{endpoint}: {type(exc).__name__}."
        raise TransientProviderError(msg) from exc
    except ValueError as exc:
        msg = f"Could not read API-Football /{endpoint}: {type(exc).__name__}."
        raise CommandError(msg) from exc

    if (
        not isinstance(payload, dict)
        or payload.get("errors")
        or not isinstance(payload.get("response"), list)
    ):
        msg = f"API-Football rejected /{endpoint} or returned an invalid response."
        raise CommandError(msg)
    if payload.get("paging", {}).get("total", 1) > 1:
        msg = f"API-Football returned multiple pages for /{endpoint}."
        raise CommandError(msg)
    return payload["response"]
