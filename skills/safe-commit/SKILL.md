---
name: safe-commit
description: Commit code carefully - review the full diff, stage only the files you name (never everything), refuse if the diff contains secrets, write a conventional commit message, and hold the push until the owner says so. Use whenever you are about to run git commit or git push in a repository that matters.
---

# Careful commit (push is the owner's call)

## Checklist

1. **Read the whole diff first.** `git status`, then `git diff` (and `git diff --staged`). Know
   what every changed line does. If the owner asked for a second opinion, run an independent
   review on the diff before committing and act on what it finds.
2. **Stage only named files.** Never `git add -A` or `git add .`. Scratch files, logs, local
   notes and generated output must stay untracked:
   ```
   git add path/to/file_one.py path/to/file_two.py
   git status --short      # scratch files must still show as '??'
   ```
3. **No secrets, ever.** Scan the staged diff for keys, tokens, passwords, private URLs, `.env`
   contents and credential files. If anything looks like a secret, stop, unstage it and tell the
   owner. Credentials belong in the environment or a secrets file that is git-ignored.
4. **Conventional message:** `<type>(<scope>): <subject>`, then a short body saying what changed
   and why. Types: `feat`, `fix`, `docs`, `refactor`, `test`, `chore`. Keep the subject under
   about 70 characters. Add a trailer for the tool that did the work only if your tool or the
   project asks for one. Use more than one `-m` flag so the trailer is its own paragraph.
5. **Code and its artifacts go in the same commit.** Do not commit an empty schema, template or
   config that depends on code landing later.
6. **Hold the push.** Commit freely on a local branch. Run `git push`, merge or tag only when
   the owner says so, unless they have already approved pushing to that repository. Report the
   commit hash and say plainly that it is not pushed.

## Never

- `git push --force`, `git reset --hard` or deleting branches unless the owner asks.
- Skipping hooks (`--no-verify`) or signing to get past a failure. Fix the cause.
- Committing to the default branch directly if the project uses branches. Branch first.
