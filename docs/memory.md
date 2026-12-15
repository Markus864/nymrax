# Memory vault

Nymrax's long-term memory is a folder of markdown notes. Open it in
[Obsidian](https://obsidian.md) with "Open folder as vault", or use any editor.
`nymrax setup` creates it from `vault-template/`; point `paths.vault` at an existing vault to use that instead
(missing folders are added, your notes are never overwritten).

| Folder | What goes here |
|---|---|
| `00-Inbox/` | Quick notes to sort later |
| `01-Projects/` | One folder per project, `PROJECT.md` holds current state |
| `02-Systems/` | How your setup works (never passwords or keys) |
| `03-SOPs/` | Step-by-step procedures agents should follow |
| `04-Decisions/` | What you decided and why |
| `05-Departments/` | What each department has learned |
| `07-Agent-Memory/` | `PROFILE.md`, `RULES.md`, notes per agent |
| `10-Wiki/` | Topic pages kept current; ranked first in search |
| `11-Logs/` | Daily logs |
| `20-Output/` | Department drafts and reports |
| `Approvals/` | The approval queue |

## The two notes that matter most

- `07-Agent-Memory/PROFILE.md`: who you are, goals, how you like answers. Every agent reads it.
- `07-Agent-Memory/RULES.md`: always / never rules and your voice. The reviewer checks posts against it.

## Write rules

Agents write UTF-8 without BOM and LF line endings, refuse text that looks like a secret, and
never change text between `<!-- owner -->` and `<!-- /owner -->`.

## Code graphs (optional)

For code-heavy vaults, a code-graph tool such as Graphify can export a graph of your repositories
into the vault so agents ask the graph before searching files. See the skills catalog.
