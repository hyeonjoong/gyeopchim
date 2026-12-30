"""Copies, descriptions that claim the same requests, and names that clash."""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from dataclasses import dataclass

from .inventory import Item

NEAR, CLAIM = 0.8, 0.4
STOP = set(
    """
the and for with from into this that these those use used using user users when whenever where which while will would can could should must may any
all also not are was were been being have has had its it's their them they you your our one two new more most other such than then there here about
over under between within without after before during each every both either only just via per etc skill skills tool tools claude code agent agents
ask asks asked asking want wants need needs needed request requests task tasks work working works make makes making help helps like including include
includes provide provides based trigger triggers triggered what how who why does doing done get gets give given run even mention mentions invoke say
says or if on in to of by as at is be do an a
사용 사용자 사용자가 사용한다 요청 요청할 요청하면 때 경우 이나 또는 그리고 관련 위한 위해 대한 대해 스킬 도구 작업 모든 이런 같은 등의
있는 없는 있을 하는 하면 할때 한다 쓴다 나오면 말하면 해줘 해주세요 먼저 함께 때문
""".split()
)
JOSA = ("에서는 으로는 이라고 하세요 해주세요 에서 에게 으로 까지 부터 하고 하는 하기 하면 한다 해줘 이나 라고 할 한 을 를 이 가 은 는 와 과 의 에 로 도 만 나").split()
WORD = re.compile(r"[a-z][a-z0-9+#]*|[\uac00-\ud7a3]+")
QUOTED = re.compile(r"\"([^\"\n]{2,60})\"|(?<![\w'])'([^'\n]{2,60})'(?![A-Za-z0-9_'])|\u201c([^\u201c\u201d\n]{2,60})\u201d")
NAME = re.compile(r"\b[A-Z][A-Za-z0-9]*(?: [A-Z][A-Za-z0-9]*)+")
NOT = re.compile(r"\b(?:do not|don't|not) (?:use|invoke|trigger|for|load)\b|\bskip (?:if|when|for|only)\b|\bnever use\b|쓰지 (?:않|마|말)|사용하지 (?:않|마|말)|제외", re.I)
WHEN = re.compile(
    r"\bwhen(?:ever)?\b|\buse (?:this|it|for|to|if|before|after|in|on|with|as|at|the|only|proactively)\b|\btriggers?\b|\bif (?:the|you|a)\b"
    r"|\basks?\b|\bbefore\b|\bafter\b|때|경우|요청|트리거|나오면|하면|쓴다|触发|用于|使用",
    re.I,
)


def _stem(w: str) -> str:
    if "\uac00" <= w[0] <= "\ud7a3":
        for j in JOSA:
            if w.endswith(j) and len(w) - len(j) >= 2:
                return w[: -len(j)]
        return w
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    for end in ("ing", "ed"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            w = w[: -len(end)]
            break
    return w[:-1] if len(w) > 4 and w.endswith("e") else w


def terms(text: str) -> dict[str, str]:
    """What a description claims: words, neighbouring word pairs and quoted requests, each with a form to show.

    Sentences that say what it is not for are left out."""
    out: dict[str, str] = {}
    for sentence in re.split(r"(?<=[.!?;])\s|\n", text):
        if NOT.search(sentence):
            continue
        for m in QUOTED.findall(sentence):
            q = " ".join("".join(m).split()).strip(" ,.!?").lower()
            if len(q) > 1:
                out["q:" + q] = f'"{q}"'
        last = None
        for m in WORD.finditer(sentence.lower()):
            w = m.group()
            s = _stem(w)
            if len(w) < 2 or w in STOP or s in STOP or (len(w) == 2 and w.isascii() and not sentence[m.start() : m.end()].isupper()):
                last = None
                continue
            shown = w if w.isascii() else s
            out.setdefault(s, shown)
            if last and last[0] != s:
                out.setdefault(f"{last[0]} {s}", f"{last[1]} {shown}")
            last = (s, shown)
    return out


def name_words(text: str) -> set[str]:
    """Words inside names of two or more capitalised words, such as Acme Cloud Mail."""
    return {_stem(w) for run in NAME.findall(text) for w in run.lower().split()}


@dataclass
class Claim:
    a: Item
    b: Item
    share: float
    shared: list[str]
    quoted: list[str]
    refers: bool  # one description names the other, so the split may be on purpose


def _refers(a: Item, b: Item) -> bool:
    return any(c in b.name for c in "-_") and b.name.lower() in a.text.lower()


def _family(a: Item, b: Item) -> bool:
    """Parts of one set, such as mail-box-send and mail-box-read: the author split them by what they do."""
    x, y = (i.name.lower().replace("_", "-").split("-") for i in (a, b))
    return a.source == b.source and min(len(x), len(y)) > 2 and x[:2] == y[:2]


def claim(a: Item, b: Item, ta: dict[str, str], tb: dict[str, str], rare: dict[str, float]) -> Claim:
    both = [k for k in ta if k in tb]
    weigh = lambda ks: sum(rare.get(k, 1.0) for k in ks)  # noqa: E731
    least = min(weigh(ta), weigh(tb))
    share = weigh(both) / least if least else 0.0
    order = sorted(both, key=lambda k: (not k.startswith("q:"), " " not in k, -rare.get(k, 1.0), k))
    shown: list[str] = []
    for k in order:  # a word already shown inside a longer phrase is not repeated
        if not any(ta[k].strip('"') in s for s in shown):
            shown.append(ta[k])
    return Claim(a, b, share, shown, [ta[k] for k in order if k.startswith("q:")], _refers(a, b) or _refers(b, a))


def rarity(all_terms: list[dict[str, str]]) -> dict[str, float]:
    """Words that many descriptions use weigh little, words that few use weigh much."""
    count = Counter(k for t in all_terms for k in t)
    return {k: math.log((len(all_terms) + 1) / c) + 0.1 for k, c in count.items()}


def group(i: Item) -> str:
    return "skill" if i.kind == "command" else i.kind


def claims(items: list[Item], skip: set[frozenset]) -> list[Claim]:
    out = []
    for g in ("skill", "agent"):
        some = [(i, terms(i.text), name_words(i.text)) for i in items if group(i) == g and not i.hidden]
        rare = rarity([t for _, t, _ in some])
        for n, (a, ta, na) in enumerate(some):
            for b, tb, nb in some[n + 1 :]:
                if frozenset((id(a), id(b))) in skip or ta.keys().isdisjoint(tb):
                    continue
                c = claim(a, b, ta, tb, rare)
                shared = {k for k in ta if k in tb and " " not in k and not k.startswith("q:")}
                # one quoted word such as "pdf" is a topic, not a request; in Korean one word can be a request
                request = any(" " in q.strip() or not q.isascii() for q in c.quoted)
                only_name = shared <= na & nb  # the same product is not the same request
                if request or (c.share >= CLAIM and len(shared) >= 3 and not only_name and not _family(a, b)):
                    out.append(c)
    return sorted(out, key=lambda c: (-len(c.quoted), -c.share, c.a.label, c.b.label))


@dataclass
class Copy:
    a: Item
    b: Item
    same: bool
    likeness: float
    differs: list[str]


def _shingles(text: str) -> set[tuple[str, ...]]:
    w = text.split()
    return {tuple(w[i : i + 5]) for i in range(max(1, len(w) - 4))} if w else set()


def difference(a: Item, b: Item, limit: int = 8) -> list[str]:
    out = []
    if a.description.split() != b.description.split() or a.when.split() != b.when.split():
        out.append("the descriptions differ")
    lines = [x for x in difflib.unified_diff(a.body.strip().split("\n"), b.body.strip().split("\n"), lineterm="", n=0) if x[:1] in "+-" and x[:3] not in ("+++", "---") and x[1:].strip()]
    out += lines[:limit] + ([f"and {len(lines) - limit} more lines"] if len(lines) > limit else [])
    for rel in sorted(a.files.keys() | b.files.keys()):
        if a.files.get(rel) != b.files.get(rel):
            where = "only in the first" if rel not in b.files else "only in the second" if rel not in a.files else "differs"
            out.append(f"file {rel}: {where}")
    return out


def likeness(a: Item, b: Item) -> tuple[bool, float]:
    if a.kind == "mcp":
        same = bool(a.endpoint) and a.endpoint == b.endpoint
        return same, 1.0 if same else 0.0
    sa, sb = _shingles(a.body), _shingles(b.body)
    j = len(sa & sb) / len(sa | sb) if sa | sb else 0.0
    return a.body.split() == b.body.split() and a.text.split() == b.text.split() and a.files == b.files, j


def copies(items: list[Item]) -> list[Copy]:
    out = []
    for g in ("skill", "agent", "mcp"):
        some = [i for i in items if group(i) == g]
        cut = [_shingles(i.body) for i in some]
        for n, a in enumerate(some):
            for m in range(n + 1, len(some)):
                b, sa, sb = some[m], cut[n], cut[m]
                if g == "mcp":
                    if a.endpoint and a.endpoint == b.endpoint:
                        out.append(Copy(a, b, True, 1.0, []))
                    continue
                if min(len(sa), len(sb)) < NEAR * max(len(sa), len(sb), 1):
                    continue
                shared = len(sa & sb)
                j = shared / (len(sa) + len(sb) - shared) if shared else 0.0
                if j >= NEAR and (len(sa) >= 5 or a.text.split() == b.text.split()):  # "Run the script." twice is no copy
                    d = difference(a, b)
                    # reflowed text counts as the same: only words, not line breaks, are compared
                    same = likeness(a, b)[0]
                    out.append(Copy(a, b, same, j, [] if same else d))
    return sorted(out, key=lambda c: (not c.same, -c.likeness, c.a.label, c.b.label))


@dataclass
class Clash:
    name: str
    items: list[Item]
    wins: Item | None
    why: str


ORDER = {"skill": ["user", "project", "synced", "plugin"], "agent": ["project", "user", "plugin"], "mcp": ["local", "project", "user"]}


def clashes(items: list[Item]) -> list[Clash]:
    """Which one a bare name reaches, by the rules on the skills, sub-agents and MCP pages of the Claude Code docs."""
    groups: dict[tuple[str, str], list[Item]] = {}
    for i in items:
        if not (i.kind == "mcp" and i.source.startswith("plugin:")):
            groups.setdefault((group(i), i.name.lower()), []).append(i)
    out = []
    for (g, _), some in sorted(groups.items()):
        if len(some) < 2:
            continue
        place = lambda i, g=g: ORDER[g].index(i.source.split(":")[0])  # noqa: E731
        some = sorted(some, key=lambda i: (i.source.startswith("plugin:"), i.kind == "command", place(i), i.label))
        rank = [(i.source.startswith("plugin:"), i.kind == "command", place(i)) for i in some]
        first = some[0]
        if rank[0][0]:
            out.append(Clash(first.name, some, None, "all load under their plugin prefix, and the docs do not say which one the bare name reaches"))
        elif rank[0] == rank[1]:
            out.append(Clash(first.name, some, None, "the same place holds more than one, and the docs do not say which is used"))
        elif rank[1][0]:
            out.append(Clash(first.name, some, first, "both load: the plugin one keeps its prefix, the bare name reaches the other"))
        elif first.kind != some[1].kind:
            out.append(Clash(first.name, some, first, "a skill comes before a command file"))
        elif some[1].source == "synced":
            out.append(Clash(first.name, some, first, "a local one comes before a synced one, which answers to anthropic-skills:" + some[1].name))
        else:
            out.append(Clash(first.name, some, first, f"{first.source} comes before {some[1].source} for this kind"))
    return out
