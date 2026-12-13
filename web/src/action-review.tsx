// Exact effect preview shared by chat approvals and direct grant inspection.
export function GoogleActionReview({ operation, payload }: { operation: string; payload: any }) {
  let value = payload;
  if (typeof value === "string") { try { value = JSON.parse(value); } catch { value = {}; } }
  const p = value ?? {};
  const labels: Record<string, string> = {calendar_create: "Create Calendar event", calendar_update: "Update Calendar event", calendar_cancel: "Cancel Calendar event", drive_create: p.folder ? "Create Drive folder" : "Create Drive file", drive_update: "Replace Drive file", drive_trash: "Trash Drive file or folder"};
  const calendar = operation?.startsWith("calendar_");
  return <section className="google-effect-review"><h3>{labels[operation] ?? operation}</h3>
    {(p.title || p.name) && <p><strong>{p.title ?? p.name}</strong></p>}
    <p>This uses the connected Google account. Account and workspace identity are bound internally; verify the intended account in Connections.</p>
    {calendar ? <><p>Calendar destination: <strong>{p.calendar_id}</strong></p>{p.start && <p>Start: {p.start.replace("T", " ")}<br />End: {p.end?.replace("T", " ")}</p>}
      {p.attendees && <p>{operation === "calendar_update" ? "Complete replacement attendee list" : "Attendees"}: {p.attendees.length ? p.attendees.join(", ") : "No attendees"}</p>}
      <p><strong>Attendee notification request: {p.send_updates}</strong></p>
      {operation === "calendar_update" && <p>Only listed fields change. Omitted description/location fields are preserved. The exact event etag is required.</p>}
      {operation === "calendar_cancel" && <p className="atrm-warning-line">This cancels the selected event. Review its identity and notification choice; it is an external effect.</p>}
      {p.location && <p>Location: {p.location}</p>}{p.description !== undefined && <><h4>Description</h4><pre className="atrm-pre">{p.description}</pre></>}
    </> : <><p>Destination: {operation === "drive_create" ? p.parent_id ? "Selected Drive folder" : "My Drive root (connected account)" : "Selected app-accessible Drive file/folder"}</p>
      {p.parent_id && <a href={`https://drive.google.com/drive/folders/${encodeURIComponent(p.parent_id)}`} target="_blank" rel="noopener noreferrer">Inspect destination folder in Drive ↗</a>}
      {p.file_id && <a href={`https://drive.google.com/file/d/${encodeURIComponent(p.file_id)}/view`} target="_blank" rel="noopener noreferrer">Inspect target in Drive ↗</a>}
      {p.mime_type && <p>Content type: {p.mime_type}</p>}
      {operation === "drive_create" && <p>Destination permissions apply. This operation does not separately share the file.</p>}
      {operation === "drive_update" && <p className="atrm-warning-line">Full file content and name replacement. Concurrent edits are not protected; do not use for collaborative files.</p>}
      {operation === "drive_trash" && <p className="atrm-warning-line">Recoverable trash, not permanent deletion. Trashing a folder also affects its contents.</p>}
      {p.content !== undefined && <><h4>Complete content to write</h4><pre className="atrm-pre">{p.content || (p.folder ? "Empty folder" : "Empty content")}</pre></>}
    </>}
    <details><summary>Exact destination references, preconditions and payload</summary><pre className="atrm-pre">{JSON.stringify(p, null, 2)}</pre></details>
  </section>;
}
