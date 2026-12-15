---
name: nymrax-add-job
description: Add a scheduled job for a Nymrax department with `nymrax work add`, then prove it landed correctly (right department, tier and schedule, due in the future, not firing immediately) and test it once with `nymrax work tick`. Use when the owner wants something done every day or week ("every morning brief me on...", "each Friday review...") or a one-off job queued for a department.
---

# Add a scheduled department job

The work queue holds jobs for the departments (executive, marketing, sales, customer_success, rnd,
legal, finance, cybersec, it_eng, agent_ops, embodiment, plus any custom ones in `config.yaml`).
The server's scheduler checks the queue every minute. A new job is picked up without a restart.

## Step 1: decide four things

1. **Department.** Pick the one that owns the task. `nymrax work list` shows who already does what.
2. **Goal.** One clear instruction, written so someone with no other context could do it. Say what
   to read, what to produce and how long it should be. Example: "Summarize yesterday's support
   tickets: count, top three themes, anything urgent. Five bullet points."
3. **Tier.** The most it may do, and it is enforced by removing tools, not by asking nicely:
   - `readonly`: reads and reports. Start here.
   - `propose`: analysis whose recommendation becomes an approval request for you.
   - `execute`: may write safe, reversible things (drafts, notes). Anything outward still needs approval.
   A department's own ceiling can lower the tier you ask for. Use the lowest tier that does the job.
4. **Schedule.** One of:
   - `daily@HH:MM` (24-hour, server's timezone), e.g. `daily@08:00`
   - `weekly@mon@HH:MM` (mon tue wed thu fri sat sun), e.g. `weekly@fri@16:30`
   - `every:<seconds>`, e.g. `every:3600` (minimum 60)
   - no schedule: a one-off job that is due right away.

## Step 2: check it does not already exist

```bash
nymrax work list
```
`work add` does not stop duplicates. If a job with the same purpose exists, change that one
(`nymrax work disable <id>` / `delete <id>`) instead of adding a second.

## Step 3: add it

```bash
nymrax work add --dept marketing --tier readonly --schedule "weekly@mon@09:00" \
  "Review last week's posts and list the three that did best and why. Keep it under 150 words."
```
It prints `Added job #<id>.` A bad schedule is rejected with a message; fix the spec and retry.

## Step 4: verify the row

```bash
nymrax work list
```
Find job `#<id>` and check: the department and schedule are what you meant, the status is
`pending`, and it is **not** about to run by accident. A scheduled job's first run is set to the
next occurrence of the schedule, so it must not fire straight away. If a job you only meant to
schedule runs immediately, you left out `--schedule` (that makes it a one-off).

## Step 5: test it once with `nymrax work tick`

`tick` runs everything that is due *right now* (up to three items) and prints one JSON line each.
A new scheduled job is not due yet, so test its goal with a one-off copy:

```bash
nymrax work add --dept marketing --tier readonly "<same goal text>"      # no --schedule = due now
nymrax work tick
```
Read the printed result and the answer in the dashboard or vault. `"ok": true` means the
department ran. If it failed, the error is stored with the job and the owner is notified.
Then delete the test copy: `nymrax work delete <test id>`.

Other jobs that happen to be due will run in the same tick. That is normal, but it can cost model
calls, so tell the owner before ticking on a busy queue.

## Step 6: report

Tell the owner: job id, department, tier, schedule, when it will first run, and where the output
will appear (the dashboard, the notification channel, or the vault). Mention how to pause or
remove it: `nymrax work disable <id>`, `nymrax work delete <id>`.

## Never

- Give a job a higher tier than it needs, or `execute` for something that reaches the outside
  world. Outward actions (sending, posting, paying) must go through approvals.
- Put secrets in a goal. The goal text is stored in the queue and shown in the dashboard.
- Add dozens of jobs at once to see what happens. Add one, verify it, then the next.
