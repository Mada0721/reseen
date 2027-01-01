# The open memory file, version 1

This page is enough to read or write the file without Reseen. The person starts every export and every
import, in the app; no agent key can do either.

**The file is not encrypted.** Anyone who can open it can read it. The encrypted copy is another thing,
made in Settings.

## The file

- Name ending in `.jsonl`. UTF-8 without a byte order mark. One JSON object on each line, each line ended
  by one `\n` (byte 10), the last one too. A line is at most 64 MiB.
- Every object has a `record` field that says what it is. Fields marked `?` may be left out; all others
  are required. A reader of version 1 refuses an unknown record, an unknown field or a missing one, and
  then changes nothing.
- Times are whole seconds since 1970-01-01 UTC. Identifiers are whole numbers from 1 to 2^53-1.
- Order: `manifest`, then `deletion`, `observation`, `claim` (each one followed by its `evidence` and
  `revision`), `project`, `end`. A record only names records that come before it.

## Records

`manifest`, always the first line

| Field | Meaning |
|---|---|
| `format` | `"reseen-memory"` |
| `version` | `1` |
| `origin` | Random name of the memory that wrote the file, 1 to 100 characters |
| `created_at` | Time |
| `scope` | `"everything"` or `"project"` |
| `encrypted`, `pictures` | `false`: this version holds neither |

`observation`, something that was seen

| Field | Meaning |
|---|---|
| `id` | Its number in the memory `origin` |
| `time` | When it was seen |
| `recorded_at` | When it was written down, or `null` |
| `source` | `screen`, `browser`, `file`, `audio`… (1 to 40 characters) |
| `app`, `title`, `url`, `text`, `description` | Texts, empty when unknown |
| `tags` | List of texts |
| `metadata` | Object. What it holds depends on the source; keep what you do not know |
| `imported?` | `{"origin", "id"}`: where it was first recorded, when that is another memory |

`claim`, something the person approved: `id`, `kind`, `title` (1 to 400), `body` (1 to 8000),
`status` (`active` or `retracted`), `certainty`, `version`, `created_at`, `updated_at`, `imported?`.
`kind` is one of `project`, `decision`, `commitment`, `question`, `hypothesis`, `episode`. `certainty` is one of
`observed`, `inferred`, `user_confirmed`.

`evidence`, what a claim rests on: `claim`, `observation`, `quote` (up to 500 characters found in the
text of the observation, or empty). A claim has at least one.

`revision`, an earlier state of a claim: `claim`, `version`, `title`, `body`, `status`, `certainty`,
`reason`, `changed_at`, `evidence_count` (how much evidence it had then, or `null`), `evidence`
(list of `{"observation", "quote"}`, what is left of it).

`project`, a group of observations: `id`, `name` (1 to 200), `created_at`, `observations` (list of
numbers), `imported?`.

`deletion`, numbers that no longer exist: `of` (`observation` or `claim`), `from`, `to` (both included),
`origin?` (when they came from another memory). It never says what was deleted.

`end`, always the last line: `counts` (how many of each record between the first and the last line, for
example `{"observation": 2}`; a record that is absent is not listed) and `sha256` (hexadecimal SHA-256 of
every byte before this line).

## Identity

The identity of a record is `imported` when it is there, otherwise the `origin` of the manifest with its
`id`. A program that passes a record on keeps it in `imported`, so that the same thing arriving by two
roads is still one thing.

## Versions

Read `format` and `version` before anything else. With another `version`, stop: do not guess and do not
write a smaller file over it. Any change to the records is a new version.

## What Reseen does with a file

- It reads the whole file and checks every rule above before it changes anything.
- What is already here stays as it is, and is not added twice. An interrupted import can be started again.
- What the person deleted here does not come back, whatever the file says. What a file says is deleted is
  remembered, so an older file cannot bring it back either. It does not delete what is here.
- A claim comes in only with all its evidence. Excluded apps and sites stay excluded.
- Secrets that look like keys or passwords are hidden, on the way out and on the way in.
- Permissions are never in the file. An imported project joins no project an agent can already read.

## What is not in the file

Pictures, hidden items and the claims resting on them, copied text (the clipboard), proposals still
waiting, agent keys, the access log, settings, and where files are on the computer. A file of one project
also leaves out deletions, and every claim that rests on something outside the project.
