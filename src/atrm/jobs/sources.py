"""Read-only source adapters. Injected clients keep all contract tests offline."""

import base64
import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..google import GMAIL, header
from ..safety import visible_text
from .contracts import alert_jobs, digest, posting, string, strings, url

HIMALAYAS_SEARCH = "https://himalayas.app/jobs/api/search"
ADAPTER_VERSION = "job-sources-v1"


def source_artifact():
    """Bind resumes to these implementation files, not just a manually maintained tag."""
    root = Path(__file__).parent
    names = ("sources.py", "contracts.py", "collection.py", "store.py", "source_runtime.py", "../google.py")
    return digest({name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names})


class SourceFailure(Exception):
    def __init__(self, status="failed", code="source_failed", retry_after=None, http_status=None):
        super().__init__(code)
        self.status, self.code, self.retry_after = status, code, retry_after
        self.http_status = http_status

    def metadata(self):
        return {"status": self.status, "code": self.code, "retry_after": self.retry_after, "http_status": self.http_status}


@dataclass
class Operation:
    kind: str
    arguments: dict
    page: bool = False


def failure(error):
    if isinstance(error, SourceFailure):
        return error
    status = getattr(error, "status", None)
    if type(error).__name__ == "LoginRequired" or status == 401:
        return SourceFailure("expired", "authentication_required", http_status=status)
    if status == 429:
        return SourceFailure("throttled", "rate_limited", getattr(error, "retry_after", None), http_status=status)
    if status == 404:
        return SourceFailure("failed", "not_found", http_status=status)
    if status in (400, 403):
        return SourceFailure("failed", "invalid_request" if status == 400 else "permission_denied", http_status=status)
    return SourceFailure("unavailable", "source_unavailable", http_status=status)


class Himalayas:
    kind = "himalayas"

    def __init__(self, get, query):
        if not isinstance(query, dict) or set(query) - {"keyword", "country", "seniority", "employment_type", "company", "sort"}:
            raise ValueError("Unsupported Himalayas search parameters")
        self.query = {k: string(v, k, 200) for k, v in query.items()}
        if not self.query.get("keyword"):
            raise ValueError("Himalayas requires an explicit keyword")
        self.get = get
        self.binding = {"adapter": ADAPTER_VERSION, "code_artifact": source_artifact(), "endpoint": HIMALAYAS_SEARCH, "query": self.query}

    def operation(self, state):
        return Operation("search", {"page": state.get("page", 1)}, page=True)

    async def fetch(self, operation):
        params = {("q" if k == "keyword" else k): v for k, v in self.query.items()}
        return await self.get(HIMALAYAS_SEARCH, params={**params, **operation.arguments})

    def consume(self, state, operation, raw, now):
        if not isinstance(raw, dict) or raw.get("error") or not isinstance(raw.get("jobs"), list):
            raise SourceFailure(code="invalid_response")
        if len(raw["jobs"]) > 500:
            raise SourceFailure(code="response_too_large")
        seen, rows, warnings = set(state.get("seen", [])), [], []
        before = len(seen)
        for item in raw["jobs"]:
            try:
                identity = string(item["guid"], "Himalayas guid", 1000)
                if identity in seen:
                    continue
                seen.add(identity)
                job, notes = himalayas_job(item, now)
                rows.append(job)
                warnings.extend(notes)
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
                warnings.append("invalid_job_record")
        if raw.get("warnings"):
            warnings.append("provider_warnings_present")
        dropped = strings(raw.get("filters_dropped", []), "filters_dropped")
        repeated = bool(raw["jobs"]) and len(seen) == before
        if repeated:
            warnings.append("repeated_search_page")
        # A short page or estimated totalCount is not proof the search ended.
        done = not raw["jobs"] or repeated
        next_state = {"page": operation.arguments["page"] + 1, "seen": sorted(seen)}
        return {"state": next_state, "jobs": rows, "warnings": warnings, "done": done, "filters_dropped": dropped,
                "pagination": {"next_page": None if done else next_state["page"],
                               "reason": "repeated_page" if repeated else "empty_page" if done else "more_pages"}}


def himalayas_url(value):
    value = url(value)
    parsed = urlsplit(value)
    if parsed.scheme != "https" or parsed.hostname != "himalayas.app" or not parsed.path.startswith("/companies/"):
        raise ValueError("Expected a Himalayas job guid URL")
    if "/jobs/" not in parsed.path or parsed.port not in (None, 443):
        raise ValueError("Expected a Himalayas job URL")
    return value


def himalayas_job(raw, now):
    identifier = string(raw["guid"], "Himalayas guid", 1000)
    if identifier.startswith("/"):
        link = himalayas_url("https://himalayas.app" + identifier)
    elif identifier.startswith("https://"):
        link = himalayas_url(identifier)
    else:
        # The published schema also documents opaque guid strings. Do not invent a job-page URL.
        link = url(raw.get("applicationLink"))
    result = {"url": link, "provider": "himalayas", "provider_job_id": identifier,
              "attribution": {"name": "Himalayas", "url": "https://himalayas.app"}}
    warnings = []
    for original, field in (("title", "title"), ("companyName", "company"), ("currency", "currency")):
        if raw.get(original):
            result[field] = string(raw[original], field, 300)
    if raw.get("description"):
        description, hidden = visible_text(string(raw["description"], "description", 500000))
        if description.strip():
            result["description"] = description[:40000]
        if hidden or len(description) > 40000:
            warnings.append("description_hidden_or_truncated")
    # Do not infer that an absent restriction means worldwide, or ignore timezone limits.
    locations, timezones = raw.get("locationRestrictions"), raw.get("timezoneRestrictions")
    if isinstance(locations, list) and timezones == []:
        countries = [item["name"] if isinstance(item, dict) else item for item in locations]
        result["countries"] = strings(countries, "locationRestrictions") if countries else ["Worldwide"]
    elif timezones:
        warnings.append("timezone_eligibility_not_evaluated")
    if isinstance(raw.get("seniority"), str) and raw["seniority"].strip():
        result["seniority"] = raw["seniority"].lower()
    elif isinstance(raw.get("seniority"), list) and len(raw["seniority"]) == 1:
        result["seniority"] = string(raw["seniority"][0], "seniority", 100).lower()
    result["work_arrangement"] = "remote"  # the remote-job endpoint, not worldwide eligibility
    period = raw.get("salaryPeriod")
    if isinstance(period, str):
        result["salary_period"] = "year" if period.lower() == "annual" else period.lower()
    for original, field in (("minSalary", "salary_min"), ("maxSalary", "salary_max")):
        amount = raw.get(original)
        if type(amount) is int and amount >= 0:
            result[field] = amount
    if type(raw.get("expiryDate")) in (int, float):
        expires = datetime.fromtimestamp(raw["expiryDate"], UTC)
        result["closed"] = expires <= datetime.fromisoformat(now)
        result["expires_at"] = expires.isoformat()
    if raw.get("applicationLink"):
        result["application_url"] = url(raw["applicationLink"])  # unchanged; never fetched
    return posting(result), warnings


class GmailAlerts:
    kind = "linkedin_alerts"

    def __init__(self, get, *, labels, scope, account_binding):
        self.labels = strings(labels, "Gmail label IDs")
        if not isinstance(scope, str):
            raise ValueError("Gmail scope must be configured text, not silently omitted")
        self.scope = scope.strip()
        if not self.labels:
            raise ValueError("Gmail collection requires explicit label IDs")
        self.account_binding = string(account_binding, "Gmail account binding", 200)
        self.get = get
        self.binding = {"adapter": ADAPTER_VERSION, "code_artifact": source_artifact(), "labels": self.labels, "scope": self.scope,
                        "account_binding": self.account_binding}

    def operation(self, state):
        if state.get("pending"):
            return Operation("message", {"id": state["pending"][0]})
        return Operation("list", {"page_token": state.get("page_token")}, page=True)

    async def fetch(self, operation):
        if operation.kind == "list":
            params = {"labelIds": self.labels, "maxResults": 25, "includeSpamTrash": False}
            if self.scope:
                params["q"] = self.scope  # configured host scope; no provider/model query fragments
            if operation.arguments["page_token"]:
                params["pageToken"] = operation.arguments["page_token"]
            return await self.get(GMAIL + "/messages", params=params)
        identifier = operation.arguments["id"]
        return await self.get(GMAIL + "/messages/" + quote(identifier, safe=""), params={"format": "full"})

    def consume(self, state, operation, raw, now):
        if not isinstance(raw, dict) or raw.get("error"):
            raise SourceFailure(code="invalid_response")
        if operation.kind == "list":
            messages = raw.get("messages", [])
            if not isinstance(messages, list) or len(messages) > 100 or (
                    "messages" not in raw and raw.get("resultSizeEstimate") != 0):
                raise SourceFailure(code="invalid_response")
            seen = set(state.get("seen", []))
            pending = []
            for item in messages:
                identifier = string(item.get("id"), "Gmail message id", 200)
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
                    raise SourceFailure(code="invalid_message_id")
                if identifier not in seen and identifier not in pending:
                    pending.append(identifier)
            token = raw.get("nextPageToken")
            if token is not None:
                token = string(token, "Gmail page token", 4000)
            tokens = state.get("tokens", [])
            repeated = token is not None and token in tokens
            warnings = ["repeated_gmail_page_token"] if repeated else []
            next_state = {"pending": pending, "next_token": None if repeated else token,
                          "page_token": None if repeated else token, "seen": sorted(seen),
                          "tokens": tokens + ([token] if token and not repeated else [])}
            return {"state": next_state, "jobs": [], "warnings": warnings,
                    "done": not pending and (not token or repeated),
                    "pagination": {"pending_messages": len(pending), "more_pages": bool(token) and not repeated}}
        if raw.get("id") != operation.arguments["id"]:
            raise SourceFailure(code="message_identity_mismatch")
        next_state = self.advance(state)
        if not set(self.labels) <= set(raw.get("labelIds", [])):
            return {"state": next_state, "jobs": [], "warnings": ["message_label_scope_changed"],
                    "done": not next_state["pending"] and not next_state.get("next_token")}
        message, warnings = gmail_message(raw)
        jobs = alert_jobs([message])
        if not jobs:
            warnings.append("no_recognized_linkedin_links")
        return {"state": next_state, "jobs": jobs, "warnings": warnings,
                "done": not next_state["pending"] and not next_state.get("next_token")}

    @staticmethod
    def advance(state):
        return {**state, "pending": state["pending"][1:],
                "seen": sorted(set(state.get("seen", [])) | {state["pending"][0]})}

    def recover(self, state, operation, error):
        if operation.kind == "message" and error.code == "not_found":
            next_state = self.advance(state)
            return {"state": next_state, "jobs": [], "warnings": ["listed_message_missing"],
                    "done": not next_state["pending"] and not next_state.get("next_token")}
        return None


def gmail_message(raw):
    plain, rich, warnings = [], [], []
    count = 0

    def walk(part):
        nonlocal count
        count += 1
        if count > 100:
            raise SourceFailure(code="message_too_complex")
        if part.get("filename"):
            return  # no attachments fetched or parsed
        mime = part.get("mimeType")
        data = part.get("body", {}).get("data")
        if data and mime in ("text/plain", "text/html"):
            try:
                text = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True).decode("utf-8", "replace")
            except (ValueError, TypeError):
                raise SourceFailure(code="invalid_message_encoding") from None
            if len(text) > 200000:
                warnings.append("message_text_truncated")
            (plain if mime == "text/plain" else rich).append(text[:200000])
        for child in part.get("parts", []):
            walk(child)

    walk(raw.get("payload", {}))
    return {"id": raw["id"], "subject": header(raw, "Subject"), "from": header(raw, "From"),
            "text": "\n".join(plain), "html": "\n".join(rich)}, warnings
