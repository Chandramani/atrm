import asyncio
import fnmatch
import io
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jsonschema import validate

from .revisions import LocalRevisions

MAX_CHARS = 100_000  # the most text one write may contain
READ_CHARS = 40_000  # the most text one read returns, about 10,000 tokens
MAX_FILE_BYTES = 5_000_000  # larger files are not opened at all


class RejectedBeforeWrite(ValueError):  # noqa: N818 - reads as the observed error kind
    """A builtin workspace tool refused its arguments before mutating any user file or data.

    Raised only by host code in `local_tools`, at checks that run before the first mkdir, open or
    write of user data. The "no effect" claim covers user files and data only: internal metadata
    such as the writer's .atrm-write.lock and journal rows may still have been created or touched.
    The registry honours it only for the handlers `local_tools` registered: the same class
    raised by any other handler, and any returned result field, still leaves the effect unknown.
    `shown_as` keeps the observed error text exactly as it was ("ValueError: ...").
    """

    def __init__(self, message, shown_as="ValueError"):
        super().__init__(message)
        self.shown_as = shown_as  # the observed error kind, whoever raised it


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
        self.private = False  # whether the user's own data has been read this session
        self.touches = 0  # goes up each time a result carrying outside content is returned
        self.strict = 0  # goes up when that content is the kind to quarantine: written by others
        self.marked = set()
        self.strict_marked = set()  # imported/exported raw source material still needs quarantine
        if self.path and self.path.exists():
            saved = json.loads(self.path.read_text())
            self.marked = set(saved.get("marked", []))
            self.strict_marked = set(saved.get("strict_marked", [])) & self.marked

    @property
    def active(self):
        return self.source is not None

    def touch(self, source, strict=False):
        """Record that a result carrying outside content was just returned. `strict` marks
        content written by other people, such as a message body, as opposed to a listing."""
        self.source = self.source or source
        self.touches += 1
        self.strict += strict

    def mark(self, key, strict=False):
        """Retain outside provenance; raw source exports also retain quarantine eligibility."""
        changed = key not in self.marked or (strict and key not in self.strict_marked)
        self.marked.add(key)
        if strict:
            self.strict_marked.add(key)
        if changed:
            self._save()

    def clear(self, key):
        if key in self.marked:
            self.marked.discard(key)
            self.strict_marked.discard(key)
            self._save()

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            saved = {"marked": sorted(self.marked)}
            if self.strict_marked:
                saved["strict_marked"] = sorted(self.strict_marked)
            self.path.write_text(json.dumps(saved, indent=1))
            self.path.chmod(0o600)


@dataclass
class Tool:
    """A tool the model can call. The handler receives the arguments as one dict.

    `untrusted` marks a tool whose results come from outside the user's control, `private` one
    whose results are the user's own data, and `network` one that can send what it is given to
    another system. `allowed_hosts`, when set, are the only sites a network tool may be pointed at
    without asking.
    """

    name: str
    description: str
    schema: dict
    handler: Callable[[dict], Awaitable]
    requires_approval: bool = True
    untrusted: bool = False
    private: bool = False
    network: bool = False
    allowed_hosts: tuple | None = None
    quarantine: bool = False  # its results are other people's writing: read them in quarantine
    timeout: float | None = None  # seconds this tool may take; None means the registry's usual limit

    def definition(self):
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


class Registry:
    def __init__(self, approve, timeout=60, auto_approve=(), taint=None, allow_after_untrusted=(),
                 max_actions_after_untrusted=0, egress_max_chars=300, log=None):
        self.tools = {}
        self.approve = approve
        self.timeout = timeout
        self.auto_approve = set(auto_approve)
        self.taint = taint or Taint()
        self.allow_after_untrusted = set(allow_after_untrusted)
        self.confirmed = set()  # tools the user said "always" to after the session was tainted
        self.denied = []
        self.max_actions_after_untrusted = max_actions_after_untrusted
        self.egress_max_chars = egress_max_chars
        self.actions_after_untrusted = 0
        self.scope = None  # name patterns of the only tools usable right now, when a skill sets them
        self.history = list  # returns the session's messages, for working out where values came from
        self.log = log or (lambda *record, **details: None)
        # Called with (name, arguments) after review and approval, just before the handler starts:
        # the last point at which a call is known not to have run.
        self.before_dispatch = None
        # Called with (name, arguments) when a started handler raises, times out or returns an error.
        # The error becomes the observed result, but it is not evidence that nothing happened.
        self.after_unsettled = None
        self.revisions = None  # the workspace's LocalRevisions, once local tools are added
        # Handlers registered by local_tools whose RejectedBeforeWrite is known to precede any user-data write.
        self._rejects_before_write = set()
        self.source_observations = []
        self.operations = None

    def add(self, tool):
        if tool.name in self.tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self.tools[tool.name] = tool

    def in_scope(self, name):
        if name == "drawing_guide":  # the reference for present goes wherever present does
            name = "present"
        return self.scope is None or any(fnmatch.fnmatchcase(name, pattern) for pattern in self.scope)

    def review(self, tool, arguments):
        """(whether it may run without asking, why not, what else to tell the user about it).

        A tool is reviewed when it can change something or send something. The allowlist says
        what the user is content to let run unasked; outside content narrows that.
        """
        from .safety import hosts_in, provenance

        name, taint = tool.name, self.taint
        findings = provenance(arguments, self.history(), self.tools, sending=tool.network)
        allowed = not tool.requires_approval or name in self.auto_approve
        exempt = name in self.allow_after_untrusted or name in self.confirmed
        size = len(json.dumps(arguments))
        reasons = []
        if tool.requires_approval and allowed and taint.active and not exempt:
            # The allowlist was granted for the user's own requests. After outside content has
            # been read, what the agent wants may not be the user's wish.
            reasons.append(f"This session has read content from outside ({taint.source}), so {name} "
                           "needs your confirmation even though it is allowlisted.")
        if tool.network and taint.active and taint.private and not exempt:
            reasons.append(f"{name} can send data to another system, and this session has read both "
                           f"your private data and content from outside ({taint.source}).")
        if tool.network and taint.active and size > self.egress_max_chars and not exempt:
            reasons.append(f"{name} would send {size:,} characters out after outside content was read.")
        if tool.network and tool.allowed_hosts is not None:
            elsewhere = [h for h in hosts_in(arguments)
                         if not any(h == ok or h.endswith("." + ok) for ok in tool.allowed_hosts)]
            if elsewhere:
                reasons.append(f"{name} would contact {', '.join(elsewhere)}, which is not in this "
                               "server's allowed_hosts.")
        # These hold even for a tool the user exempted: an address or site that only the outside
        # content supplied, and private text on its way out, are what an injection looks like.
        for finding in findings:
            if finding.kind == "copy" or (finding.kind == "outside" and finding.what in ("address", "site")):
                reasons.append("Check this: " + finding.text + ".")
        notes = [f.text for f in findings if not any(f.text in reason for reason in reasons)]
        return allowed and not reasons, reasons, notes

    async def execute(self, name, arguments):
        started = False
        try:
            tool = self.tools.get(name)
            if tool is None:
                return {"error": f"Unknown tool: {name}"}
            if not self.in_scope(name):
                return {"error": f"{name} is not available for this skill."}
            validate(arguments, tool.schema)
            if tool.requires_approval or tool.network:  # it can change something or send something
                allowed, reasons, notes = self.review(tool, arguments)
                tainted = self.taint.source
                if (tainted and self.max_actions_after_untrusted
                        and self.actions_after_untrusted >= self.max_actions_after_untrusted):
                    self.denied.append(name)
                    self.log(name, arguments, "refused: action limit", tainted, reasons)
                    return {"error": f"Not run: the limit of {self.max_actions_after_untrusted} actions after "
                                     "reading outside content has been reached for this task."}
                decision = "ran: allowlisted" if tool.requires_approval else "ran: read-only"
                if not allowed:
                    explanation = "\n".join(reasons + notes)
                    answer = await (self.approve(name, arguments, explanation) if explanation
                                    else self.approve(name, arguments))
                    if answer == "always":
                        (self.confirmed if self.taint.active else self.auto_approve).add(name)
                    elif not answer:
                        self.denied.append(name)
                        self.log(name, arguments, "refused", tainted, reasons)
                        if reasons:
                            return {"error": "Not run: " + " ".join(reasons) + " No confirmation was "
                                             "given. Do not retry it another way."}
                        return {"error": "Action denied by user. Do not retry it another way."}
                    decision = "ran: approved by the user"
                self.log(name, arguments, decision, tainted, reasons)
                if tainted:
                    self.actions_after_untrusted += 1
            guard = (self.operations.admission('tool write')
                     if self.operations is not None and tool.requires_approval else nullcontext())
            with guard:
                if self.before_dispatch:
                    self.before_dispatch(name, arguments)
                started = True
            async with asyncio.timeout(tool.timeout or self.timeout):
                # The arguments stay one dict: nothing the model sends can become a keyword
                # that changes which tool runs.
                result = await tool.handler(arguments)
            if isinstance(result, dict) and "error" in result:
                # A returned error is an observation, not proof that a write had no effect.
                # Keep the result intact; only calls that reached the handler are uncertain.
                self._unsettled(started, name, arguments)
            if tool.private:
                self.taint.private = True
            if tool.untrusted:
                self.taint.touch(name, tool.quarantine)
            return result
        except TimeoutError:
            self._unsettled(started, name, arguments)
            limit = (self.tools[name].timeout if name in self.tools else None) or self.timeout
            return {"error": f"{name} did not finish within {limit:.0f} seconds and was stopped."}
        except Exception as exc:  # noqa: BLE001 - tool failures become observations
            # The observed text is the same for every handler ("ValueError: ..."); only a builtin
            # workspace tool's own pre-write check is settled, every other error stays unknown.
            if not self._rejected_before_write(name, exc):
                self._unsettled(started, name, arguments)
            return {"error": f"{getattr(exc, 'shown_as', None) or type(exc).__name__}: {exc}"}

    def _rejected_before_write(self, name, exc):
        """Whether a builtin workspace tool's own pre-write check refused the call. Only that exact
        host exception from a handler local_tools registered counts; nothing else is proof."""
        tool = self.tools.get(name)
        return (type(exc) is RejectedBeforeWrite and tool is not None
                and tool.handler in self._rejects_before_write)

    def _unsettled(self, started, name, arguments):
        if started and self.after_unsettled:
            self.after_unsettled(name, arguments)


def object_schema(properties, required):
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


def read_text(path, content=None):
    """The text of a file. PDFs are read with pypdf when it is installed."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"File exceeds {MAX_FILE_BYTES // 1_000_000} MB")
    if path.suffix.lower() == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            raise ValueError("Reading PDFs needs pypdf: pip install 'atrm[pdf]'") from None
        pages = PdfReader(io.BytesIO(content) if content is not None else str(path)).pages
        return "\n".join(f"[page {n}]\n{page.extract_text() or ''}" for n, page in enumerate(pages, 1))
    return path.read_text(errors="replace") if content is None else content.decode("utf-8", errors="replace")


def local_tools(registry, workspace, untrusted_paths=(), *, require_revisions=False):
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)
    outside_folders = [str(folder).strip("/") for folder in untrusted_paths if str(folder).strip("/")]

    revisions = LocalRevisions(root, lambda: registry.scope)
    registry.revisions = revisions  # how a sub-agent's local sources are rechecked later

    def safe(path):
        """The canonical workspace path. Its refusals (escape, hidden) are known pre-write rejections;
        the observed text stays "ValueError: ..." for every tool."""
        try:
            return revisions.path(path)
        except ValueError as exc:
            raise RejectedBeforeWrite(str(exc)) from exc

    def before_write(check, *args):
        """Run a read-only precondition, turning its refusal into the settled host rejection while
        keeping the observed error kind and text."""
        try:
            return check(*args)
        except (OSError, ValueError) as exc:
            if type(exc) is RejectedBeforeWrite:
                raise
            raise RejectedBeforeWrite(str(exc), type(exc).__name__) from exc

    taint = registry.taint

    def relative(target):
        return str(target.relative_to(root))

    def from_outside(target):
        """Why this file counts as outside content, or None when it is the user's own."""
        name = relative(target)
        if name in taint.marked:
            return f"{name}, a file written after outside content was read"
        if any(name == folder or name.startswith(folder + "/") for folder in outside_folders):
            return f"{name}, in a folder you marked as holding outside content"
        return None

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
        if args.get("details"):
            # Newest first, with size and time, for questions such as "what changed most recently?"
            found = visible_files(start) if args.get("recursive") else (
                p for p in sorted(start.iterdir()) if p.is_file() and not p.name.startswith("."))
            rows = sorted(((p.stat().st_mtime, p) for p in found), key=lambda row: -row[0])
            return [f"{p.relative_to(root)}  ({p.stat().st_size:,} bytes, changed "
                    f"{datetime.fromtimestamp(changed):%Y-%m-%d %H:%M})" for changed, p in rows][:500]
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
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("File too large to observe")
        if "expected_revision" in args:
            revisions.require(args["path"], args["expected_revision"])
        content, observation = revisions.capture(args["path"])
        registry.source_observations = (registry.source_observations + [observation])[-32:]
        if "expected_revision" in args and observation["sha256"] != args["expected_revision"].get("sha256"):
            raise ValueError("Stale revision")
        lines = read_text(target, content).splitlines()
        if from_outside(target):
            # A file in a folder the user marked as outside content is someone else's writing.
            taint.touch(from_outside(target), strict=relative(target) in taint.strict_marked or relative(target) not in taint.marked)
        first = max(args.get("start_line", 1), 1)
        chunk, size = [], 0
        for line in lines[first - 1 : first - 1 + args.get("max_lines", 500)]:
            size += len(line) + 1
            if size > READ_CHARS and chunk:
                break
            chunk.append(line)
        last = first + len(chunk) - 1
        more = f" Call again with start_line={last + 1} for the rest." if last < len(lines) else ""
        return {"observation": observation, "lines": f"{first}-{last} of {len(lines)}.{more}",
                "text": "\n".join(chunk)}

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
                    if from_outside(path):
                        taint.touch(from_outside(path), strict=relative(path) in taint.strict_marked)
                    matches.append(f"{path.relative_to(root)}:{number}: {line.strip()[:300]}")
                    if len(matches) >= 200:
                        return {"matches": matches, "note": "Stopped at 200 matches. Narrow the query."}
        return {"matches": matches}

    def check_size(content):
        if len(content.encode()) > MAX_CHARS:
            raise RejectedBeforeWrite(f"Content exceeds {MAX_CHARS // 1000} KB")

    async def mutate(args, operation):
        # The internal .atrm-write.lock may be created/locked before any check below; only user
        # files are covered by the "no effect" claim of a RejectedBeforeWrite.
        async with revisions.lock():
            # Everything up to mkdir only reads: its refusals are known to have changed no user file.
            target = safe(args["path"])
            expected = args.get("expected_revision")
            if expected is not None:
                original = before_write(revisions.require, args["path"], expected)
            else:
                if require_revisions and target.exists():
                    raise RejectedBeforeWrite("Host strict mode requires expected_revision for existing-file edits")
                # A missing edit target fails here with the OS's own error, before old_text is counted.
                reading = operation == "edited" or (operation == "appended" and target.exists())
                original = before_write(target.read_bytes) if reading else b""
            if target.exists() and not target.stat().st_mode & 0o222:
                raise RejectedBeforeWrite("File is no longer writable", "PermissionError")
            if operation == "edited":
                text = before_write(original.decode, "utf-8")
                found = text.count(args["old_text"])
                if found != 1:
                    raise RejectedBeforeWrite(f"old_text must match exactly once; it matches {found} times")
                check_size(args["new_text"])
                content = text.replace(args["old_text"], args["new_text"], 1).encode()
            else:
                check_size(args["content"])
                content = (original if operation == "appended" else b"") + args["content"].encode()
            if operation == "edited" and not target.exists():
                raise FileNotFoundError(args["path"])
            # From here on user data may change: every error stays generic, so its effect is unknown.
            target.parent.mkdir(parents=True, exist_ok=True)
            # Recheck after preparation, before the synchronous replacement + taint boundary.
            if expected is not None:
                revisions.require(args["path"], expected)
            revisions.replace(target, content)
            written(target, replaced=operation == "written")
            if expected is None:
                return {operation: args["path"]}  # Legacy result shape is unchanged.
            # Captured under the writer lock, so it describes exactly the committed bytes.
            return {operation: args["path"], "revision": revisions.capture(args["path"])[1]}

    async def write_file(args):
        return await mutate(args, "written")

    async def append_file(args):
        return await mutate(args, "appended")

    async def edit_file(args):
        return await mutate(args, "edited")

    string, integer, boolean = {"type": "string"}, {"type": "integer", "minimum": 1}, {"type": "boolean"}
    observation_schema = object_schema({
        "kind": {"const": "local-file-v1"}, "workspace": string, "path": string,
        "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
        "observed_at": {"type": "string", "minLength": 1},
        "scope": {"anyOf": [{"type": "null"}, {"type": "array", "items": string}]},
    }, ["kind", "workspace", "path", "sha256", "observed_at", "scope"])
    registry.add(Tool(
        "list_files",
        "List files in the workspace. Set recursive to true to include every subfolder. Set details to true "
        "for each file's size and when it last changed, newest first.",
        object_schema({"path": string, "recursive": boolean, "details": boolean}, []),
        list_files, False,
    ))
    registry.add(Tool(
        "read_file",
        "Read a workspace text or PDF file with an exact byte revision observation. Long files come back in parts: use start_line to continue. Supply expected_revision to require fresh evidence.",
        object_schema({"path": string, "start_line": integer, "max_lines": integer,
                       "expected_revision": observation_schema}, ["path"]),
        read_file, False, private=True,
    ))
    registry.add(Tool(
        "search_files",
        "Find lines containing a phrase across workspace files, and files whose name contains it. "
        "Returns path:line: text. "
        "Use this before reading whole files.",
        object_schema(
            {"query": string, "path": string, "regex": boolean, "case_sensitive": boolean}, ["query"]
        ),
        search_files, False, private=True,
    ))
    registry.add(Tool(
        "write_file",
        "Create or overwrite a workspace text file. Unconditional legacy write unless expected_revision is supplied; host strict mode requires it for existing files.",
        object_schema({"path": string, "content": string, "expected_revision": observation_schema}, ["path", "content"]),
        write_file,
    ))
    registry.add(Tool(
        "append_file",
        "Add text to a workspace file, creating it if needed. Unconditional legacy write unless expected_revision is supplied; host strict mode requires it for existing files.",
        object_schema({"path": string, "content": string, "expected_revision": observation_schema}, ["path", "content"]),
        append_file,
    ))
    registry.add(Tool(
        "edit_file",
        "Replace one passage in a workspace file. old_text must appear exactly once. Unconditional legacy edit unless expected_revision is supplied; host strict mode requires it.",
        object_schema(
            {"path": string, "old_text": string, "new_text": string, "expected_revision": observation_schema}, ["path", "old_text", "new_text"]
        ),
        edit_file,
    ))
    # Only these handlers' own RejectedBeforeWrite settles a call as having changed no user data.
    registry._rejects_before_write.update((write_file, append_file, edit_file))


def encode_result(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 400_000 else text[:400_000] + " [truncated]"
