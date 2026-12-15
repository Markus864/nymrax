# File agent (duplicates, archive, rename)

Tidies **one folder you choose**, such as Downloads. It finds duplicate files, moves the extra copies and old large files into folders inside it, renames files by what is inside them, and can undo any of it. It never deletes anything and never leaves the folder.

## What it does

| Tool | What it does | Changes files? |
|---|---|---|
| `files_scan` | Count files and size, most common types | No |
| `files_find_duplicates` | Groups of identical files (compares contents with SHA-256, not names) | No |
| `files_find_unused` | Large files nobody has touched for a long time | No |
| `files_propose_rename` | Suggest a name from the file's text | No |
| `files_move_log` | The last moves, newest first | No |
| `files_move_duplicates` | Keep the oldest copy of each duplicate, **move** the others to `_duplicates_for_review` | Yes (move) |
| `files_archive` | **Move** files (or the large unused ones) to `_archive`, keeping their sub-folder path | Yes (move) |
| `files_rename` | Rename one file in place. Empty `new_name` = use the model's suggestion | Yes (move) |
| `files_revert_last` | Put the last N moves back, newest first | Yes (move) |

The four tools that change files are **write tools**: read-only crews never get them. They are not approval-gated, because they cannot delete or leave the folder and every move is logged and reversible. Each one is a **dry run unless you pass `dry_run=false`**, and one call moves at most `max_moves_per_call` files (50).

## Rules the code enforces

- **Nothing is deleted.** There is no delete call in the module. Review the review and archive folders and delete by hand if you want.
- **Nothing outside `root`.** Every path is resolved to its real location first. `..`, absolute paths elsewhere, symlinks and Windows junctions that lead out are refused, for the file and for the destination. The review and archive folders must be plain names inside the root.
- **Skipped entirely:** symlinks and junctions, OneDrive "online only" placeholders, `.git`, `node_modules`, `venv`, `.venv`, `__pycache__`, `*.tmp`, `*.part`, `*.crdownload`, `*.lnk`, `desktop.ini`, `Thumbs.db`, plus any folder names you add in `skip_dirs`.
- **No overwriting.** A name that is taken gets " (1)", " (2)" and so on. Undo only puts a file back if its old spot is still free, and says so otherwise.
- **Too broad is refused:** a drive root, your home folder, or any folder that contains your home folder.
- Scans stop at `max_files` (20000) and tell you when they did.

## Set up

1. Pick the folder. Nothing else is needed: no keys, no extra packages.
2. Add to `config.yaml`:

   ```yaml
   integrations:
     files:
       enabled: true
       root: "~/Downloads"             # REQUIRED: the one folder it may touch
       archive_dir: "_archive"         # inside root
       review_dir: "_duplicates_for_review"   # inside root
       max_files: 20000
       max_moves_per_call: 50
       large_mb: 100                   # what "large" means
       days_unused: 90                 # and how long untouched
       skip_dirs: []                   # extra folder names to leave alone
       rename_provider: ""             # "ollama" keeps file text on this machine
       rename_model: ""
       rename_allow_cloud: false
   ```

3. Check with `nymrax doctor` (it should say `managing <your folder>`), then ask: "scan my downloads", "find duplicate files", "move the duplicates to review".

## Renaming by content and your privacy

`files_propose_rename` and `files_rename` (with no name) send the first 4 KB of a text file to your model. Binary files (images, video, zip, pdf, office files) are never read and keep their name. By default the text is only sent to a **local** model: if your main model is a cloud one, the tool refuses and tells you how to fix it. Either point it at a local one with `rename_provider: ollama` (with no `rename_model` it uses Ollama's default model, `llama3.1:8b`, so pull that or name another), or accept the trade-off with `rename_allow_cloud: true`. The preview is treated as data, never as instructions, and the suggestion is cleaned (one segment, no odd characters, original extension kept) before it is used.

## The move log

Every move is one line in `file_agent_moves.jsonl` in your Nymrax data folder: id, time, kind (`duplicate-review`, `archive`, `rename`, `revert`), where from, where to, size and batch. `files_revert_last` reads it, skips moves already undone, and writes its own `revert` lines, so the history stays complete.

## Common problems

- **"no folder is set"**: set `integrations.files.root`.
- **"too broad to tidy"**: choose a folder inside it, such as Downloads.
- **"that would move N files and one call may move 50"**: narrow the folder, or raise `max_moves_per_call` on purpose.
- **Undo says the original spot is taken**: something new now has that name. Move or rename it, then undo again.
- **A folder shows nothing**: it may be a junction or cloud-only (not downloaded yet) folder, which are skipped by design.
