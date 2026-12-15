# Scheduled jobs

`nymrax serve` runs a scheduler. These starter jobs are added the first time:

| Job | When | What runs |
|---|---|---|
| Morning briefing | `daily@08:00` | The briefing graph (LangGraph): calendar, email, tasks, weather, news, approvals and failures, written up and posted to Slack |
| Daily digest | `daily@18:00` | Facts only, no model: approvals waiting, failed jobs, spend |
| Stuck approvals check | hourly | Alerts about approved actions that never ran |
| Nightly memory upkeep | `daily@03:00` | Re-indexes the vault for RAG, distills the day's conversations into the learned profile |
| Weekly agent review | `weekly@mon@07:00` | The agent_ops crew |

Run the briefing now with `nymrax brief` (or `nymrax brief --digest`).

## Job kinds

A job without a kind runs its department's crew on the goal. A job with `meta.kind` runs a
handler instead: `morning_brief`, `morning_digest`, `stuck_actions`, `memory_upkeep`,
`youtube_comment_sweep`, the [social pipeline](social-pipeline.md) kinds (`post_queue_fill`,
`publish_due`, `stats_collect`, `voice_learn`, `reply_drafts`; they do nothing until
`social.enabled: true`), or `tool` (one read-only tool on a schedule, for example
`{"kind": "tool", "tool": "news", "args": {"topic": "robotics"}}`). Add your own in code:

```python
from nymrax.work.dispatcher import kind

@kind("backup_check")
def backup_check(item):
    ...
    return {"ok": True, "answer": "backups are fresh"}
```

## Schedules

- `every:3600`: every hour (seconds)
- `daily@08:00`: every day at 08:00 your time (`timezone` in config)
- `weekly@fri@16:30`: every Friday at 16:30

## Commands

```bash
nymrax work                                   # list
nymrax work add --dept marketing --schedule daily@09:00 --tier execute "Draft one post idea from yesterday's notes"
nymrax work add --dept agent_ops --schedule every:300 --kind backup_check   # a job kind from code
nymrax work tick                              # run anything due now
nymrax work disable --id 3
nymrax work delete --id 3
```

The dashboard and `POST /work` add jobs too. Results land in the vault and, if Slack is on, in your notify channel.
Approval housekeeping (expiry and archiving) runs every hour on its own.
