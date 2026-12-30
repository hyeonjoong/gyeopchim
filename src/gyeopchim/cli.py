"""Command line."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import date
from pathlib import Path

from . import __version__
from .compare import claim, clashes, difference, group, likeness, rarity, terms
from .inventory import Item, take_stock
from .report import CONTEXT, build, markdown
from .usage import History, scan, transcripts

RECENT = 40


def _positive(text: str) -> int:
    n = int(text)
    if not 1 <= n <= 100_000_000:
        raise argparse.ArgumentTypeError("must be 1 or more, and not absurdly large")
    return n


def _days(text: str) -> int:
    n = _positive(text)
    if n > 36_500:
        raise argparse.ArgumentTypeError("must be 36500 or less")
    return n


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gyeopchim", description="Take stock of installed skills, commands, subagents and MCP servers. It only reads.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="do", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--home", type=Path, help="Claude Code folder (default: CLAUDE_CONFIG_DIR or ~/.claude)")
    common.add_argument("--project", type=Path, default=Path("."), help="project folder (default: here)")
    common.add_argument("--json", action="store_true", help="print JSON")
    whole = argparse.ArgumentParser(add_help=False)
    whole.add_argument("--all", action="store_true", help="show every row")
    whole.add_argument("--context", type=_positive, default=CONTEXT, help="context window in tokens, for the listing budget")
    whole.add_argument("--out", type=Path, help="write to a new file instead of the screen")
    sub.add_parser("look", parents=[common, whole], help="what is installed, copies, overlaps, clashes and proposals")
    u = sub.add_parser("use", parents=[common, whole], help="the same, with calls counted in past transcripts")
    u.add_argument("--days", type=_days, default=60, help="how far back to count (default 60)")
    pair = sub.add_parser("pair", parents=[common], help="compare two of them")
    pair.add_argument("a")
    pair.add_argument("b")
    return p


def find(items: list[Item], a: str, b: str) -> tuple[Item, Item]:
    """Two items by name. Write source/name, such as user/pdf or plugin:office/pdf, when a name is there twice."""

    def ways(i: Item) -> list[str]:
        return [f"{i.source}/{i.name}", f"{i.kind}:{i.source}/{i.name}", str(i.path)]

    def hits(q: str) -> list[Item]:
        q = q.lower()
        full = [i for i in items if q in (i.call.lower(), i.label.lower(), *(w.lower() for w in ways(i)))]
        found = full or [i for i in items if i.name.lower() == q]
        if len(found) == 2 and {i.kind for i in found} == {"skill", "command"} and found[0].source == found[1].source:
            found = [i for i in found if i.kind == "skill"]  # the bare name reaches the skill, not the command file
        return found

    every = Counter(w.lower() for i in items for w in ways(i))

    def unique(i: Item) -> str:
        return next((w for w in ways(i) if every[w.lower()] == 1), str(i.path))

    if a.lower() == b.lower():
        two = [i for i in items if a.lower() in (i.call.lower(), i.name.lower())]
        if len(two) == 2:
            return two[0], two[1]
    out = []
    for q in (a, b):
        h = hits(q)
        if not h:
            raise LookupError(f"Nothing installed is called {q}.")
        if len(h) > 1:
            raise LookupError(f"{q} is there {len(h)} times. Use one of: " + ", ".join(unique(i) for i in h))
        out.append(h[0])
    if out[0] is out[1]:
        raise LookupError(f"{a} and {b} are the same item.")
    return out[0], out[1]


def compare_two(items: list[Item], a: Item, b: Item) -> dict:
    if group(a) != group(b):
        raise LookupError(f"{a.label} is a {a.kind} and {b.label} is a {b.kind}. Only the same kind can be compared.")
    same, like = likeness(a, b)
    every = [terms(i.text) for i in items if group(i) == group(a)]
    ta, tb = terms(a.text), terms(b.text)
    rare = rarity(every)
    c = claim(a, b, ta, tb, rare)
    only = lambda x, y: [x[k] for k in sorted(x, key=lambda k: (-rare[k], k)) if k not in y and " " not in k][:12]  # noqa: E731
    clash = next((x for x in clashes(items) if a in x.items and b in x.items), None)
    return {
        "a": a.label,
        "b": b.label,
        "same": same,
        "text_likeness": round(like, 3),
        "difference": [] if same else difference(a, b, 40),
        "description_overlap": round(c.share, 2),
        "shared": c.shared,
        "only_a": only(ta, tb),
        "only_b": only(tb, ta),
        "one_names_the_other": c.refers,
        "bare_name": f"{clash.wins.label if clash.wins else 'unclear'}: {clash.why}" if clash else None,
    }


def pair_text(d: dict) -> str:
    rows = [
        f"# {d['a']} and {d['b']}",
        "",
        "They are the same." if d["same"] else f"Text likeness: {int(d['text_likeness'] * 100)}%.",
        f"Description overlap: {round(d['description_overlap'] * 100)}% of the smaller one.",
        "Shared: " + (", ".join(d["shared"][:20]) or "nothing"),
        f"Only {d['a']}: " + (", ".join(d["only_a"]) or "nothing"),
        f"Only {d['b']}: " + (", ".join(d["only_b"]) or "nothing"),
    ]
    if d["one_names_the_other"]:
        rows.append("One description names the other, so the split may be on purpose.")
    if d["bare_name"]:
        rows.append(f"The bare name reaches {d['bare_name']}.")
    if d["difference"] and d["text_likeness"] >= 0.5:
        rows += ["", "Difference (- first, + second):", "", "```", *(x.replace("```", "'''") for x in d["difference"]), "```"]
    return "\n".join(rows) + "\n"


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    a = parser().parse_args(argv)
    home = a.home or Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        if getattr(a, "out", None) and a.out.exists():
            raise FileExistsError(f"{a.out} exists. Nothing was written.")
        stock = take_stock(home.expanduser(), a.project.expanduser().resolve())
        if a.do == "pair":
            d = compare_two(stock.items, *find(stock.items, a.a, a.b))
            text = pair_text(d)
        else:
            files = transcripts(home.expanduser())
            if a.do == "use":
                if len(files) > 500:
                    print(f"Reading {len(files)} session files.", file=sys.stderr)
                history: History | None = scan(files)
                listing = history.listing
            else:
                history, listing = None, scan(files[-RECENT:]).listing
            d = build(stock, history, listing, getattr(a, "days", 60), date.today(), a.context)
            text = markdown(d, 0 if a.all else 20)
        if a.json:
            text = json.dumps(d, ensure_ascii=False, indent=2) + "\n"
        if getattr(a, "out", None):
            with a.out.open("x", encoding="utf-8", errors="replace") as f:
                f.write(text)
            print(f"Written to {a.out}")
        else:
            print(text, end="", flush=True)
    except BrokenPipeError:  # the reader, such as head, has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (LookupError, OSError) as e:
        print(f"gyeopchim: {e.args[0] if isinstance(e, LookupError) else e}", file=sys.stderr)
        return 2
    return 0
