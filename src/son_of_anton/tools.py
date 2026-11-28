import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from jsonschema import validate

MAX_CHARS = 100_000  # the most text one write may contain
READ_CHARS = 40_000  # the most text one read returns, about 10,000 tokens
MAX_FILE_BYTES = 5_000_000  # larger files are not opened at all


class Taint:
    """Whether this session has read content from outside the user's control.

    Outside content (mail, shared documents, MCP results) can carry text written to steer the
    agent. Once any has been read, the session is tainted: actions the user allowlisted ask
    again. Taint follows the content: a file written during a tainted session is recorded, and
    reading it later taints that session too.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.source = None  # the first outside source read this session, or None
        self.touches = 0  # goes up each time a result carrying outside content is returned
        self.marked = set()
        if self.path and self.path.exists():
            self.marked = set(json.loads(self.path.read_text()).get("marked", []))

    @property
    def active(self):
        return self.source is not None

    def touch(self, source):
        """Record that a result carrying outside content was just returned."""
        self.source = self.source or source
        self.touches += 1

    def mark(self, key):
        """Remember that a file or scratchpad entry holds content from a tainted session."""
        if key not in self.marked:
            self.marked.add(key)
            self._save()

    def clear(self, key):
        if key in self.marked:
            self.marked.discard(key)
            self._save()

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.path.write_text(json.dumps({"marked": sorted(self.marked)}, indent=1))


@dataclass
class Tool:
    """A tool the model can call. The handler receives the arguments as one dict.

    `untrusted` marks a tool whose results come from outside the user's control.
    """

    name: str
    description: str
    schema: dict
    handler: Callable[[dict], Awaitable]
    requires_approval: bool = True
    untrusted: bool = False

    def definition(self):
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


class Registry:
    def __init__(self, approve, timeout=60, auto_approve=(), taint=None, allow_after_untrusted=()):
        self.tools = {}
        self.approve = approve
        self.timeout = timeout
        self.auto_approve = set(auto_approve)
        self.taint = taint or Taint()
        self.allow_after_untrusted = set(allow_after_untrusted)
        self.confirmed = set()  # tools the user said "always" to after the session was tainted
        self.denied = []

    def add(self, tool):
        if tool.name in self.tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self.tools[tool.name] = tool

    async def execute(self, name, arguments):
        try:
            tool = self.tools.get(name)
            if tool is None:
                return {"error": f"Unknown tool: {name}"}
            validate(arguments, tool.schema)
            if tool.requires_approval:
                allowed, reason = name in self.auto_approve, ""
                if (allowed and self.taint.active and name not in self.allow_after_untrusted
                        and name not in self.confirmed):
                    # The allowlist was granted for the user's own requests. After outside
                    # content has been read, what the agent wants may not be the user's wish.
                    allowed = False
                    reason = (f"This session has read content from outside ({self.taint.source}), so "
                              f"{name} needs your confirmation even though it is allowlisted.")
                if not allowed:
                    answer = await (self.approve(name, arguments, reason) if reason
                                    else self.approve(name, arguments))
                    if answer == "always":
                        (self.confirmed if self.taint.active else self.auto_approve).add(name)
                    elif not answer:
                        self.denied.append(name)
                        if reason:
                            return {"error": "Not run: outside content was read this session, so this "
                                             "action needs the user's confirmation and none was given. "
                                             "Do not retry it another way."}
                        return {"error": "Action denied by user. Do not retry it another way."}
            async with asyncio.timeout(self.timeout):
                # The arguments stay one dict: nothing the model sends can become a keyword
                # that changes which tool runs.
                result = await tool.handler(arguments)
            if tool.untrusted:
                self.taint.touch(name)
            return result
        except Exception as exc:  # noqa: BLE001 - tool failures become observations
            return {"error": f"{type(exc).__name__}: {exc}"}


def object_schema(properties, required):
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def read_text(path):
    """The text of a file. PDFs are read with pypdf when it is installed."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"File exceeds {MAX_FILE_BYTES // 1_000_000} MB")
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("Reading PDFs needs pypdf: pip install 'son-of-anton[pdf]'") from None
        pages = PdfReader(str(path)).pages
        return "\n".join(f"[page {n}]\n{page.extract_text() or ''}" for n, page in enumerate(pages, 1))
    return path.read_text(errors="replace")


def local_tools(registry, workspace):
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)

    def safe(path):
        target = (root / path).resolve()
        if not target.is_relative_to(root):
            raise ValueError("Path escapes workspace")
        if any(part.startswith(".") for part in target.relative_to(root).parts):
            raise ValueError("Hidden paths are not accessible")
        return target

    taint = registry.taint

    def relative(target):
        return str(target.relative_to(root))

    def written(target, replaced=False):
        """A file written in a tainted session carries that taint; a clean rewrite clears it."""
        if taint.active:
            taint.mark(relative(target))
        elif replaced:
            taint.clear(relative(target))

    def visible_files(start):
        """Every readable file under start, skipping hidden names and links that leave the workspace."""
        for path in sorted(start.rglob("*")):
            relative = path.relative_to(root).parts
            if any(part.startswith(".") for part in relative) or not path.is_file():
                continue
            if path.resolve().is_relative_to(root):
                yield path

    async def list_files(args):
        start = safe(args.get("path", "."))
        if args.get("recursive"):
            names = [str(p.relative_to(root)) for p in visible_files(start)]
        else:
            names = sorted(
                p.name + ("/" if p.is_dir() else "")
                for p in start.iterdir()
                if not p.name.startswith(".")
            )
        return names[:1000]

    async def read_file(args):
        target = safe(args["path"])
        lines = read_text(target).splitlines()
        if relative(target) in taint.marked:
            taint.touch(f"{relative(target)}, a file written after outside content was read")
        first = max(args.get("start_line", 1), 1)
        chunk, size = [], 0
        for line in lines[first - 1 : first - 1 + args.get("max_lines", 500)]:
            size += len(line) + 1
            if size > READ_CHARS and chunk:
                break
            chunk.append(line)
        last = first + len(chunk) - 1
        more = f" Call again with start_line={last + 1} for the rest." if last < len(lines) else ""
        return {"lines": f"{first}-{last} of {len(lines)}.{more}", "text": "\n".join(chunk)}

    async def search_files(args):
        flags = 0 if args.get("case_sensitive") else re.IGNORECASE
        query = args["query"] if args.get("regex") else re.escape(args["query"])
        pattern, matches = re.compile(query, flags), []
        for path in visible_files(safe(args.get("path", "."))):
            if pattern.search(str(path.relative_to(root))):
                matches.append(f"{path.relative_to(root)}: (the file name matches)")
            try:
                text = read_text(path)
            except Exception:  # noqa: BLE001, S112 - unreadable files are skipped, not fatal
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    if relative(path) in taint.marked:
                        taint.touch(f"{relative(path)}, a file written after outside content was read")
                    matches.append(f"{path.relative_to(root)}:{number}: {line.strip()[:300]}")
                    if len(matches) >= 200:
                        return {"matches": matches, "note": "Stopped at 200 matches. Narrow the query."}
        return {"matches": matches}

    def check_size(content):
        if len(content.encode()) > MAX_CHARS:
            raise ValueError(f"Content exceeds {MAX_CHARS // 1000} KB")

    async def write_file(args):
        check_size(args["content"])
        target = safe(args["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(args["content"])
        written(target, replaced=True)
        return {"written": args["path"]}

    async def append_file(args):
        check_size(args["content"])
        target = safe(args["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a") as file:
            file.write(args["content"])
        written(target)
        return {"appended": args["path"]}

    async def edit_file(args):
        target = safe(args["path"])
        text = target.read_text()
        found = text.count(args["old_text"])
        if found != 1:
            raise ValueError(f"old_text must match exactly once; it matches {found} times")
        check_size(args["new_text"])
        target.write_text(text.replace(args["old_text"], args["new_text"], 1))
        written(target)
        return {"edited": args["path"]}

    string, integer, boolean = {"type": "string"}, {"type": "integer", "minimum": 1}, {"type": "boolean"}
    registry.add(Tool(
        "list_files",
        "List files in the workspace. Set recursive to true to include every subfolder.",
        object_schema({"path": string, "recursive": boolean}, []),
        list_files, False,
    ))
    registry.add(Tool(
        "read_file",
        "Read a workspace text or PDF file. Long files come back in parts: use start_line to continue.",
        object_schema({"path": string, "start_line": integer, "max_lines": integer}, ["path"]),
        read_file, False,
    ))
    registry.add(Tool(
        "search_files",
        "Find lines containing a phrase across workspace files, and files whose name contains it. "
        "Returns path:line: text. "
        "Use this before reading whole files.",
        object_schema(
            {"query": string, "path": string, "regex": boolean, "case_sensitive": boolean}, ["query"]
        ),
        search_files, False,
    ))
    registry.add(Tool(
        "write_file",
        "Create or overwrite a workspace text file",
        object_schema({"path": string, "content": string}, ["path", "content"]),
        write_file,
    ))
    registry.add(Tool(
        "append_file",
        "Add text to the end of a workspace file, creating it if needed",
        object_schema({"path": string, "content": string}, ["path", "content"]),
        append_file,
    ))
    registry.add(Tool(
        "edit_file",
        "Replace one passage in a workspace file. old_text must appear exactly once.",
        object_schema(
            {"path": string, "old_text": string, "new_text": string}, ["path", "old_text", "new_text"]
        ),
        edit_file,
    ))


def encode_result(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 400_000 else text[:400_000] + " [truncated]"
