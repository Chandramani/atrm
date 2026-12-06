"""Long-term memory that outlives a session.

Three kinds, because they are used differently:

- "fact":      something true about the user or their world ("Reports to Sam").
- "procedure": how the user wants something done ("Briefs go in briefs/, British spelling").
- "episode":   something that happened ("28 Nov: prepared the daily brief").

One JSON object per line. A memory can carry a `key`; saving another with the same kind and key
supersedes the old one, so the agent never holds two contradicting values, and the old value stays
on file as history.
"""

import json
import re
import time
import uuid
from pathlib import Path

KINDS = ("fact", "procedure", "episode")
_WORDS = ("a an and are as at be but by do does for from has have how i in is it my of on or our so "
          "that the their this to was we what when which who why will with you your")
STOPWORDS = frozenset(_WORDS.split())


def stem(word):
    """A crude stem, so "contracts" matches "contract" and "compared" matches "comparing"."""
    for suffix in ("ations", "ation", "ing", "ed", "es", "s", "e"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def terms(text):
    """Lowercase word stems with common filler removed, used for matching."""
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS}


class MemoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.items = []
        if self.path.exists():
            self.items = [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def active(self, kind=None):
        """Memories that have not been superseded."""
        return [m for m in self.items if m["superseded_by"] is None and kind in (None, m["kind"])]

    def remember(self, kind, text, key=None, source=""):
        """Save a memory and say what happened: "add", "update" or "skip".

        "skip" means it was already known. "update" means it replaced an older value with the
        same key. A store that only ever adds is filling with duplicates.
        """
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        text = " ".join(str(text).split())
        if not text:
            raise ValueError("A memory needs some text.")
        for item in self.active(kind):
            if item["text"].lower() == text.lower():
                return "skip", item
        item = {"id": uuid.uuid4().hex[:8], "kind": kind, "text": text, "key": key or None,
                "source": source, "created": time.time(), "superseded_by": None}
        replaced = False
        if key:
            for old in self.active(kind):
                if old["key"] == key:
                    old["superseded_by"], replaced = item["id"], True
        self.items.append(item)
        self.save()
        return ("update" if replaced else "add"), item

    def history(self, key):
        """Every value a key has had, oldest first."""
        return [m for m in self.items if m["key"] == key]

    def forget(self, memory_id):
        """Remove a memory from the file entirely. Returns whether it was there."""
        kept = [m for m in self.items if m["id"] != memory_id]
        if len(kept) == len(self.items):
            return False
        for item in kept:  # forgetting a replacement brings nothing back
            if item["superseded_by"] == memory_id:
                item["superseded_by"] = "forgotten"
        self.items = kept
        self.save()
        return True

    def search(self, query, kind=None, limit=5):
        """Active memories that share words with the query, best match first.

        The score is the share of the query's words found in the memory; ties go to the newer
        one. A memory that shares no words is left out, so an unrelated question retrieves
        nothing instead of something misleading.
        """
        wanted = terms(query)
        scored = []
        for position, item in enumerate(self.active(kind)):
            score = len(wanted & terms(item["text"] + " " + (item["key"] or ""))) / max(len(wanted), 1)
            if score > 0:
                scored.append((score, position, item))
        scored.sort(key=lambda entry: (-entry[0], -entry[1]))
        return [dict(item, score=round(score, 3)) for score, _, item in scored[:limit]]

    def standing(self):
        """What belongs in every prompt: procedures first, then facts, newest first in each."""
        ordered = []
        for kind in ("procedure", "fact"):
            ordered += sorted(self.active(kind), key=lambda m: -m["created"])
        return [f"- ({m['kind']}) {m['text']}" for m in ordered]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text("".join(json.dumps(m) + "\n" for m in self.items))
        temporary.chmod(0o600)
        temporary.replace(self.path)  # never leave a half-written file behind


def memory_tools(registry, store, source=""):
    """remember asks before saving; recall never asks."""
    from .tools import Tool, object_schema

    async def remember(args):
        action, item = store.remember(args["kind"], args["text"], args.get("key"), source)
        return {"action": action, "id": item["id"], "text": item["text"]}

    async def recall(args):
        if args.get("recent"):  # the latest session records, whatever words they use
            found = store.active("episode")[-args["recent"]:][::-1]
        else:
            found = store.search(args.get("query", ""), args.get("kind"), 8)
        return [{"kind": m["kind"], "text": m["text"], "id": m["id"]} for m in found]

    kind = {"type": "string", "enum": ["fact", "procedure"]}
    registry.add(Tool(
        "remember",
        "Save something worth knowing in future sessions: a lasting fact about the user or their "
        "work, or how they want something done. A short key lets a later value replace this one.",
        object_schema({"kind": kind, "text": {"type": "string"}, "key": {"type": "string"}}, ["kind", "text"]),
        remember,
    ))
    registry.add(Tool(
        "recall",
        "Search long-term memory by keyword: saved facts, procedures and one-line records of past "
        "sessions. It matches words, not meaning, and returns nothing when nothing matches. To see "
        "what happened in past sessions without guessing their wording, pass recent with a count.",
        object_schema({"query": {"type": "string"},
                       "kind": {"type": "string", "enum": ["fact", "procedure", "episode"]},
                       "recent": {"type": "integer", "minimum": 1, "maximum": 30}}, []),
        recall, False, private=True,
    ))
