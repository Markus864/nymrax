# Your Nymrax vault

This folder is Nymrax's long-term memory. It is plain markdown, so you can open it with
[Obsidian](https://obsidian.md) (Open folder as vault) or any text editor.

| Folder | What goes here |
|---|---|
| `00-Inbox/` | Quick notes to sort later |
| `01-Projects/` | One folder per project; `PROJECT.md` holds its current state |
| `02-Systems/` | How your setup works: machines, services, accounts (never passwords or keys) |
| `03-SOPs/` | Step-by-step procedures you want agents to follow |
| `04-Decisions/` | `DECISION_<topic>.md`: what you decided and why |
| `05-Departments/` | What each department has learned |
| `07-Agent-Memory/` | `PROFILE.md` (who you are), `RULES.md` (how agents must work), notes per agent |
| `10-Wiki/` | Topic pages agents keep up to date (they rank first in search) |
| `11-Logs/` | Daily logs Nymrax writes |
| `20-Output/` | Drafts and reports from the departments |
| `Approvals/` | The approval queue. Reading is fine; editing a file does not approve anything |

Write rules agents follow: UTF-8 without BOM, LF line endings, never store secrets,
and never overwrite text you put between `<!-- owner -->` and `<!-- /owner -->`.
