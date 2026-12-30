# Changelog

## 0.1.1 (2026-12-30)

Wrong results fixed:

- `pair` could not reach a skill and a command of the same name: it offered `user/minutes` twice and refused both. The name now means the skill, and `command:user/minutes` the command. Every name it offers is now accepted.
- Two short skills with the same few words of text, such as "Run the script.", but different descriptions were called near copies and proposed for merging.
- Calls to an MCP server whose name holds spaces, dots or other signs were not matched, so the server was listed as not called.
- Two descriptions that share only a product name of several words, such as "Acme Cloud Suite", were listed as claiming the same requests.
- A skill set to name-only in `skillOverrides` was reported as cut in the listing.
- A comment after a quoted description was read as part of it.

Also: a named pipe inside a skill folder no longer makes the tool wait forever, and closing the output early, as `head` does, is no longer an error. The README says why a fresh clone of the example shows five proposals instead of six.

## 0.1.0 (2026-12-30)

First release: `look`, `use` and `pair`. Inventory of skills, commands, subagents and MCP servers from user, project, synced and plugin folders; copies with their difference; descriptions that claim the same requests in English and Korean; name clashes; descriptions cut in the listing; missing files; calls counted in past transcripts; proposals as text.
