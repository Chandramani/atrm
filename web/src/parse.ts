// What Son of Anton sends back for a tool call, taken apart for display.

export type Parsed = {
  outside: boolean; // came from outside the user's control
  source: string;
  failed: boolean;
  error: string;
  text: string; // the content, without the outside-content wrapper
  data: any; // the content parsed as JSON, when it is JSON
  quarantined: boolean; // a reader's summary stands in for the original
  offloaded: boolean; // the bulk was saved to the scratchpad
};

const WRAPPER = /^<untrusted id="[0-9a-f]+" source="([^"]*)">\n([\s\S]*)\n<\/untrusted id="[0-9a-f]+">/;

export function parseResult(result: string | undefined): Parsed {
  let text = result ?? "";
  let outside = false;
  let source = "";
  const wrapped = WRAPPER.exec(text);
  if (wrapped) {
    outside = true;
    source = wrapped[1];
    text = wrapped[2];
  }
  let data: any = null;
  try {
    data = JSON.parse(text);
  } catch {
    data = null;
  }
  const failed = !!data && typeof data === "object" && !Array.isArray(data) && typeof data.error === "string";
  const quarantined =
    !!data && typeof data === "object" && typeof data.summary === "string" && Array.isArray(data.asks_the_reader_to);
  return {
    outside,
    source,
    failed,
    error: failed ? data.error : "",
    text,
    data,
    quarantined,
    offloaded: text.startsWith("[Large result saved to the scratchpad"),
  };
}

export function shorten(value: unknown, limit = 80): string {
  const text = typeof value === "string" ? value : JSON.stringify(value ?? "");
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > limit ? flat.slice(0, limit - 1) + "…" : flat;
}

export function firstLines(text: string, count: number): { shown: string; more: number } {
  const lines = text.split("\n");
  return { shown: lines.slice(0, count).join("\n"), more: Math.max(lines.length - count, 0) };
}
