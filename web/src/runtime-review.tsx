// Shared readable proposal/evidence summary; IDs stay in expandable receipts.
export function RuntimeReview({ review }: { review: any }) {
  const r = review ?? {};
  const counts = (value: any) => value && typeof value === "object" ? Object.entries(value).map(([key, n]) => `${key}: ${n ?? "unknown"}`).join(" · ") : "Not recorded";
  return <section className="runtime-review"><h3>Step-limit proposal</h3>
    <p>Requested: <strong>{r.requested_max_steps ?? "Unknown"}</strong> steps · Effective: <strong>{r.effective_max_steps ?? "Unknown"}</strong> steps</p>
    <p>Recorded baseline: {r.baseline_max_steps ?? "Unknown"} steps · Host ceiling: {r.host_max_steps ?? "Unknown"} steps</p>
    {r.comparison_id && <><p>Baseline contracts — {counts(r.baseline_counts)}</p><p>Proposed contracts — {counts(r.proposed_counts)}</p><p>{r.eligible_for_review === true ? "Complete passing contract evidence is available for exact review." : "Evidence cannot authorize approval."}</p>{r.reason && <p className="atrm-warning-line">{r.reason}</p>}</>}
    <p>These are fixed scripted offline contracts, not live-model quality or proof of improvement. This proposal/review does not activate a profile.</p>
  </section>;
}
