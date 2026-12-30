"""Find what is installed for Claude Code and where it came from. Opens files for reading only."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SKIP = {".git", "node_modules", "__pycache__", ".venv", ".DS_Store"}
MAX_TEXT, MAX_FILES = 2_000_000, 400


@dataclass(eq=False)
class Item:
    kind: str  # skill, command, agent, mcp
    name: str  # the last part of the name
    call: str  # the full name, with the plugin in front
    source: str  # user, project, local, synced, plugin:NAME
    path: Path
    description: str = ""
    when: str = ""
    body: str = ""
    files: dict[str, str] = field(default_factory=dict)
    broken: list[str] = field(default_factory=list)
    hidden: str = ""  # why it is not in the listing
    name_only: bool = False
    changed: float = 0.0
    endpoint: str = ""  # fingerprint of an MCP command or address, which itself may hold secrets

    @property
    def label(self) -> str:
        return f"{self.call} ({self.source}{' command' if self.kind == 'command' else ''})"

    @property
    def text(self) -> str:
        return f"{self.description} {self.when}".strip()


@dataclass
class Stock:
    items: list[Item]
    off: int  # skills, commands and agents inside plugins that are switched off
    notes: list[str]
    settings: dict


def read(path: Path) -> str:
    with path.open("rb") as f:
        return f.read(MAX_TEXT).decode("utf-8", errors="replace").lstrip("\ufeff").replace("\r\n", "\n")


def load_json(path: Path, notes: list[str]) -> dict:
    try:
        d = json.loads(read(path))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        notes.append(f"{path} could not be read ({type(e).__name__}), so what it lists is missing here.")
        return {}
    return d if isinstance(d, dict) else {}


def _map(x: object) -> dict:
    return x if isinstance(x, dict) else {}


def _unquote(v: str) -> str:
    if len(v) > 1 and v[0] == v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\n", "\n")
    if len(v) > 1 and v[0] == v[-1] == "'":
        return v[1:-1].replace("''", "'")
    return v


QUOTED_THEN_COMMENT = re.compile(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')\s+#.*""")


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Read the simple YAML that skills use: plain, quoted, folded and literal values. Nested maps become text."""
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return {}, text
    end = next((i for i, x in enumerate(lines[1:], 1) if x.strip() == "---"), None)
    if end is None:
        return {}, text
    raw: dict[str, list[str]] = {}
    key = ""
    for line in lines[1:end]:
        head, colon, rest = line.partition(":")
        if colon and head and head.replace("-", "").replace("_", "").isalnum() and not line[0].isspace():
            key = head.lower()
            raw[key] = [rest.strip()]
        elif key:
            raw[key].append(line.strip())
    out = {}
    for k, (first, *more) in raw.items():
        if first[:1] in ("|", ">") and len(first) <= 3:
            out[k] = ("\n" if first[0] == "|" else " ").join(more).strip()
        else:
            v = " ".join([first, *more]).strip()
            if m := QUOTED_THEN_COMMENT.fullmatch(v):
                v = m[1]
            elif v[:1] not in ("'", '"') and " #" in v:
                v = v[: v.index(" #")].rstrip()
            out[k] = _unquote(v)
    return out, "\n".join(lines[end + 1 :])


LINK = re.compile(r"\]\(([^()\s]{1,300})\)")
TICK = re.compile(r"`([^`\n]{1,300})`")
KNOWN = ("references/", "reference/", "scripts/", "assets/", "templates/", "resources/")


PLACEHOLDER = {"script_name", "script-name", "file_name", "file-name", "filename", "your_script", "your-script", "your_file", "your-file"}


def _in_a_neighbour(folder: Path, ref: str) -> bool:
    """A skill may name a file of another skill in the same collection."""
    try:
        return any((d / ref).exists() for d in folder.parent.iterdir() if d.is_dir() and (d / "SKILL.md").is_file())
    except OSError:
        return False


def missing_files(body: str, folder: Path) -> list[str]:
    """Files a skill points to that are not in its folder. Only links and paths in the usual skill folders count."""
    out: list[str] = []
    fenced = False
    for line in body.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        found = [x for x in LINK.findall(line) if "://" not in x and not x.startswith(("#", "/", "mailto:"))]
        for code in TICK.findall(line):
            found += [w for w in code.split() if w.removeprefix("./").startswith(KNOWN)]
        for ref in found:
            ref = ref.split("#")[0].rstrip(".,;:").removeprefix("./")
            if not ref or any(c in ref for c in "<>{}*$~[]|\\\"'=") or "..." in ref or ref in out:
                continue
            last = ref.rstrip("/").split("/")[-1]
            if not ("." in last or ref.endswith("/")) or ref in KNOWN or last.split(".")[0].lower() in PLACEHOLDER:
                continue
            if not (folder / ref).exists() and not _in_a_neighbour(folder, ref):
                out.append(ref)
    return out


def _hashes(folder: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for n in sorted(names):
            p = Path(root) / n
            rel = p.relative_to(folder).as_posix()
            if n in SKIP or rel == "SKILL.md":
                continue
            if len(out) >= MAX_FILES:
                return out
            try:
                if p.exists() and not p.is_file():  # reading a pipe would never end
                    continue
                size = p.stat().st_size
                out[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if size <= MAX_TEXT else f"size {size}"
            except OSError:
                out[rel] = "unreadable"
    return out


def _item(kind: str, file: Path, fallback: str, source: str, notes: list[str], own_folder: bool = False) -> Item | None:
    try:
        text = read(file)
        changed = file.stat().st_mtime
    except OSError as e:
        notes.append(f"{file} could not be read ({type(e).__name__}).")
        return None
    meta, body = frontmatter(text)
    name = fallback if kind == "command" else meta.get("name") or fallback
    name = "".join(c for c in name if c.isprintable()).strip() or fallback
    plugin = source.removeprefix("plugin:") if source.startswith("plugin:") else ""
    if plugin:
        name = name.removeprefix(plugin + ":")
    desc = meta.get("description", "")
    if not desc and kind != "agent":
        desc = next((x.strip() for x in body.split("\n") if x.strip()), "")
    it = Item(kind, name, f"{plugin}:{name}" if plugin else name, source, file, desc, meta.get("when_to_use", ""), body, changed=changed)
    if meta.get("disable-model-invocation", "").lower() in ("true", "yes", "on", "1"):
        it.hidden = "disable-model-invocation"
    if own_folder:
        it.files = _hashes(file.parent)
        it.broken = missing_files(body, file.parent)
    return it


def _skills(folder: Path, source: str, notes: list[str]) -> list[Item]:
    out = []
    if folder.is_dir():
        for d in sorted(folder.iterdir()):
            if d.name.lower() != "synced" and (d / "SKILL.md").is_file():
                out.append(_item("skill", d / "SKILL.md", d.name, source, notes, own_folder=True))
    return [x for x in out if x]


def _markdown(folder: Path, kind: str, source: str, notes: list[str]) -> list[Item]:
    out = []
    if folder.is_dir():
        for f in sorted(folder.rglob("*.md")):
            parts = f.relative_to(folder).with_suffix("").parts
            if f.is_file() and not (kind == "agent" and f.stem.lower() == "readme"):
                out.append(_item(kind, f, ":".join(parts) if kind == "command" else parts[-1], source, notes))
    return [x for x in out if x]


def _servers(d: object, source: str, path: Path) -> list[Item]:
    out = []
    for name, conf in _map(d).items():
        if not isinstance(conf, dict):
            continue
        what = [conf.get("url"), conf.get("command"), conf.get("args")]
        mark = hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest() if any(what) else ""
        plugin = source.removeprefix("plugin:") if source.startswith("plugin:") else ""
        out.append(Item("mcp", str(name), f"plugin_{plugin}_{name}" if plugin else str(name), source, path, endpoint=mark))
    return out


def _plugin(folder: Path, name: str, notes: list[str]) -> list[Item]:
    source = f"plugin:{name}"
    manifest = load_json(folder / ".claude-plugin" / "plugin.json", notes)
    out: list[Item] = []
    for kind, default in (("skill", "skills"), ("command", "commands"), ("agent", "agents")):
        extra = manifest.get(default) or []
        places = [folder / default] + [folder / x for x in ([extra] if isinstance(extra, str) else extra) if isinstance(x, str)]
        seen = set()
        for p in places:
            real = p.resolve()
            if real in seen:
                continue
            seen.add(real)
            if kind == "skill":
                if (p / "SKILL.md").is_file():
                    out += [x for x in [_item("skill", p / "SKILL.md", p.name, source, notes, own_folder=True)] if x]
                out += _skills(p, source, notes)
            elif p.is_file():
                out += [x for x in [_item(kind, p, p.stem, source, notes)] if x]
            else:
                out += _markdown(p, kind, source, notes)
    if not any(i.kind == "skill" for i in out) and (folder / "SKILL.md").is_file():
        out += [x for x in [_item("skill", folder / "SKILL.md", folder.name, source, notes, own_folder=True)] if x]
    servers = manifest.get("mcpServers")
    if isinstance(servers, str):
        servers = load_json(folder / servers, notes).get("mcpServers")
    found = load_json(folder / ".mcp.json", notes)
    out += _servers(_map(found.get("mcpServers", found)) | _map(servers), source, folder)
    unique = {}
    for i in out:
        unique.setdefault((i.kind, i.path.resolve(), i.name), i)
    return list(unique.values())


def take_stock(home: Path, project: Path | None = None) -> Stock:
    """home is the Claude Code folder, normally ~/.claude. project is the folder you work in."""
    notes: list[str] = []
    if not home.is_dir():
        raise FileNotFoundError(f"There is no folder {home}. Give the Claude Code folder with --home.")
    conf = project / ".claude" if project else None
    if conf and (not conf.is_dir() or conf.resolve() == home.resolve()):
        conf = None
    settings: dict = {}
    overrides: dict = {}
    plugins_on: dict = {}
    files = [home / "settings.json"] + ([conf / "settings.json", conf / "settings.local.json"] if conf else [])
    for f in files:
        d = load_json(f, notes)
        settings |= d
        overrides |= _map(d.get("skillOverrides"))
        plugins_on |= _map(d.get("enabledPlugins"))

    items = _skills(home / "skills", "user", notes)
    synced = home / "skills" / "synced"
    for f in sorted(synced.rglob("SKILL.md")) if synced.is_dir() else []:
        if not any((p / "SKILL.md").exists() for p in f.parent.parents if synced in p.parents):
            items += [x for x in [_item("skill", f, f.parent.name, "synced", notes, own_folder=True)] if x]
    items += _markdown(home / "commands", "command", "user", notes) + _markdown(home / "agents", "agent", "user", notes)
    if conf:
        items += _skills(conf / "skills", "project", notes)
        items += _markdown(conf / "commands", "command", "project", notes) + _markdown(conf / "agents", "agent", "project", notes)

    off = 0
    seen: set[Path] = set()
    listed = _map(load_json(home / "plugins" / "installed_plugins.json", notes).get("plugins"))
    for key, entries in listed.items():
        for e in entries if isinstance(entries, list) else [entries]:
            if not isinstance(e, dict) or not isinstance(e.get("installPath"), str):
                continue
            if e.get("projectPath") and (not project or Path(str(e["projectPath"])).resolve() != project.resolve()):
                continue
            folder = Path(e["installPath"])
            if not folder.is_dir():
                notes.append(f"Plugin {key} is registered but its folder is gone.")
                continue
            if folder.resolve() in seen:
                continue
            seen.add(folder.resolve())
            found = _plugin(folder, key.split("@")[0], notes)
            if plugins_on.get(key) is False:
                off += len(found)
            else:
                items += found
    root = home / "plugins" / "synced"
    for depth in ("*", "*/*", "*/*/*"):
        for folder in sorted(root.glob(depth)) if root.is_dir() else []:
            manifest = folder / ".claude-plugin" / "plugin.json"
            if manifest.is_file() and folder.resolve() not in seen:
                seen.add(folder.resolve())
                items += _plugin(folder, str(load_json(manifest, notes).get("name") or folder.name), notes)

    for f in (home / ".claude.json", home.parent / ".claude.json"):
        if f.is_file():
            d = load_json(f, notes)
            items += _servers(d.get("mcpServers"), "user", f)
            if project:
                known = _map(d.get("projects"))
                here = known.get(str(project)) or known.get(project.as_posix())
                items += _servers(_map(here).get("mcpServers"), "local", f)
            break
    if project:
        items += _servers(load_json(project / ".mcp.json", notes).get("mcpServers"), "project", project / ".mcp.json")

    for i in items:
        state = overrides.get(i.call) if i.kind in ("skill", "command") and not i.source.startswith("plugin:") else None
        if state in ("off", "user-invocable-only"):
            i.hidden = f"skillOverrides: {state}"
        i.name_only = state == "name-only"
    return Stock(items, off, notes, settings)
