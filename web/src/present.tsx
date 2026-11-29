// A view Son of Anton drew. This file and OpenUI's renderer are loaded on first use.
import "@openuidev/react-ui/components.css";

import { Renderer } from "@openuidev/react-lang";
import React, { useState } from "react";

import { Session, type ToolProps } from "./cards";
import { library } from "./library";

// An interface the model wrote in OpenUI Lang, drawn from a fixed set of components. It can show
// things and suggest a next question. It cannot act: a control that asks him to do something only
// sends a message, which then goes through the same approvals as anything typed.
export default function Present({ parameters, status }: ToolProps) {
  const { outside, ask } = React.useContext(Session);
  const [notice, setNotice] = useState("");
  const [broken, setBroken] = useState(false);
  const [source, setSource] = useState(false);
  const program: string = parameters?.ui ?? "";

  const onAction = (event: any) => {
    if (outside) {
      // After outside content, what is drawn may have been shaped by it. Its controls do nothing.
      setNotice("Controls in this view are switched off, because this session has read content from outside.");
      return;
    }
    if (event?.type === "continue_conversation" && event.humanFriendlyMessage) {
      ask(String(event.humanFriendlyMessage).slice(0, 500));
    } else if (event?.type === "open_url" && event.params?.url) {
      const url = String(event.params.url);
      if (/^https?:\/\//i.test(url) && window.confirm(`Open this address in a new tab?\n\n${url}`)) {
        window.open(url, "_blank", "noopener,noreferrer");
      }
    }
  };

  return (
    <div className="soa-present">
      {broken ? (
        <pre className="soa-pre">{program}</pre>
      ) : (
        <Renderer response={program} library={library} isStreaming={status !== "complete"} onAction={onAction}
                  onError={(errors: any[]) => { if (status === "complete" && errors?.length && !program.includes("root")) setBroken(true); }} />
      )}
      <div className="soa-present-foot">
        <span>{broken ? "He tried to draw this view, but the program was not valid, so it is shown as written." : "Drawn by Son of Anton with OpenUI"}</span>
        {broken ? null : <button className="soa-link" onClick={() => setSource(!source)}>{source ? "Hide source" : "Show source"}</button>}
      </div>
      {source && !broken ? <pre className="soa-pre">{program}</pre> : null}
      {outside ? <div className="soa-present-note">Drawn after reading outside content. It is for reading only.</div> : null}
      {notice ? <div className="soa-alert">{notice}</div> : null}
    </div>
  );
}
