"""Validated host profile and source snapshots. No network or instruction execution."""

import hashlib
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit, urlunsplit

KINDS = ("linkedin_browser", "public_jobs", "linkedin_alerts", "himalayas", "company_careers")
STATUSES = ("ok", "partial", "failed", "expired", "throttled", "unavailable")
STAGES = ("new", "interested", "rejected", "applied", "interview", "closed")
FIELDS = ("title", "company", "description", "countries", "work_arrangement", "seniority",
          "salary_min", "salary_max", "currency", "salary_period", "closed")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def string(value, label, limit=40000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"{label} must be non-empty text, at most {limit} characters")
    return value.strip()


def strings(value, label):
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError(f"{label} must be a list of at most 100 strings")
    return [string(v, label, 200) for v in value]


def timestamp(value):
    value = string(value, "retrieved_at", 80)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("retrieved_at must include a timezone")
    return parsed.astimezone(UTC).isoformat()


def url(value):
    value = string(value, "URL", 4000)
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Job URLs must use http(s), with a host and no credentials")
    return value


def linkedin_id(value):
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower()
    if host != "linkedin.com" and not host.endswith(".linkedin.com"):
        return None
    match = re.search(r"/jobs/view/(\d+)(?:/|$)", parsed.path)
    candidate = match[1] if match else (parse_qs(parsed.query).get("currentJobId") or [""])[0]
    return candidate if candidate.isdigit() else None


def canonical(value):
    parsed = urlsplit(url(value))
    # Arbitrary query parameters can identify different vacancies; do not strip them.
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), parsed.query, ""))


def term_match(term, text):
    return re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text, re.I)


def profile(value):
    if not isinstance(value, dict) or set(value) - {"target_titles", "required", "evidence"}:
        raise ValueError("Career profile must contain only target_titles, required and evidence")
    required = value.get("required", {})
    if not isinstance(required, dict) or set(required) - {"countries", "work_arrangements", "seniority", "salary_min", "currency"}:
        raise ValueError("Unknown or invalid profile constraints")
    checked = {k: strings(required[k], k) for k in ("countries", "work_arrangements", "seniority") if k in required}
    if "salary_min" in required:
        if type(required["salary_min"]) is not int or required["salary_min"] < 0:
            raise ValueError("salary_min must be a non-negative annual amount")
        checked.update(salary_min=required["salary_min"], currency=string(required.get("currency"), "currency", 10).upper())
    evidence = value.get("evidence", [])
    if not isinstance(evidence, list) or len(evidence) > 100:
        raise ValueError("evidence must be a list of at most 100 career records")
    records, ids = [], set()
    for record in evidence:
        if not isinstance(record, dict):
            raise ValueError("Each career evidence record must be an object")
        identifier = string(record.get("id"), "evidence id", 100)
        if identifier in ids:
            raise ValueError("Career evidence IDs must be unique")
        ids.add(identifier)
        body = string(record.get("text"), "career evidence")
        terms = strings(record.get("terms", []), "evidence terms")
        if any(not term_match(term, body) for term in terms):
            raise ValueError("Every evidence term must occur in its career evidence text")
        records.append({"id": identifier, "text": body, "terms": terms})
    return {"target_titles": strings(value.get("target_titles", []), "target_titles"),
            "required": checked, "evidence": records}


def posting(value):
    if not isinstance(value, dict):
        raise ValueError("Each job must be an object")
    result = {"url": url(value.get("url"))}
    if value.get("provider_job_id"):
        if value.get("provider") != "himalayas":
            raise ValueError("Unknown provider identity namespace")
        result.update(provider="himalayas", provider_job_id=string(value["provider_job_id"], "provider job id", 1000))
    if value.get("expires_at"):
        result["expires_at"] = timestamp(value["expires_at"])
    if value.get("application_url"):
        result["application_url"] = url(value["application_url"])
    if "attribution" in value:
        item = value["attribution"]
        if not isinstance(item, dict):
            raise ValueError("attribution must be an object")
        result["attribution"] = {"name": string(item.get("name"), "attribution", 200), "url": url(item.get("url"))}
    if value.get("employer_url"):
        result["employer_url"] = url(value["employer_url"])
    if "message_ids" in value:
        result["message_ids"] = strings(value["message_ids"], "message_ids")
    for field in FIELDS:
        item = value.get(field)
        if item is None:
            continue
        if field == "countries":
            item = strings(item, field)
        elif field in ("salary_min", "salary_max"):
            if type(item) is not int or item < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        elif field == "closed":
            if type(item) is not bool:
                raise ValueError("closed must be a boolean")
        else:
            item = string(item, field, 40000 if field == "description" else 300)
        result[field] = item
    if result.get("salary_min", 0) > result.get("salary_max", float("inf")):
        raise ValueError("salary_min exceeds salary_max")
    return result


def aliases(job):
    keys = ({"himalayas:" + job["provider_job_id"]} if job.get("provider") == "himalayas"
            else {"url:" + canonical(job["url"])})
    identifier = linkedin_id(job["url"])
    if identifier:
        keys.add("linkedin:" + identifier)
    if job.get("employer_url"):
        keys.add("url:" + canonical(job["employer_url"]))
    return sorted(keys)


class AlertLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.extend(v for k, v in attrs if k == "href" and v)


def alert_jobs(messages):
    """Extract LinkedIn vacancy identifiers, not inferred descriptions or employers."""
    if not isinstance(messages, list) or len(messages) > 100:
        raise ValueError("Alert messages must be a list of at most 100 entries")
    jobs = {}
    for message in messages:
        if not isinstance(message, dict):
            raise ValueError("Each alert message must be an object")
        string(message.get("id"), "alert message id", 200)
        parser = AlertLinks()
        parser.feed(str(message.get("html", "")))
        links = parser.links + re.findall(r'https?://[^\s<>"\']+', str(message.get("text", "")))
        for link in links:
            identifier = linkedin_id(link.rstrip(".,;)"))
            if identifier:
                entry = jobs.setdefault(identifier, {"url": f"https://www.linkedin.com/jobs/view/{identifier}/", "message_ids": []})
                if message["id"] not in entry["message_ids"]:
                    entry["message_ids"].append(message["id"])
    return list(jobs.values())


def snapshot(value):
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1:
        raise ValueError("Expected job source snapshot version 1")
    if value.get("kind") not in KINDS or value.get("status") not in STATUSES:
        raise ValueError("Unknown source kind or status")
    result = {"source": string(value.get("source"), "source", 100), "kind": value["kind"],
              "status": value["status"], "retrieved_at": timestamp(value.get("retrieved_at")),
              "evidence_type": string(value.get("evidence_type"), "evidence_type", 100),
              "warnings": strings(value.get("warnings", []), "warnings"),
              "filters_dropped": strings(value.get("filters_dropped", []), "filters_dropped")}
    if result["evidence_type"] not in ("authored_fixture", "imported_snapshot"):
        raise ValueError("evidence_type must distinguish authored_fixture from imported_snapshot")
    if "messages" in value and value.get("jobs"):
        raise ValueError("Use raw alert messages or normalized jobs, not both")
    items = alert_jobs(value["messages"]) if value["kind"] == "linkedin_alerts" and "messages" in value else value.get("jobs", [])
    if not isinstance(items, list) or len(items) > 500:
        raise ValueError("A snapshot may contain at most 500 jobs")
    if result["status"] in ("failed", "expired", "throttled", "unavailable") and items:
        raise ValueError("A failed source cannot claim a successful job list; use partial instead")
    for field in ("pagination", "provider_meta"):
        if field in value:
            if not isinstance(value[field], dict):
                raise ValueError(f"{field} must be an object")
            result[field] = value[field]
    if value["kind"] == "linkedin_alerts" and value.get("messages") and not items and result["status"] == "ok":
        result["status"] = "partial"
        result["warnings"].append("No recognized LinkedIn vacancy links; the alert format may be unsupported")
    result["jobs"] = [posting(v) for v in items]
    result["snapshot_id"] = digest(value)
    return result
