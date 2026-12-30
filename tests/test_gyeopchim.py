import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from gyeopchim.cli import compare_two, find, main
from gyeopchim.compare import claims, clashes, copies, terms
from gyeopchim.inventory import frontmatter, missing_files, take_stock
from gyeopchim.report import build, markdown, tokens
from gyeopchim.usage import History, parse_listing, says, scan, transcripts

EXAMPLE = Path(__file__).parent.parent / "examples" / "home"
TODAY = date(2026, 12, 30)
BODY = "Read the file from start to end. Write down every figure with its unit. Compare the figures with the table. Report each mismatch with its line number."


def skill(home, name, desc, body=BODY, place="skills", extra=""):
    f = Path(home) / place / name / "SKILL.md"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(f"---\nname: {name}\ndescription: {desc}\n{extra}---\n\n{body}\n", encoding="utf-8")
    os.utime(f, (1_760_000_000, 1_760_000_000))
    return f


def session(home, rows, name="s.jsonl"):
    f = Path(home) / "projects" / "demo" / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return f


def said(day, text, **more):
    return {"type": "user", "timestamp": f"{day}T12:00:00Z", "message": {"role": "user", "content": text}} | more


def called(day, name, uid, tool="Skill", **more):
    given = {"skill": name} if tool == "Skill" else {"subagent_type": name} if tool == "Agent" else {}
    return {"type": "assistant", "timestamp": f"{day}T12:00:01Z", "message": {"content": [{"type": "tool_use", "id": uid, "name": tool, "input": given}]}} | more


@pytest.fixture(autouse=True)
def utc(monkeypatch):
    if hasattr(time, "tzset"):
        monkeypatch.setenv("TZ", "UTC")
        time.tzset()


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    shutil.copytree(EXAMPLE, h)
    for f in h.rglob("SKILL.md"):
        os.utime(f, (1_760_000_000, 1_760_000_000))
    os.utime(h / "commands" / "minutes.md", (1_760_000_000, 1_760_000_000))
    return h


def result(home, days=60, today=TODAY, project=None):
    h = scan(transcripts(home))
    return build(take_stock(home, project), h, h.listing, days, today)


def test_the_example_gives_the_known_answers(home):
    d = result(home)
    assert d["installed"] == {"skill": {"user": 8, "plugin": 1}, "command": {"user": 1}}
    assert [(c["a"], c["b"], c["same"]) for c in d["copies"]] == [("meeting-notes (user)", "minutes (user)", True)]
    assert {(c["a"], c["b"], tuple(c["quoted"])) for c in d["same_requests"]} == {
        ("bill-review (user)", "invoice-check (user)", ("check this invoice",)),
        ("clause-check (user)", "contract-look (user)", ("계약서 봐줘",)),
    }
    assert d["no_when"] == ["palette (user)"]
    assert d["broken"] == [{"item": "invoice-check (user)", "missing": ["references/rates.md"]}]
    assert {c["name"]: c["wins"] for c in d["clashes"]} == {"minutes": "minutes (user)", "palette": "palette (user)"}
    assert {r["item"]: (r["calls"], r["typed"], r["named"], r["self"], r["last"]) for r in d["use"]["rows"] if r["calls"]} == {
        "minutes (user)": (3, 1, 1, 1, "2026-12-12"),
        "bill-review (user)": (1, 0, 0, 1, "2026-12-14"),  # written twice with one id, counted once
    }
    # 2 March to 20 September is 29 + 30 + 31 + 30 + 31 + 31 + 20 = 202 days
    assert d["use"]["seasonal"] == [{"item": "tax-return (user)", "last": "2026-09-20", "longest_gap_days": 202}]
    do = {p["item"]: p["do"] for p in d["proposals"]}
    assert do["meeting-notes (user)"] == "merge" and do["minutes (user)"] == "keep" and do["tax-return (user)"] == "keep"
    # quiet and beaten by the skill of the same name: two reasons. The other quiet ones are only listed.
    assert [p for p in d["proposals"] if p["do"] == "switch off"] == [
        {
            "item": "invoice-check (user)",
            "kind": "skill",
            "do": "switch off",
            "why": 'not called in 60 days, and points to missing references/rates.md; to do it, set it to "off" or "name-only" in skillOverrides, or repair it',
        },
        {
            "item": "minutes (user command)",
            "kind": "command",
            "do": "switch off",
            "why": "not called in 60 days, and the bare name reaches minutes (user); to do it, move its file out of the commands folder",
        },
    ]
    assert len(d["use"]["not_called"]) == 8 and {"item": "palette (user)", "kind": "skill", "last": None, "remark": ""} in d["use"]["not_called"]
    assert {c["item"]: c["why"] for c in d["cut"]}["invoice-check (user)"] == "the last recorded listing showed 10 of 114 characters"


def test_report_text_shows_the_same_numbers(home):
    text = markdown(result(home))
    assert "| minutes (user) | skill | 3 | 1 | 1 | 1 | 2026-12-12 |" in text
    assert "2 of 10 were called." in text
    assert "Not called does not mean useless" in text
    assert "| merge | meeting-notes (user) | the same as minutes (user) |" in text
    assert not re.search("[\u2010-\u2027\u2190-\u21ff\u00b7]", text)


def test_listing_size_by_hand(tmp_path):
    skill(tmp_path, "abcd", "x" * 2000 + " use when asked")
    skill(tmp_path, "gone", "Use when told.", "Another text.", extra="disable-model-invocation: true\n")
    d = build(take_stock(tmp_path), None, None, 60, TODAY)
    # "- abcd: " is 8 characters and the description stops at 1536: 1544 / 4 = 386
    assert d["listing"]["estimated_tokens"] == 386 and d["listing"]["entries"] == 1
    assert d["listing"]["budget_tokens"] == 2000
    assert d["cut"] == [{"item": "abcd (user)", "why": "2015 characters, and the listing stops at 1536", "over_cap": True}]
    assert d["proposals"][0]["do"] == "rewrite"
    assert tokens("abcd 계약") == math.ceil(5 / 4 + 2) == 4


def test_settings_change_cap_budget_and_visibility(tmp_path):
    skill(tmp_path, "one", "Use when a letter arrives and nobody answers it.")
    skill(tmp_path, "two", "Use when bread is baked.")
    (tmp_path / "settings.json").write_text(json.dumps({"skillListingMaxDescChars": 20, "skillListingBudgetFraction": 0.02, "skillOverrides": {"two": "off"}}), encoding="utf-8")
    d = build(take_stock(tmp_path), None, None, 60, TODAY)
    assert (d["listing"]["entries"], d["listing"]["budget_tokens"], d["listing"]["cap_characters"]) == (1, 4000, 20)
    assert [c["item"] for c in d["cut"]] == ["one (user)"]


def test_near_copy_shows_the_difference(tmp_path):
    skill(tmp_path, "one", "Check figures. Use when a table is given.", BODY * 4)
    skill(tmp_path, "two", "Check figures. Use when a table is given.", BODY * 4 + "\nSend nothing.")
    skill(tmp_path, "far", "Bake bread. Use when hungry.", "Mix flour, water, salt and yeast. Wait until morning. Bake it hot and let it cool on a rack before cutting.")
    (c,) = copies(take_stock(tmp_path).items)
    assert not c.same and 0.9 < c.likeness < 1 and c.differs == ["+Send nothing."]


def test_a_different_script_is_not_the_same_skill(tmp_path):
    for n, text in (("one", "a = 1\n"), ("two", "a = 2\n")):
        (skill(tmp_path, n, "Check figures. Use when a table is given.").parent / "run.py").write_text(text, encoding="utf-8")
    (c,) = copies(take_stock(tmp_path).items)
    assert not c.same and c.differs == ["file run.py: differs"]


def test_claims_ignore_what_a_skill_says_it_is_not_for(tmp_path):
    skill(tmp_path, "sheets", "Edit spreadsheets with formulas. Do NOT use for quarterly slide decks or speaker notes.")
    skill(tmp_path, "slides", "Build quarterly slide decks with speaker notes. Use when a talk is planned.")
    assert claims(take_stock(tmp_path).items, set()) == []
    assert "deck" not in terms("Edit sheets. Do not use for slide decks.")


def test_korean_particles_and_quotes():
    assert terms("보고서를 검토한다").keys() & terms("보고서의 오류").keys() == {"보고서"}
    assert "q:투고 전" in terms("'투고 전'이라고 하면 쓴다")


def test_pair_that_names_the_other_is_kept(tmp_path):
    skill(tmp_path, "read-mail", 'Read mail. Use when the user says "open my inbox". To answer, take answer-mail.', "Open the box and list new letters.")
    skill(tmp_path, "answer-mail", 'Answer mail. Use when the user says "open my inbox".', "Draft a reply and wait.")
    d = build(take_stock(tmp_path), None, None, 60, TODAY)
    assert d["same_requests"][0]["one_names_the_other"] is True
    assert all("claims the same" not in p["why"] for p in d["proposals"])


def test_which_name_wins(tmp_path):
    h, p = tmp_path / "home", tmp_path / "work"
    skill(h, "deploy", "Use when a release is ready.")
    skill(p / ".claude", "deploy", "Use when the site changed.")
    skill(h, "pdf", "Use when a form comes.", place="skills/synced/x1")
    skill(h, "pdf", "Use when a page is scanned.")
    for root, text in ((h, "home"), (p / ".claude", "work")):
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "tester.md").write_text(f"---\nname: tester\ndescription: Use when {text} tests fail.\n---\nTest.\n", encoding="utf-8")
    got = {c.name: c.wins.source for c in clashes(take_stock(h, p).items)}
    assert got == {"deploy": "user", "pdf": "user", "tester": "project"}


def test_plugins_on_off_and_servers(tmp_path):
    h = tmp_path / "home"
    keys = {}
    for n in ("alpha", "beta"):
        root = h / "plugins" / "cache" / n
        skill(root, "review", f"Use when {n} is read.")
        (root / ".mcp.json").write_text(json.dumps({"mcpServers": {"box": {"command": "run-box", "env": {"KEY": "hidden-value"}}}}), encoding="utf-8")
        keys[f"{n}@shop"] = [{"scope": "user", "installPath": str(root)}]
    (h / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": keys}), encoding="utf-8")
    d = build(take_stock(h), None, None, 60, TODAY)
    assert d["total"] == 4 and d["clashes"][0]["wins"] is None
    assert {"a": "plugin_alpha_box (plugin:alpha)", "b": "plugin_beta_box (plugin:beta)", "same": True, "likeness": 1.0, "differs": []} in d["copies"]
    assert {p["do"] for p in d["proposals"] if p["kind"] == "mcp"} == {"keep"}
    assert "hidden-value" not in json.dumps(d) and "run-box" not in json.dumps(d)
    (h / "settings.json").write_text('{"enabledPlugins": {"beta@shop": false}}', encoding="utf-8")
    d = build(take_stock(h), None, None, 60, TODAY)
    assert (d["total"], d["in_switched_off_plugins"]) == (2, 2)


def test_who_asked(tmp_path):
    skill(tmp_path, "tidy-up", "Use when a folder is messy.")
    session(
        tmp_path,
        [
            said("2026-12-01", "please run tidy up on this"),
            called("2026-12-01", "tidy-up", "a"),
            said("2026-12-02", "<system-reminder>tidy-up is there</system-reminder>this folder is a mess"),
            called("2026-12-02", "tidy-up", "b"),
            said("2026-12-03", "use tidy-up", isSidechain=True),
            called("2026-12-03", "tidy-up", "c", isSidechain=True),
            called("2026-12-03", "tidy-up", "c", isSidechain=True),
            called("2026-12-04", "ghost", "d"),
        ],
    )
    d = result(tmp_path)
    r = d["use"]["rows"][0]
    assert (r["calls"], r["typed"], r["named"], r["self"]) == (3, 0, 1, 2)
    assert d["use"]["not_installed_here"] == {"skill ghost": 1}
    assert "1 more calls went to 1 names outside this inventory" in markdown(d)


def test_agents_and_servers_are_counted(tmp_path):
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "scout.md").write_text("---\nname: scout\ndescription: Use when lost.\n---\nLook around.\n", encoding="utf-8")
    (tmp_path / ".claude.json").write_text('{"mcpServers": {"box": {"command": "x"}}}', encoding="utf-8")
    session(tmp_path, [called("2026-12-01", "scout", "a", tool="Agent"), called("2026-12-01", "", "b", tool="mcp__box__open")])
    assert {r["item"]: r["calls"] for r in result(tmp_path)["use"]["rows"]} == {"box (user)": 1, "scout (user)": 1}


def test_short_records_or_new_files_never_lead_to_switching_off(tmp_path):
    f = skill(tmp_path, "quiet", "Use when it rains.")
    session(tmp_path, [said("2026-12-20", "hello")])
    d = result(tmp_path)
    assert d["use"]["covers_window"] is False and d["proposals"] == []
    assert "nothing is proposed for switching off" in markdown(d)
    session(tmp_path, [said("2026-01-20", "hello")])
    d = result(tmp_path)
    assert d["proposals"] == [] and d["use"]["not_called"] == [{"item": "quiet (user)", "kind": "skill", "last": None, "remark": ""}]
    assert "| quiet (user) | no call on record |" in markdown(d) and "not advice to switch them off" in markdown(d)
    f.write_text(f.read_text(encoding="utf-8") + "Read [it](gone.md).\n", encoding="utf-8")
    os.utime(f, (1_760_000_000, 1_760_000_000))
    (p,) = result(tmp_path)["proposals"]
    assert p["do"] == "switch off" and p["why"].startswith("not called in 60 days, and points to missing gone.md; to do it, set it to")
    noon = datetime(2026, 12, 25, 12).timestamp()
    os.utime(f, (noon, noon))
    d = result(tmp_path)
    assert d["proposals"] == [{"item": "quiet (user)", "kind": "skill", "do": "keep", "why": "repair: points to missing gone.md"}]
    assert d["use"]["not_called"][0]["remark"] == "its file is only 5 days old"


def test_two_hundred_quiet_skills_are_a_list_not_advice(tmp_path):
    for n in range(200):
        skill(tmp_path, f"s{n}", f"Handle item{n}x. Use when it comes.", f"Text number {n}.")
    session(tmp_path, [said("2026-01-20", "hello")])
    d = result(tmp_path)
    assert d["proposals"] == [] and len(d["use"]["not_called"]) == 200


def test_a_setting_by_name_is_not_advised_when_it_would_hit_both(tmp_path):
    h, p = tmp_path / "home", tmp_path / "work"
    skill(h, "deploy", "Ship it. Use when a release is ready.", "One way to do it.")
    skill(p / ".claude", "deploy", "Move files. Use when the site changed.", "Another way.")
    session(h, [said("2026-01-20", "hello")])
    (x,) = result(h, project=p)["proposals"]
    assert (x["item"], x["do"]) == ("deploy (project)", "switch off") and "skillOverrides" not in x["why"] and "move its folder" in x["why"]


def test_a_chain_of_likenesses_names_the_near_one(tmp_path):
    words = [f"w{n}" for n in range(200)]
    for name, text in (("a", words), ("b", words[20:]), ("c", words[40:])):
        skill(tmp_path, name, f"Topic {name}{name}. Use when told.", " ".join(text))
    d = build(take_stock(tmp_path), None, None, 60, TODAY)
    assert {(c["a"], c["b"]) for c in d["copies"]} == {("a (user)", "b (user)"), ("b (user)", "c (user)")}
    assert {x["item"]: x["why"] for x in d["proposals"] if x["do"] == "merge"} == {
        "b (user)": "nearly the same as a (user), look at the difference first",
        "c (user)": "nearly the same as b (user), look at the difference first",
    }


def test_text_that_cannot_be_edited_is_not_proposed_for_rewriting(tmp_path):
    text = "Resize photos and shrink pictures. Use when an image is heavy."
    skill(tmp_path, "shrink", text, "One.")
    skill(tmp_path, "resize", text, "Two.", place="skills/synced/x")
    session(tmp_path, [called("2026-12-01", "resize", "1"), called("2026-01-01", "shrink", "2")])
    assert [(p["item"], p["do"]) for p in result(tmp_path)["proposals"]] == [("shrink (user)", "rewrite")]
    session(tmp_path, [called("2026-12-01", "shrink", "1"), called("2026-01-01", "resize", "2")])
    assert [(p["item"], p["do"]) for p in result(tmp_path)["proposals"]] == [("shrink (user)", "rewrite")]


# Judged by reading, one person: would one plain request fit both? These thirty are the 21 pairs the list shows and the nearest 9 it leaves out.
WRONG = {("harbor-calendar-add", "harbor-calendar-today"), ("harbor-files-share", "harbor-files-upload"), ("harbor-mail-read", "harbor-mail-reply")}
WRONG |= {("harbor-mail-read", "harbor-mail-watch"), ("harbor-mail-reply", "harbor-mail-watch"), ("cover-letter", "ref-format"), ("cite-check", "ref-format")}
MISSED = {("lit-review", "lit-search"), ("harbor-chat", "room-chat")}


def test_overlap_list_on_the_judged_collection(tmp_path):
    for line in (Path(__file__).parent / "invented.txt").read_text(encoding="utf-8").splitlines():
        name, desc = line.split(": ", 1)
        skill(tmp_path, name, "|\n  " + desc, name)
    got = {tuple(sorted((c.a.name, c.b.name))) for c in claims(take_stock(tmp_path).items, set())}
    assert len(got) == 21 and not got & WRONG and not got & MISSED
    assert {("code-critic", "pr-review"), ("contract-review", "nda-check"), ("changelog-writer", "release-notes"), ("harbor-mail", "harbor-mail-send")} <= got


def test_one_quoted_word_is_not_a_shared_request(tmp_path):
    skill(tmp_path, "forms", 'Fill in tax forms by hand. Use for "pdf" files.')
    skill(tmp_path, "maps", 'Draw a city map with streets. Use to print a "pdf".')
    assert claims(take_stock(tmp_path).items, set()) == []


def test_part_of_a_used_plugin_is_not_switched_off(tmp_path):
    root = tmp_path / "plugins" / "synced" / "x" / "office"
    (root / ".claude-plugin").mkdir(parents=True)
    (root / ".claude-plugin" / "plugin.json").write_text('{"name": "office"}', encoding="utf-8")
    skill(root, "slides", "Use when a talk is near.", "One.")
    skill(root, "letters", "Use when mail is due.", "Two.")
    session(tmp_path, [said("2026-01-01", "hi"), called("2026-12-01", "office:slides", "a")])
    d = result(tmp_path)
    assert d["proposals"] == []
    assert d["use"]["not_called"] == [{"item": "office:letters (plugin:office)", "kind": "skill", "last": None, "remark": "other parts of its plugin are called"}]


def test_frontmatter_forms():
    meta, body = frontmatter('---\nname: "a: b"\ndescription: >-\n  first\n  second\nwhen_to_use: |\n  one\n  two\nplain: x # note\n---\nBody\n')
    assert meta == {"name": "a: b", "description": "first second", "when_to_use": "one\ntwo", "plain": "x"} and body == "Body\n"
    assert frontmatter("no header") == ({}, "no header")
    assert frontmatter("---\nname: x\nnever closed")[0] == {}


def test_missing_files_skips_examples_and_addresses(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "a.py").write_text("", encoding="utf-8")
    body = "[x](https://a.example/b.md) [y](gone.md#part) `python scripts/a.py` `scripts/b.py --all` `scripts/<name>.py` `out/result.csv`\n```\n[z](later.md)\n```\n"
    assert missing_files(body, tmp_path) == ["gone.md", "scripts/b.py"]


def test_missing_files_skips_neighbours_and_placeholders(tmp_path):
    (skill(tmp_path, "other", "Use when told.").parent / "scripts").mkdir()
    (tmp_path / "skills" / "other" / "scripts" / "run.py").write_text("", encoding="utf-8")
    here = skill(tmp_path, "mine", "Use when asked.").parent
    body = "The skill `other` has `scripts/run.py`. All take `scripts/script_name.py --help`. Keep `reference/` files. See `scripts/lost.py`."
    assert missing_files(body, here) == ["scripts/lost.py"]


def test_the_folder_name_calls_a_skill_too(tmp_path):
    skill(tmp_path, "deploy-staging", "Use when told.").write_text("---\nname: deploy\ndescription: Use when told.\n---\nGo.\n", encoding="utf-8")
    session(tmp_path, [called("2026-12-01", "deploy-staging", "1"), called("2026-12-01", "deploy", "2")])
    assert result(tmp_path)["use"]["rows"][0]["calls"] == 2


def test_listing_with_colons_and_many_lines():
    a = {"names": ["box:open", "box"], "content": "- box:open: Opens\u2026\n- box: First line\nsecond line\n- not a skill: x"}
    assert parse_listing({"timestamp": "t"}, a).shown == {"box:open": "Opens\u2026", "box": "First line\nsecond line\n- not a skill: x"}


def test_says_needs_a_whole_word():
    assert says("pdf", "PDF로 만들어줘") and says("office:pdf", "make a pdf.")
    assert not says("pdf", "pdfium is slow") and not says("tidy-up", "tidyup")


def test_pair_and_names_given_twice(home, capsys):
    items = take_stock(home).items
    d = compare_two(items, *find(items, "user/invoice-check", "bill-review"))
    assert d["shared"][0] == '"check this invoice"' and "purchase" in d["only_a"] and "supplier" in d["only_b"]
    assert main(["pair", "palette", "palette", "--home", str(home)]) == 0
    assert "The bare name reaches palette (user): both load" in capsys.readouterr().out
    assert main(["pair", "nothing", "palette", "--home", str(home)]) == 2
    assert "Nothing installed is called nothing." in capsys.readouterr().err


def test_nothing_is_changed_and_no_file_is_overwritten(home, tmp_path, capsys):
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in home.rglob("*") if p.is_file()}
    out = tmp_path / "report.md"
    args = ["use", "--home", str(home), "--project", str(tmp_path), "--out", str(out)]
    assert main(args) == 0 and out.read_text(encoding="utf-8").startswith("# What is installed")
    assert main(args) == 2 and "Nothing was written" in capsys.readouterr().err
    assert before == {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in home.rglob("*") if p.is_file()}


def test_broken_input_is_named_and_survived(tmp_path):
    (tmp_path / "settings.json").write_text("{broken", encoding="utf-8")
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "installed_plugins.json").write_text('{"plugins": [1, 2]}', encoding="utf-8")
    skill(tmp_path, "odd", "Pipes | come.").write_text("---\nname: odd|name\ndescription: Pipes | come.\n---\nBody\n", encoding="utf-8")
    f = session(tmp_path, [said("2026-12-01", None), {"type": "assistant", "message": "x"}, [1]])
    f.write_bytes(f.read_bytes() + b'{"type":"user", half\n\xff\xfe\n')
    d = result(tmp_path)
    assert d["total"] == 1 and "settings.json could not be read" in d["notes"][0]
    assert "odd\\|name (user)" in markdown(d)
    assert main(["look", "--home", str(tmp_path / "missing")]) == 2


def test_odd_records_do_not_stop_the_report(tmp_path, capsys):
    session(
        tmp_path,
        [
            {"type": "user", "timestamp": "2026-12-01T10:00:00Z", "message": "text"},
            {"type": "assistant", "timestamp": "2026-12-01T10:00:00Z", "message": "Skill", "name": "Skill"},
            called("2026-12-01", "ghost", ["x"]),
        ],
    )
    f = tmp_path / "projects" / "demo" / "s.jsonl"
    f.write_text(f.read_text(encoding="utf-8") + json.dumps(called("2026-12-01", "\ud83d", "y")) + "\n", encoding="utf-8")
    (tmp_path / "plugins").mkdir()
    (tmp_path / "plugins" / "installed_plugins.json").write_text('{"plugins": {"a@b": [{"installPath": "x", "projectPath": 5}]}}', encoding="utf-8")
    args = ["use", "--json", "--home", str(tmp_path), "--project", str(tmp_path)]
    assert main([*args, "--out", str(tmp_path / "o.json")]) == 0
    assert sum(json.loads((tmp_path / "o.json").read_text(encoding="utf-8"))["use"]["not_installed_here"].values()) == 2
    with pytest.raises(SystemExit):
        main([*args, "--days", "999999999"])
    assert "must be" in capsys.readouterr().err


def test_json_from_the_command_line(home, tmp_path):
    (tmp_path / "json.py").write_text("raise SystemExit('planted file ran')", encoding="utf-8")
    cmd = [sys.executable, "-P", "-m", "gyeopchim", "look", "--json", "--home", str(home), "--project", str(tmp_path)]
    r = subprocess.run(cmd, cwd=tmp_path, capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr
    d = json.loads(r.stdout.decode("utf-8"))
    assert d["total"] == 10 and "use" not in d and all(p["do"] != "switch off" for p in d["proposals"])


def test_large_collection_is_quick(tmp_path):
    words = [f"word{chr(97 + n % 26)}{chr(97 + n // 26)}" for n in range(500)]
    for n in range(200):
        own = words[n * 2 : n * 2 + 2]
        skill(tmp_path, f"s{n}", f"Handle {own[0]} and {own[1]}. Use when it comes.", " ".join(words[(n * 7 + k * (n % 9 + 1)) % 500] for k in range(300)))
    t = time.monotonic()
    d = build(take_stock(tmp_path), History(), None, 60, TODAY)
    assert d["total"] == 200 and time.monotonic() - t < 15


def test_dates_are_the_only_thing_kept_from_messages(tmp_path):
    session(tmp_path, [said("2026-12-01", "a private sentence"), called("2026-12-01", "x", "1")])
    h = scan(transcripts(tmp_path))
    assert "private" not in repr(h) and h.last - h.first == timedelta(0)


def test_a_shared_product_name_alone_is_not_a_shared_request(tmp_path):
    skill(tmp_path, "contacts", "Acme Cloud Suite: Look up phone numbers.", "one")
    skill(tmp_path, "backups", "Acme Cloud Suite: Restore old disks.", "two")
    assert claims(take_stock(tmp_path).items, set()) == []
    skill(tmp_path, "phone-book", "Acme Cloud Suite: Print phone numbers.", "three")
    got = [(c.a.name, c.b.name) for c in claims(take_stock(tmp_path).items, set())]
    assert got == [("contacts", "phone-book")]


def test_a_server_name_with_spaces_or_dots_gets_its_calls(tmp_path):
    (tmp_path / ".claude.json").write_text(json.dumps({"mcpServers": {"Team Wiki v2.1": {"command": "x"}}}), encoding="utf-8")
    session(tmp_path, [called("2026-12-20", "", "1", "mcp__Team_Wiki_v2_1__find")])
    d = build(take_stock(tmp_path), scan(transcripts(tmp_path)), None, 60, TODAY)
    assert [(r["item"], r["calls"]) for r in d["use"]["rows"]] == [("Team Wiki v2.1 (user)", 1)]
    assert d["use"]["not_installed_here"] == {}


def test_a_name_only_skill_is_not_called_cut(tmp_path):
    skill(tmp_path, "plants", "Water the plants when asked.")
    listing = parse_listing({}, {"names": ["plants"], "content": "- plants"})
    assert [c["item"] for c in build(take_stock(tmp_path), None, listing, 60, TODAY)["cut"]] == ["plants (user)"]
    (tmp_path / "settings.json").write_text('{"skillOverrides": {"plants": "name-only"}}', encoding="utf-8")
    assert build(take_stock(tmp_path), None, listing, 60, TODAY)["cut"] == []


def test_a_comment_after_a_quoted_value_is_dropped():
    assert frontmatter('---\ndescription: "Fold: paper #1" # draft\n---\n')[0]["description"] == "Fold: paper #1"
    assert frontmatter("---\ndescription: 'It''s paper' # draft\n---\n")[0]["description"] == "It's paper"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes here")
def test_a_named_pipe_in_a_skill_folder_does_not_hang(tmp_path):
    os.mkfifo(skill(tmp_path, "plants", "Water the plants when asked.").parent / "pipe")
    r = subprocess.run([sys.executable, "-m", "gyeopchim", "look", "--home", str(tmp_path)], capture_output=True, timeout=30)
    assert r.returncode == 0


@pytest.mark.skipif(os.name == "nt", reason="pipes close differently")
def test_a_closed_pipe_is_no_error():
    read_end, write_end = os.pipe()
    os.close(read_end)
    r = subprocess.run([sys.executable, "-m", "gyeopchim", "look", "--home", str(EXAMPLE)], stdout=write_end, stderr=subprocess.PIPE, timeout=30)
    os.close(write_end)
    assert (r.returncode, r.stderr) == (0, b"")


def test_two_stubs_with_different_descriptions_are_not_copies(tmp_path):
    skill(tmp_path, "bake", "Bake bread at dawn.", "Run the script.")
    skill(tmp_path, "sail", "Rig a small boat.", "Run the script.")
    assert copies(take_stock(tmp_path).items) == []
    skill(tmp_path, "oven", "Bake bread at dawn.", "Run the script.")
    assert [(c.a.name, c.b.name, c.same) for c in copies(take_stock(tmp_path).items)] == [("bake", "oven", True)]


def test_a_skill_and_a_command_of_one_name_can_both_be_compared(home, capsys):
    assert main(["pair", "minutes", "meeting-notes", "--home", str(home)]) == 0
    assert capsys.readouterr().out.startswith("# minutes (user) and meeting-notes (user)\n\nThey are the same.")
    items = take_stock(home).items
    assert [i.kind for i in find(items, "user/minutes", "command:user/minutes")] == ["skill", "command"]


def test_every_name_offered_for_an_unclear_one_works(tmp_path):
    skill(tmp_path, "plants", "Water the plants.")
    skill(tmp_path, "other", "Fold paper.")
    skill(tmp_path, "a", "Sail a boat.").write_text("---\nname: plants\ndescription: Sail a boat.\n---\nx\n", encoding="utf-8")
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "plants.md").write_text("---\nname: plants\ndescription: Grow plants.\n---\nx\n", encoding="utf-8")
    items = take_stock(tmp_path).items
    with pytest.raises(LookupError, match="plants is there 3 times") as e:
        find(items, "plants", "other")
    offered = e.value.args[0].split("Use one of: ")[1].split(", ")
    assert len({find(items, q, "other")[0].path for q in offered}) == 3


def test_a_fresh_clone_of_the_example_gives_five_proposals(home):
    now = datetime(2026, 12, 30, 12).timestamp()
    for f in home.rglob("*.md"):
        os.utime(f, (now, now))
    assert [p["do"] for p in result(home)["proposals"]] == ["merge", "rewrite", "rewrite", "keep", "keep"]
