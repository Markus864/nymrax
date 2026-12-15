# Scheduled jobs

`nymrax serve` runs a scheduler. Two starter jobs are added the first time:

| Job | When | Department |
|---|---|---|
| Morning briefing | `daily@08:00` | executive |
| Weekly agent review | `weekly@mon@07:00` | agent_ops |

## Schedules

- `every:3600`: every hour (seconds)
- `daily@08:00`: every day at 08:00 your time (`timezone` in config)
- `weekly@fri@16:30`: every Friday at 16:30

## Commands

```bash
nymrax work                                   # list
nymrax work add --dept marketing --schedule daily@09:00 --tier execute "Draft one post idea from yesterday's notes"
nymrax work tick                              # run anything due now
nymrax work disable --id 3
nymrax work delete --id 3
```

The dashboard and `POST /work` add jobs too. Results land in the vault and, if Slack is on, in your notify channel.
Approval housekeeping (expiry and archiving) runs every hour on its own.
