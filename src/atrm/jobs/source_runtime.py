"""Explicitly activated read transports. Never signs in or creates a model client."""

from contextlib import AsyncExitStack

import httpx2

from .collection import Collector, plan
from .contracts import digest
from .sources import HIMALAYAS_SEARCH, GmailAlerts, Himalayas, SourceFailure


async def himalayas_get(http, target, params):
    if target != HIMALAYAS_SEARCH:
        raise ValueError("Unexpected Himalayas endpoint")
    async with http.stream("GET", target, params=params, follow_redirects=False) as response:
        if response.status_code != 200:
            status = "throttled" if response.status_code == 429 else "unavailable"
            code = "rate_limited" if response.status_code == 429 else "http_error"
            retry = response.headers.get("retry-after", "")
            raise SourceFailure(status, code, min(int(retry), 86400) if retry.isdigit() and len(retry) <= 6 else None, http_status=response.status_code)
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > 5_000_000:
                raise SourceFailure(code="response_too_large")
        import json

        try:
            return json.loads(body)
        except ValueError:
            raise SourceFailure(code="invalid_response") from None


def unavailable_get(status, code):
    async def get(*args, **kwargs):
        raise SourceFailure(status, code)

    return get


async def collect(args, config, base, workflow):
    return await collect_plan(workflow.read(args.plan), args, config, base, workflow)


async def collect_plan(value, args, config, base, workflow):
    """Shared host entry point for file-based CLI and explicit UI plans."""
    specification = plan(value)
    if not args.live:
        return {"status": "plan_only", "plan": specification,
                "network": "disabled; --live is required for source requests; no sign-in is performed"}
    # This branch is not executed by offline verification. Merely importing it opens nothing.
    from ..cli import google_client

    async with AsyncExitStack() as stack:
        adapters = {}
        for source in specification["sources"]:
            if source["adapter"] == "himalayas":
                http = await stack.enter_async_context(httpx2.AsyncClient(timeout=30, follow_redirects=False))

                async def get(target, params, http=http):
                    return await himalayas_get(http, target, params)

                adapters[source["id"]] = Himalayas(get, source["query"])
            else:
                scope = config.get("google", {}).get("gmail_query", "")
                account = "not-configured"
                get = unavailable_get("unavailable", "google_not_configured")
                try:
                    google = google_client(config, base)
                    if google is not None:
                        stack.push_async_callback(google.http.aclose)
                        saved = google.saved()
                        if saved and "gmail" in google.services():
                            account = digest({"client_id": google.client_id, "refresh_token": saved.get("refresh_token"),
                                              "scope": saved.get("scope")})
                            get = google.get
                        else:
                            get = unavailable_get("expired", "gmail_sign_in_required")
                except Exception:  # noqa: BLE001 - no credentials or keychain details in source errors
                    get = unavailable_get("unavailable", "google_configuration_unavailable")
                adapters[source["id"]] = GmailAlerts(get, labels=source["query"]["label_ids"],
                                                      scope=scope, account_binding=account)
        return await Collector(workflow.database).collect(specification, adapters, args.run, resume=args.resume)
