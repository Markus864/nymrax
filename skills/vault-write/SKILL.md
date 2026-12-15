---
name: vault-write
description: Write markdown notes into an Obsidian vault (or any folder of memory and state .md files that a program also reads) safely - UTF-8 with no BOM, LF line endings, owner-written sections preserved, a backup before any overwrite. Use whenever you create or edit .md files in the vault or memory folder. A BOM, which PowerShell's Set-Content -Encoding utf8 adds, can break parsers that read those files.
---

# Vault write (no BOM, LF, keep the owner's words)

Programs read these notes as well as people, and they expect **UTF-8 with no BOM and LF line
endings**. A BOM (three invisible bytes at the start of the file) breaks front matter parsing and
exact-string matching on the first line.

## How to write safely

- Most agent file-writing tools already produce no-BOM UTF-8. They are fine for plain `.md`.
- **PowerShell 5.1:** `Set-Content -Encoding utf8` and `Out-File -Encoding utf8` add a BOM. Write
  with .NET instead:
  ```powershell
  $enc = New-Object System.Text.UTF8Encoding($false)   # $false = no BOM
  [System.IO.File]::WriteAllText($path, $content.Replace("`r`n", "`n"), $enc)
  ```
- **macOS / Linux / Git Bash:** `printf '%s\n' "$text" > file.md` is fine. Do not write `\r`.
- Do not mix line endings in one file. Markdown wants LF. (Windows `.cmd` and `.bat` files are the
  exception: they need CRLF. That is a different kind of file.)
- Check afterwards: the first three bytes must not be `EF BB BF`
  (`head -c 3 file.md | xxd` on Linux/macOS, or in PowerShell
  `(Get-Content $path -Encoding Byte -TotalCount 3) -join ' '` and expect no `239 187 191`).

## Notes with an owner section and a learned section

Many vault files (department profiles, persona notes, preferences) have this shape:

```markdown
---
title: ...
---
## Owner notes (authoritative - never overwritten)
...the owner's words...

## Learned profile (auto-written)
...what the system worked out...
```

- **Owner notes win.** When rewriting such a file, replace only the learned section and keep the
  owner section byte for byte.
- Treat the two header lines as exact strings. Do not rename them.
- Never delete or rewrite something the owner wrote. Add below it or ask.
- Keep the vault the source of truth. A JSON cache next to it is only a copy.

## Rules

1. **Back up before you overwrite** an existing note: copy it to
   `_backups_<date>/` beside the vault first.
2. **Never write secrets** (keys, tokens, passwords) into notes.
3. Use front matter keys the vault already uses (for example `date:` and `node:`). Look at two
   existing notes before inventing new ones.
4. Prefer a new dated note over editing an old one, and update summary pages only by merging in
   what is new.
