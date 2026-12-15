# Departments

Type `<department>: <goal>` anywhere (terminal, Slack, dashboard, phone) or schedule a job.

| Key | Department | Default tier | Ceiling |
|---|---|---|---|
| `executive` | Executive office (briefings, priorities) | readonly | execute |
| `marketing` | Marketing | execute | execute |
| `sales` | Sales | execute | execute |
| `customer_success` | Customer success | execute | execute |
| `rnd` | Research and development | execute | execute |
| `legal` | Legal | execute | execute |
| `finance` | Finance | propose | propose |
| `cybersec` | Security | propose | propose |
| `it_eng` | IT and engineering | propose | propose |
| `agent_ops` | Agent operations | readonly | execute |
| `embodiment` | Senses (cameras, voice, avatar) | readonly | execute |

## Tiers

- **execute**: drafts and reports are saved to `20-Output/<dept>/` in your vault. Still no outward actions: those always go through approvals.
- **propose**: the result is filed as a recommendation for your approval.
- **readonly**: answers only; nothing saved or filed.

The ceiling is enforced in code: config can lower a tier but never raise it past the ceiling.
Finance, security and IT can never act on their own.

## How a department works

Each department runs its team in order (for example Strategist → Writer → Editor). Every member
sees the goal, the previous member's work, your profile and house rules, and matching vault
notes. The last member's output is the answer.

## Change or add departments

```yaml
departments:
  marketing:
    mission: Grow the newsletter. Short, funny, no hype.
  legal:
    enabled: false
  bookings:                      # a new one
    label: Bookings
    mission: Keep my calendar sane and draft replies to booking requests.
    tier: propose
    keywords: [booking, schedule, appointment]
    team:
      - {title: Scheduler, job: Find the options that fit my calendar.}
      - {title: Writer, job: Draft a short, friendly reply.}
```
