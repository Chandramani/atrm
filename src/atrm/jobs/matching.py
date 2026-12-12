"""Conservative literal evidence matching, not model judgment or a fit probability."""

import json
from datetime import UTC, datetime

from .contracts import FIELDS, term_match


def values(observations, field):
    found = {}
    for observed in observations:
        value = observed["job"].get(field)
        if value is not None and value != "" and value != []:
            found.setdefault(json.dumps(value, sort_keys=True).casefold(), value)
    return list(found.values())


def assess(vacancy, career):
    observed = vacancy["observations"]
    current = {field: values(observed, field) for field in FIELDS}
    conflicts = [field for field, options in current.items() if len(options) > 1]
    constraints = []

    def check(label, fields, predicate):
        state = "conflict" if any(field in conflicts for field in fields) else (
            "unknown" if any(not current[field] for field in fields) else (
                "pass" if predicate({field: current[field][0] for field in fields}) else "fail"))
        constraints.append({"constraint": label, "state": state,
                            "observed": {field: current[field] for field in fields}})

    required = career["required"]
    for key, field in (("countries", "countries"), ("work_arrangements", "work_arrangement"), ("seniority", "seniority")):
        if required.get(key):
            allowed = {s.casefold() for s in required[key]}
            check(key, [field], lambda data, f=field, a=allowed: (
                bool(a & {s.casefold() for s in data[f]}) or "worldwide" in {s.casefold() for s in data[f]}
                if f == "countries" else data[f].casefold() in a))
    if "salary_min" in required:
        # A maximum is an opportunity range, not an offer. Do not convert currencies or units.
        fields = ["salary_max", "currency", "salary_period"]
        if any(f in conflicts for f in fields):
            state = "conflict"
        elif any(not current[f] for f in fields) or current["currency"][0].upper() != required["currency"] or current["salary_period"][0].casefold() != "year":
            state = "unknown"
        else:
            state = "pass" if current["salary_max"][0] >= required["salary_min"] else "fail"
        constraints.append({"constraint": "annual_salary_range", "state": state,
                            "observed": {f: current[f] for f in fields}})
    check("posting_open", ["closed"], lambda data: not data["closed"])
    support = []
    seen = set()
    for record in career["evidence"]:
        for term in record["terms"]:
            for source in observed:
                description = source["job"].get("description", "")
                match = term_match(term, description)
                key = (record["id"], term.casefold(), source["snapshot_id"])
                if match and key not in seen:
                    seen.add(key)
                    support.append({"term": term, "career_evidence_id": record["id"],
                                    "career_evidence": record["text"], "source": source["source"],
                                    "snapshot_id": source["snapshot_id"], "job_url": source["job"]["url"],
                                    "job_excerpt": description[max(0, match.start()-60):match.end()+100]})
    unknowns = [field for field in ("title", "company", "description") if not current[field]]
    states = {c["state"] for c in constraints}
    verdict = "mismatch" if "fail" in states else (
        "needs_review" if states & {"unknown", "conflict"} or conflicts or unknowns or not support else "consider")
    titles = current["title"]
    title_overlap = any(term_match(title, title_value) for title in career["target_titles"] for title_value in titles)
    return {"id": vacancy["id"], "stage": vacancy["stage"], "reason": vacancy["reason"],
            "titles": titles, "companies": current["company"], "verdict": verdict,
            "constraints": constraints, "unknown_fields": unknowns, "conflicting_fields": conflicts,
            "evidence_matches": support, "target_title_overlap": title_overlap,
            "sources": [{k: v for k, v in item.items() if k != "job"} | {"url": item["job"]["url"], "message_ids": item["job"].get("message_ids", []),
                         **{k: item["job"][k] for k in ("attribution", "application_url", "provider_job_id") if k in item["job"]}} for item in observed],
            "verification": "imported observations only; no current posting or employer verification"}


def shortlist(store, *, now=None):
    career = store.get_profile()
    sources = store.sources()
    # Latest reported observation per source; source history remains available separately.
    latest = {}
    for source in sorted(sources, key=lambda s: datetime.fromisoformat(s["retrieved_at"])):
        latest[source["source"]] = source
    incomplete = [s["source"] for s in latest.values() if s["status"] != "ok" or s["warnings"] or s["filters_dropped"]]
    inventory = store.vacancies()
    observed_now = now or datetime.now(UTC)
    def expired(job):
        observations = [o for o in job["observations"] if o["job"].get("provider") == "himalayas"]
        if not observations:
            return False
        latest_observation = max(observations, key=lambda o: datetime.fromisoformat(o["retrieved_at"]))
        expires = latest_observation["job"].get("expires_at")
        return bool(expires and datetime.fromisoformat(expires) <= observed_now)
    expired_ids = {job["id"] for job in inventory if expired(job)}
    jobs = [assess(job, career["profile"]) for job in inventory
            if job["stage"] not in ("rejected", "closed") and job["id"] not in expired_ids]
    order = {"consider": 0, "needs_review": 1, "mismatch": 2}
    jobs.sort(key=lambda j: (order[j["verdict"]], -int(j["target_title_overlap"]),
                             -len({m["term"].casefold() for m in j["evidence_matches"]}), j["id"]))
    return {"profile_revision": career["revision"], "discovery_status": "not_started" if not sources else (
                "incomplete" if incomplete else "imported_snapshots_only"),
            "incomplete_sources": incomplete, "sources": list(latest.values()), "jobs": jobs,
            "archived_jobs": sum(j["stage"] in ("rejected", "closed") for j in inventory),
            "expired_jobs": len(expired_ids),
            "method": "literal evidence overlap and declared constraints; not a semantic fit score",
            "effects": "local observations and tracking only; no applications or outreach"}
