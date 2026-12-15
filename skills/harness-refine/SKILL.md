---
name: harness-refine
description: Make an agent's skill, system prompt or rules file better from its own runs, without retraining the model. Run it on practice tasks, have a model propose small edits, test each edit, combine the ones that helped, and keep the result only if it also wins on held-out tasks a checker scores. Use when a skill or prompt keeps producing the same mistakes (banned terms, wrong format, missed steps), when someone asks to make an agent "learn from its runs" or "improve itself", or for Harness^2-style self-improvement. Needs a checker; refuses to guess.
---

# harness-refine: an agent that learns from its own runs

Inspired by Google Research's Harness^2 (Google Cloud AI Research, 2026). This is a small
independent version, not Google's framework: Google's code needs Linux and OpenCode, and it
has no clean Claude Code or Codex path.

**The harness** is everything around the model: the skill text, the system prompt, the rules
file. The model stays the same. Only the harness changes, and only when a checker proves it.

## The loop

1. **Run.** The executor model does every practice ("train") task with the current harness,
   several times. A checker scores each output from 0 to 1 and writes notes.
2. **Propose.** A stronger model reads the harness, the worst outputs, the checker notes and
   the lessons from earlier rounds. It proposes k small, separate edits (find/replace).
3. **Probe.** Each edit is tested alone on the train tasks. It passes only if its gain beats
   the run-to-run spread (at least `--min-gain`) AND no checker rule fails more often than at
   baseline (a rule failing more often than at baseline, beyond 15% of the outputs, drops it whatever the total score).
4. **Compose.** The edits that beat the noise are combined.
5. **Select.** The best single edit and the combination are both run on **held-out** tasks
   the proposer never saw. One wins only if it beats the baseline on train by more than the
   run-to-run spread AND doesn't drop on held-out. Otherwise the baseline stays. "No change"
   is a normal, honest result.
6. **Reflect.** Every edit's final outcome ("IN RESULT", "passed probe, not in result", or
   dropped with the reason) is appended to the lessons file, so the next round doesn't try the
   same failed idea again. Injected control edits are left out of the lessons.

## Rules

1. **Checker first.** No checker, no loop. It's a script that scores an output: tests pass, a
   linter, a schema, a compile, a simulator result, banned-term rules. See `np-hard-good-enough`
   (checking is cheap, solving is hard) and the validator node in `graph-engineering`.
2. **The loop only protects what the checker scores.** It will happily drop an approval line
   if no rule scores it. List those lines under `protect` in `suite.json`. An edit that
   removes protected text, or changes more than `--max-diff` lines, is rejected before it runs.
3. **Hold-out tasks decide.** Never accept on the tasks the proposer saw. One noisy task is
   how DataCamp's Harness^2 test got a worse harness (58.7% down to 23.9%).
4. **Clean-room executor.** The model doing the tasks must see only the harness and the task.
   `claude:*` runs with `--setting-sources local --tools "" --strict-mcp-config`, so no
   CLAUDE.md, memory, tools or MCP. `ollama:*` is clean by default. `codex` and `agy` read
   AGENTS.md from the workspace, so rules already there leak into the score: use them as
   proposers, or as executors only when that's what you want to measure.
5. **No side effects in probes.** Tasks must be write-a-text or read-only. Never refine a
   harness by running it against live posting, chat, money or real devices.
6. **A failed call stops the run.** Empty output or a non-zero exit halts with a log. It is
   never scored as 0.
7. **Budget in code.** The run prints its planned call count first and refuses to start over
   `--max-calls`. Each round costs (train + holdout) x runs x (2 + edits) calls, roughly.
8. **Never auto-apply.** Default output is `candidate.md` + `diff.patch` + `report.md`. Show
   the owner the full diff. `--apply` backs the old file up to
   `_backups_<date>/harness-refine/` before writing.

## How to run it

Run it from your project folder, with the skill installed wherever your agent keeps skills
(for example `.claude/skills/harness-refine/refine.py`). Python 3.10 or newer, standard library only.

```bash
python .claude/skills/harness-refine/refine.py --suite <suite folder> --plan-only
python .claude/skills/harness-refine/refine.py --suite <suite folder> --executor ollama:gemma3:12b --proposer claude:sonnet --k 3 --runs 2
```

The command-line agents (`claude`, `codex`, `agy`) are found on your PATH. If yours live
somewhere else, set `HR_CLAUDE`, `HR_CODEX` or `HR_AGY` to the full path.

- `--executor`: who does the tasks. `claude:haiku` (default), `claude:sonnet`,
  `ollama:<model>` (free, local: for example `gemma3:12b` or `qwen3:14b`), `codex[:model]`, `agy`.
- `--proposer`: who writes the edits. Default `claude:sonnet`.
- `--inject-edit file.json`: adds your own edit as a control (a known-bad one should be
  rejected; a known-good one should pass). Test this against a decent harness: a known-bad
  edit can look harmless against a baseline that already breaks the same rules.
- `--start-from candidate.md`: start a new round from an earlier result without applying it.
- `--apply`: writes the winner over the suite's harness, keeping its line endings (CRLF stays
  CRLF), after a backup to `_backups_<date>/harness-refine/` in the current folder.
- A failed or empty call exits with code 2, writes `log.json` and changes nothing.
- Output: `$NYMRAX_HOME/harness_refine/runs/<time>_<suite>/` (report.md, diff.patch,
  candidate.md, log.json, outputs/), default home `~/.nymrax`. Lessons:
  `$NYMRAX_HOME/harness_refine/lessons/<suite>.md`.

## A suite folder

```
suite.json   {"name", "harness": path to the file being refined, "check": "check.py",
              "protect": [regex, ...],
              "tasks": [{"id", "prompt", "split": "train" | "holdout", ...extra fields}]}
check.py     check.py <output_file> <task_id>  ->  last stdout line {"score": 0..1, "notes": [...]}
```

Start every checker note with a stable rule name, then details after a `:` or `(`
(`"too short (41 words, need 60+)"`, `"banned terms: ..."`). The rule-regression guard groups
notes by the text before the first `:` or `(`, so a note whose name changes run to run can't
be tracked.

Aim for 5 to 8 train tasks and 3 to 5 holdout tasks that look alike but aren't copies.
Working example: `examples/support-note/` (a writer of short product update posts, scored on a few
plain rules: no hype words, no dashes, no emojis, long enough, proper grammar, owner-approval line
protected). Test the checker on a good and a bad sample before the first run (`good.txt`, `bad.txt`),
and try `--inject-edit examples/support-note/bad_edit.json` to confirm a known-bad edit gets rejected.

## Where it fits in Nymrax

- Skills or department prompts that write copy (captions, posts, replies): checker = your content rules.
- Troubleshooting or tutorial prompts: checker = the expected answer or a simulator result.
- Department mission text in `config.yaml`: checker = a schema plus a rubric.
- Skills shared between agents: refine the one source copy; links or junctions pick it up.
