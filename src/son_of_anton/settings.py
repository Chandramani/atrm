"""Adding and removing MCP servers in anton.toml, for the web interface.

The file is edited in place with its comments and layout kept. A token typed into the interface
is never written to anton.toml: it goes into the private .env file beside it, and the settings
refer to it by name.
"""

import re
from pathlib import Path

NAME = re.compile(r"[a-zA-Z0-9_-]{1,40}")
LISTS = ("read_only_tools", "auto_approve_tools", "allowed_hosts")
FLAGS = ("local_only", "trusted")


class SettingsError(ValueError):
    """Something about a connection's settings that the user can fix."""


def clean(name, given):
    """A connection's settings as they will be saved, from what the interface sent.

    Returns (block, token): the block for anton.toml, and a token to keep in .env, if any.
    """
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise SettingsError("A connection's name may use letters, digits, - and _ only, up to 40 characters.")
    if name == "google":
        raise SettingsError("The name google is taken by the built-in Google connection.")
    transport = given.get("transport")
    block, token = {"transport": transport}, None
    if transport == "http":
        url = str(given.get("url", "")).strip()
        if not re.fullmatch(r"https?://[^\s]+", url):
            raise SettingsError("A remote server needs an address starting with http:// or https://.")
        block["url"] = url
        auth = given.get("auth", "none")
        if auth == "oauth":
            block["auth"] = "oauth"
        elif auth == "token":
            token = str(given.get("token", "")).strip()
            variable = f"MCP_{re.sub(r'[^A-Z0-9]', '_', name.upper())}_TOKEN"
            block["headers"] = {"Authorization": "Bearer ${" + variable + "}"}
            if not token and not given.get("keep_token"):
                raise SettingsError("Enter the access token, or choose another way to sign in.")
            token = (variable, token) if token else None
        elif auth != "none":
            raise SettingsError("Sign-in must be none, token or oauth.")
    elif transport == "stdio":
        command = str(given.get("command", "")).strip()
        if not command:
            raise SettingsError("A local server needs the command that starts it.")
        arguments = given.get("args", [])
        if not isinstance(arguments, list) or not all(isinstance(a, str) for a in arguments):
            raise SettingsError("The command's arguments must be a list of text values.")
        block["command"], block["args"] = command, arguments
    else:
        raise SettingsError("A connection is either a remote server (http) or a local program (stdio).")
    for key in LISTS:
        values = given.get(key)
        if values:
            if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                raise SettingsError(f"{key} must be a list of names.")
            block[key] = [v.strip() for v in values]
    for key in FLAGS:
        if given.get(key):
            block[key] = True
    if given.get("private") is False:
        block["private"] = False
    return block, token


def save_server(path, name, block):
    """Add a connection to anton.toml, or replace the one with that name."""
    import tomlkit

    document = tomlkit.parse(Path(path).read_text())
    servers = document.get("mcp_servers")
    if servers is None:
        servers = tomlkit.table(is_super_table=True)
        document["mcp_servers"] = servers
    table = tomlkit.table()
    for key, value in block.items():
        if isinstance(value, dict):
            inline = tomlkit.inline_table()
            inline.update(value)
            table[key] = inline
        else:
            table[key] = value
    servers[name] = table
    Path(path).write_text(tomlkit.dumps(document))


def remove_server(path, name):
    """Take a connection out of anton.toml. Returns whether it was there."""
    import tomlkit

    document = tomlkit.parse(Path(path).read_text())
    servers = document.get("mcp_servers")
    if servers is None or name not in servers:
        return False
    del servers[name]
    Path(path).write_text(tomlkit.dumps(document))
    return True


def set_secret(env_path, variable, value):
    """Keep a secret in the private .env file, replacing an earlier value of the same name."""
    env_path = Path(env_path)
    lines = env_path.read_text().splitlines() if env_path.exists() else []
    lines = [line for line in lines if not re.match(rf"\s*(export\s+)?{re.escape(variable)}\s*=", line)]
    lines.append(f"{variable}={value}")
    env_path.write_text("\n".join(lines) + "\n")
    env_path.chmod(0o600)


def describe(name, block, connected=None, failed=None):
    """A connection as the interface shows it. Header values are never included."""
    kind = block.get("transport", "stdio")
    target = block.get("url", "") if kind == "http" else " ".join([block.get("command", ""), *block.get("args", [])])
    auth = "oauth" if block.get("auth") == "oauth" else "token" if block.get("headers") else "none"
    status, reason, tools = "unknown", "", []
    if connected is not None and name in connected:
        status, tools = "connected", [t.split("__", 1)[1] if "__" in t else t for t in connected[name]]
    elif failed is not None and name in failed:
        status, reason = "failed", failed[name]
    return {"name": name, "transport": kind, "target": target, "command": block.get("command", ""),
            "args": list(block.get("args", [])), "auth": auth, "status": status, "reason": reason,
            "tools": tools, **{key: list(block.get(key, [])) for key in LISTS},
            **{key: bool(block.get(key, False)) for key in FLAGS}, "private": block.get("private", True)}
