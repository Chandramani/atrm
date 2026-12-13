"""Adding and removing MCP servers in atrm.toml, for the web interface.

The file is edited in place with its comments and layout kept. A token typed into the interface
is never written to atrm.toml: it goes into the private .env file beside it, and the settings
refer to it by name.
"""

import json
import re
from copy import deepcopy
from pathlib import Path

NAME = re.compile(r"[a-zA-Z0-9_-]{1,40}")
LISTS = ("read_only_tools", "auto_approve_tools", "allowed_hosts")
FLAGS = ("local_only", "trusted")


class SettingsError(ValueError):
    """Something about a connection's settings that the user can fix."""


def validate_tool_allowlist(value):
    """An explicit list of exact remote tool names; an empty list allows none."""
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError("allowed_tools must be a list of non-empty remote tool names")
    return [v.strip() for v in value]


def clean(name, given):
    """A connection's settings as they will be saved, from what the interface sent.

    Returns (block, token): the block for atrm.toml, and a token to keep in .env, if any.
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
    if "allowed_tools" in given:
        try:
            block["allowed_tools"] = validate_tool_allowlist(given["allowed_tools"])
        except ValueError as error:
            raise SettingsError(str(error)) from None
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
    """Add a connection to atrm.toml, or replace the one with that name."""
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
    """Take a connection out of atrm.toml. Returns whether it was there."""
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
            "tools": tools, "allowed_tools": block.get("allowed_tools"), **{key: list(block.get(key, [])) for key in LISTS},
            **{key: bool(block.get(key, False)) for key in FLAGS}, "private": block.get("private", True)}


GOOGLE_SERVICES = ("gmail", "calendar", "drive")
GOOGLE_FILE = "google_client.json"


def clean_google(given):
    """(the OAuth client as it will be saved, the services to ask for), from what the interface sent.

    The client is the file Google Cloud gives for an OAuth client of type "Desktop app".
    """
    client = given.get("credentials")
    if isinstance(client, str):
        try:
            client = json.loads(client)
        except ValueError:
            client = None
    entry = client.get("installed") or client.get("web") or client if isinstance(client, dict) else None
    if not isinstance(entry, dict) or not str(entry.get("client_id", "")).endswith(".apps.googleusercontent.com"):
        raise SettingsError("That is not a Google OAuth client file. In Google Cloud, create an OAuth client "
                            "of type Desktop app and download its JSON.")
    if "web" in client and "installed" not in client:
        raise SettingsError('That client is of type "Web application". Create one of type "Desktop app": '
                            "it signs in through this computer and needs no public address.")
    services = given.get("services") or list(GOOGLE_SERVICES)
    if not isinstance(services, list) or not services or set(services) - set(GOOGLE_SERVICES):
        raise SettingsError("Choose from gmail, calendar and drive.")
    kept = {"installed": {key: entry[key] for key in ("client_id", "client_secret", "project_id") if entry.get(key)}}
    return kept, [name for name in GOOGLE_SERVICES if name in services]


def save_google(path, client, services):
    """Keep the OAuth client in a private file beside the settings, and point [google] at it.

    Settings already under [google], such as the mail it may read, are kept.
    """
    import tomlkit

    path = Path(path)
    target = path.with_name(GOOGLE_FILE)
    target.write_text(json.dumps(client, indent=1))
    target.chmod(0o600)
    document = tomlkit.parse(path.read_text())
    section = document.get("google")
    if section is None:
        section = tomlkit.table()
        document["google"] = section
    for key in ("client_id", "client_secret"):
        section.pop(key, None)
    section["credentials_file"] = GOOGLE_FILE
    section["services"] = services
    if "write_services" in section:
        section["write_services"] = [s for s in section["write_services"] if s in services]
    path.write_text(tomlkit.dumps(document))


def save_google_writes(path, services):
    """Change only explicit write permissions; a new OAuth consent is still required."""
    import tomlkit

    path = Path(path)
    document = tomlkit.parse(path.read_text())
    section = document.get("google")
    if section is None:
        raise SettingsError("Connect Google first.")
    if (not isinstance(services, list) or set(services) - {"calendar", "drive"}
            or set(services) - set(section.get("services", GOOGLE_SERVICES))):
        raise SettingsError("Choose writes only for connected Calendar and/or Drive services.")
    section["write_services"] = [s for s in ("calendar", "drive") if s in services]
    path.write_text(tomlkit.dumps(document))


def save_model(path, provider, model, *, engine="api"):
    """Change the provider and the model in atrm.toml. The prices there were entered for the
    model in use before, so they are marked as that model's and not applied to another."""
    import tomlkit

    path = Path(path)
    text = path.read_text()
    if "provider" not in tomlkit.parse(text):  # at the top, since a plain setting must come before the first table
        text = f'provider = "{provider}"\n' + text
    document = tomlkit.parse(text)
    before = document.get("model")
    pricing = document.get("pricing")
    if pricing is not None and before and before != model and "for_model" not in pricing:
        pricing["for_model"] = before
    document["provider"] = provider
    document["engine"] = engine
    document["model"] = model
    path.write_text(tomlkit.dumps(document))


def capability_snapshot(config, registry, connected=None, failed=None):
    """Secret-free Connections metadata. No credentials, token storage or network checks."""
    google = config.get('google') or {}
    configured = bool(google)
    requested = [service for service in GOOGLE_SERVICES if service in google.get('services', GOOGLE_SERVICES)] if configured else []
    writes = [service for service in ('calendar', 'drive') if service in google.get('write_services', [])]
    registered = {name: {'name': name, 'approval_required': tool.requires_approval,
                         'network': tool.network, 'private_results': tool.private,
                         'outside_content': tool.untrusted, 'in_current_scope': registry.in_scope(name)}
                  for name, tool in registry.tools.items() if not name.startswith('connections_')}
    servers = []
    for name, block in config.get('mcp_servers', {}).items():
        # Do not pass credential-bearing URLs, commands, arguments, environment or headers
        # into the view. Reuse the same describe function as the Connections screen.
        safe = deepcopy({key: block[key] for key in (*LISTS, *FLAGS, 'private', 'allowed_tools', 'transport') if key in block})
        safe['auth'] = 'oauth' if block.get('auth') == 'oauth' else 'none'
        if block.get('headers'):
            safe['headers'] = {'present': True}
        view = describe(name, safe, connected, {key: 'Connection previously failed; details withheld' for key in (failed or {})})
        servers.append({key: view[key] for key in ('name', 'transport', 'auth', 'status', 'tools', 'allowed_tools',
                                                   'read_only_tools', 'auto_approve_tools', 'local_only', 'trusted', 'private')})
    return {'google': {'configured': configured, 'requested_read_services': requested,
                       'configured_write_services': writes,
                       'registered_tools': [name for name in registered if name.startswith(('gmail_', 'calendar_', 'drive_', 'google_action_'))],
                       'access_verified': False, 'sign_in_status': 'not_inspected'},
            'mcp_servers': servers, 'registered_tools': list(registered.values()),
            'scope': sorted(registry.scope) if registry.scope is not None else None,
            'limits': 'Local configuration and cached registrations only; registration does not prove current access or provider availability.',
            'effects': 'No token inspection, credential read, probe, sign-in, model call or settings change'}
