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

## Keeping notes off the cloud

`memory.send_to_cloud` (default `true`). Set it to `false` and your profile, rules, notes, search hits, remembered
conversations and neural snippets are left out of every prompt sent to a model that is not on this machine
(only `ollama`, or an OpenAI-compatible server on localhost, count as local; the crew and reviewer models are
checked on their own). The `vault_search` tool and the MCP vault tools refuse too.

```yaml
memory:
  send_to_cloud: false
```

## Write rules

Agents write UTF-8 without BOM and LF line endings, refuse text that looks like a secret, and
never change text between `<!-- owner -->` and `<!-- /owner -->`.

## Search: hybrid RAG

`vault_search` and the context every agent gets come from two retrievers fused together.
Plain keyword search always works. Once you build the index, a semantic retriever joins it.

| Step | What happens |
|---|---|
| Chunk | Each note is cut into 800-character chunks (120 overlap), closing on a paragraph break once a chunk is 70% full. |
| Embed | The first available backend: `sentence-transformers` (`all-MiniLM-L6-v2`), then a local Ollama model (`nomic-embed-text`), then a built-in hash embedding (256 dimensions, no downloads, lower quality). Demo mode and the tests always use the hash one. |
| Store | `07-Agent-Memory/Neural-Memory/` inside the vault: a `.npy` matrix plus a chunk list (`.jsonl` vectors if numpy is missing). Search is a brute-force cosine scan; no vector database. |
| Fuse | Each retriever's scores are scaled to 0-1, then `0.65 * semantic + 0.35 * keyword`, plus 0.05 when both found the note, plus up to 0.05 for recency (halves every 180 days). Cosine scores under 0.15 are treated as noise. |
| Verify | Every hit is re-read from the live note. A snippet that is no longer there is marked unverified and the confidence drops. |

Safety rules: the index only ever writes inside `Neural-Memory/`; a chunk that looks like a
secret (API keys, private keys, `password = ...`) and any note with a secret-looking file
name are never embedded; nothing is deleted or rewritten in your notes.

Reindexing is incremental. A note is re-embedded only when its modification time or size
changed; removed notes drop out; switching embedding model forces a full rebuild. If the model
that built the index is no longer available, only the keyword half answers until you rebuild.

```python
from nymrax.memory import neural
neural.build_index()                         # first build, then run it nightly
neural.search("kitchen renovation budget")   # [{path, text, score, verified}, ...]
neural.context_for("kitchen renovation budget")
```

Optional install: `pip install nymrax[memory]` (numpy, and `sentence-transformers` for the best
embeddings). Choose a backend with `NYMRAX_EMBED_BACKEND=sentence_transformers|ollama|deterministic`
or `memory.neural.backend` in `config.yaml`.

## Conversation memory

Both sides of every exchange are appended to `07-Agent-Memory/Conversations/<date>.md`
(UTF-8, LF, written atomically, secret-shaped text redacted). The note is the only record, so
it is searchable like any other note and you can edit it in Obsidian.

- `conversation.log_turn(user, reply, mode=..., session_id=...)` writes a turn and never raises.
- `conversation.build_recall_block(query)` returns what to inject next session: your last
  conversation, the stored preferences relevant to the query, and vault passages (only if an
  index exists).
- `conversation.distill_profile(days=1)` is the nightly job. It writes
  `07-Agent-Memory/Learned-Profile.md` (mood trend, recurring topics, things you said to
  remember) and keeps anything you wrote between `<!-- owner -->` and `<!-- /owner -->`.
  Pass `narrator=` a function that calls your model to add a short summary paragraph.

Switch it off with `NYMRAX_CONVERSATION_MEMORY_DISABLED=1`.

## Preferences ("remember this")

Say "remember: I prefer short answers" or call the `remember` tool. Entries (preference,
correction, fact, profile) go to `<data>/preferences.jsonl`; the relevant ones are added to the
prompt each turn (`recall_memory` lists them). Text that looks like a secret is refused.
`preferences.export_markdown()` writes them to `07-Agent-Memory/Preferences.md` for reading.

## Tools

| Tool | Kind | What it does |
|---|---|---|
| `vault_search(query, limit)` | read | Hybrid search when the index exists, keyword otherwise |
| `vault_save_draft(title, body, folder)` | write | New note in the vault (default `20-Output/`); never overwrites, refuses paths outside the vault, the approval queue and the index folder |
| `remember(text, kind, tags)` | write | Store a preference or correction |
| `recall_memory(query, limit)` | read | Show relevant stored preferences |

## Code graphs (optional)

For code-heavy vaults, a code-graph tool such as Graphify can export a graph of your repositories
into the vault so agents ask the graph before searching files. See the skills catalog.
