import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from jsonschema import validate


@dataclass
class Tool:
    name: str
    description: str
    schema: dict
    handler: Callable[..., Awaitable]
    requires_approval: bool = True

    def definition(self):
        return {"name": self.name, "description": self.description, "input_schema": self.schema}


class Registry:
    def __init__(self, approve, timeout=60):
        self.tools = {}
        self.approve = approve
        self.timeout = timeout

    def add(self, tool):
        if tool.name in self.tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self.tools[tool.name] = tool

    async def execute(self, name, arguments):
        try:
            tool = self.tools[name]
            validate(arguments, tool.schema)
            if tool.requires_approval and not await self.approve(name, arguments):
                return {"error": "Action denied by user"}
            async with asyncio.timeout(self.timeout):
                return await tool.handler(**arguments)
        except Exception as exc:  # noqa: BLE001 - tool failures become observations
            return {"error": f"{type(exc).__name__}: {exc}"}


def object_schema(properties, required):
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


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

    async def list_files(path="."):
        return sorted(
            p.name + ("/" if p.is_dir() else "")
            for p in safe(path).iterdir()
            if not p.name.startswith(".")
        )[:1000]

    async def read_file(path):
        target = safe(path)
        if target.stat().st_size > 100_000:
            raise ValueError("File exceeds 100 KB")
        return target.read_text()

    async def write_file(path, content):
        if len(content.encode()) > 100_000:
            raise ValueError("Content exceeds 100 KB")
        target = safe(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
        return {"written": path}

    string = {"type": "string"}
    registry.add(
        Tool(
            "list_files",
            "List workspace files",
            object_schema({"path": string}, []),
            list_files,
            False,
        )
    )
    registry.add(
        Tool(
            "read_file",
            "Read a workspace text file",
            object_schema({"path": string}, ["path"]),
            read_file,
            False,
        )
    )
    registry.add(
        Tool(
            "write_file",
            "Create or overwrite a workspace text file",
            object_schema({"path": string, "content": string}, ["path", "content"]),
            write_file,
        )
    )


def encode_result(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= 24000 else text[:24000] + " [truncated]"
