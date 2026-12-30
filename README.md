# gyeopchim

Take stock of the skills, commands, subagents and MCP servers installed for Claude Code: what is a copy, what claims the same requests, which descriptions reach the model cut, and what is really called.

Collections grow and their descriptions compete for a small space. In one study, performance fell by up to 21% when going from a small set of helpful skills to a library of 202, mainly because the agent picked the wrong skill more often ([arXiv 2605.24050](https://arxiv.org/abs/2605.24050)). Another found evidence that similarity between skills, more than their number alone, plays a central role ([arXiv 2601.04748](https://arxiv.org/abs/2601.04748)).

Gyeopchim is Korean for overlap. The tool reads and reports. It never removes, switches off or changes anything.

[한국어 안내](https://github.com/hyeonjoong/gyeopchim/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/gyeopchim/blob/main/docs/planning.ko.md)

## Output

From the invented collection in this repository (`gyeopchim use --home examples/home`), shortened. It was made on 2026-12-30 with files older than 60 days. In a fresh clone the files are new, and new files are never proposed for switching off, so you see five proposals and other remarks. On a later day, fewer calls fall within the 60 days.

```
## Copies (1)

| one | other | likeness | difference |
|---|---|---|---|
| meeting-notes (user) | minutes (user) | same | none |

## Descriptions that claim the same requests (2)

| one | other | overlap | shared words |
|---|---|---|---|
| bill-review (user) | invoice-check (user) | 35% | "check this invoice" |

## Cut in the listing (2)

| item | why |
|---|---|
| invoice-check (user) | the last recorded listing showed 10 of 114 characters |

## Not called (8)

In the last 60 days, as far as the records go. This is a fact, not advice to switch them off.

| item | last call | remark |
|---|---|---|
| contract-look (user) | no call on record |  |
| tax-return (user) | 2026-09-20 | came back after 202 days before |

## Proposals (6)

| do | item | why |
|---|---|---|
| merge | meeting-notes (user) | the same as minutes (user) |
| switch off | minutes (user command) | not called in 60 days, and the bare name reaches minutes (user); to do it, move its file out of the commands folder |
| rewrite | contract-look (user) | claims the same requests as clause-check (user): "계약서 봐줘", 조항 |
| keep | minutes (user) | has 1 copy, keep this one (called 3 times in 60 days) |
| keep | tax-return (user) | not called in 60 days, but it came back after a gap of 202 days before |
```

## Start

```bash
pip install git+https://github.com/hyeonjoong/gyeopchim
```

```bash
gyeopchim look
```

```bash
gyeopchim use --days 60
```

```bash
gyeopchim pair minutes meeting-notes
```

`look` checks what is installed. `use` adds the calls found in past transcripts, lists what was not called, and only then may propose to switch something off. `pair` shows how two items differ; put two names from your own list in place of the ones above. When a name is installed twice, write the source in front: `user/palette`, `synced/palette`, `plugin:office/palette`. If a skill and a command share a name, the name means the skill, and `command:user/minutes` the command.

`--json` prints JSON. The normal output is Markdown, and `--out report.md` writes it to a new file. `--all` shows every row, `--project` names the project folder, `--home` another Claude Code folder.

## How it works

- Places: `~/.claude/skills`, its `synced` folder, `commands`, `agents`, installed and synced plugins, the same folders in the project's `.claude`, and MCP servers from `.claude.json` and `.mcp.json`. The command, address and keys of a server are never printed.
- Copies: the same text, description and files under any name, or at least 80% of the same five-word runs (in a text of nine words or more, unless the descriptions are the same). Then the difference is shown. Two MCP entries with the same command or address are named too, but Claude Code connects to such a server once, so nothing is proposed for them.
- Same requests: words, word pairs and quoted phrases that two descriptions share. Rare words weigh more. Sentences such as "do not use for" are left out. English plurals and Korean particles are stripped. A pair is listed when it shares a quoted phrase (in English, of two words or more), or three words and 40% of the weight, unless all of those words belong to a product name written with capitals, such as Acme Cloud Suite. Parts of one set, such as `mail-box-send` and `mail-box-read` from the same place, are listed only for a quoted phrase, because their author split them by what they do. If one description names the other skill, it is marked as possibly on purpose.
- Cut descriptions: Claude Code stops each description at 1,536 characters, gives the whole listing 1% of the context window, and drops descriptions of the least used skills when that is exceeded ([skills page](https://code.claude.com/docs/en/skills.md), read 2026-12-30). Transcripts record the listing that was sent, so gyeopchim reports what the model got in the newest one. Your settings for the cap, the share and `skillOverrides` are respected.
- Name clashes: which one the bare name reaches, by the rules in the skills, subagents and MCP pages of the documentation. Where the pages are silent, it says unclear.
- Calls: each one is typed as `/name`, named in the message before it, or chosen by the agent alone.
- Not called is a fact in a list of its own, never a reason by itself. Switching off is proposed only with a second reason: another item takes its name, or it points to files that are missing. An exact or near copy is proposed for merging. The records must also reach back far enough, the file must be older than the period, and earlier use must show no gap of 45 days or more. Parts of a plugin are never proposed for switching off, because a plugin goes on or off as a whole.
- Rewriting is proposed for a description over the cap, a missing one, or one that claims the same requests as another. Text from plugins and claude.ai is left out, since the next update replaces it.

Not called does not mean useless. A skill for a yearly report is quiet for eleven months.

## Other tools

Claude Code has its own `/skill-doctor` for the cost and use of each skill and `/doctor` for a checkup that can make changes. Use those if cost and use are all you need. [skills-janitor](https://github.com/khendzel/skills-janitor) finds duplicates and overlaps, counts use, scans for security problems and can delete; its README says it is in maintenance mode. A web search also showed skills-analyzer, drskill and others, which were not opened. This tool puts its weight elsewhere: requests claimed twice with the words as evidence, in Korean too, the description as the model received it, which of two equal names wins, and whether a person named the skill or the agent chose it.

## Tested

44 tests on invented collections with known answers, including hand-counted tokens, days and calls. The tool was also run read-only on one real collection and finished without an error.

The overlap list was judged once on an invented collection of 104 skills (`tests/invented.txt`). It shows 21 pairs. Read one by one, all 21 could be meant by the same plain request. Of the 9 nearest pairs it leaves out, 2 should have been in. The same reviewer wrote the collection, tuned the rule and judged the pairs, so expect worse on yours: short descriptions that share a product name and one more word are the usual false alarm. No trial has shown that following the proposals makes an agent better.

## Limits

- Overlap compares words, not meaning. "Bill" and "invoice" are unrelated to it, and very short descriptions reach a high share quickly.
- Token counts are estimates: four plain characters, or one Korean, Chinese or Japanese character, to a token.
- Claude Code deletes old transcripts, by default after 30 days, so past use can be missing.
- "Named in the message" means the name appears there. A message about a pdf counts as naming a skill called pdf.
- The listing budget is read from the settings files. The environment variable `SLASH_COMMAND_TOOL_CHAR_BUDGET` is not. Give a larger context window with `--context`.
- Skills built into Claude Code, managed settings, nested project folders and claude.ai connectors are not in the inventory. Calls that match nothing installed are listed in the JSON.
- The transcript format is not a documented interface and may change.

## Development

```bash
pip install -e ".[test]" && pytest -n 2
```

MIT license.
