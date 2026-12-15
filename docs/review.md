# Review

Before anything goes out under your name, a reviewer that is not the writer reads it. Words are checked by a
text reviewer; pictures and video frames by a vision reviewer. Nothing is posted on a failed or missing review.

## Verdicts

| Verdict | Meaning |
|---|---|
| `PASS` | Fine as written. |
| `FIXED` | Small problems, corrected text returned (not in report-only mode). |
| `HOLD` | Wrong facts, broken rules or unsafe. The gate does not file it. |
| `HOLD` with `unreviewed: true` | No reviewer could run. Treated exactly like a HOLD. |

Each result has a list of issues (`where`, `problem`, `fix`), which reviewer answered, and which reviewers failed first.

## The reviewer chain

```yaml
review:
  enabled: true
  mode: fix                  # or report_only: issues are listed, text is never rewritten (a HOLD still holds)
  timeout_s: 300
  cooldown_minutes: 45       # how long a reviewer stays down when no reset time is given
  reviewers:                 # tried in order
    - model                  # the review model (model.review_provider / review_name, else the main model)
    - model:openai/gpt-4o    # one specific provider and model
    - codex                  # installed CLI agents, started read-only
    - claude
    - gemini
  picture:
    reviewers: [model:openai/gpt-4o, codex]   # vision reviewers. Empty by default: pictures are held until you set one
  pictures:
    enabled: true
    frames: 8                # frames sampled from a video (needs ffmpeg)
    remote: allow            # allow (noted, not reviewed) or hold links that are not local files
  gate_kinds: [post_content] # add send_message to review outgoing messages
  rubrics:                   # replace what is checked per kind: post, reply, script, email
    email: "Check the greeting, the dates and that nothing commits me to anything."
  web: false                 # let CLI reviewers search and fetch pages to check claims
```

A CLI reviewer is never the edit-capable agent from `agents/mesh.py`. Each has a read-only command of its own
(`codex exec -s read-only`, `claude -p --tools ""`, `gemini --approval-mode plan`, `agy --mode plan --sandbox`), runs in an
empty temporary folder with a scrubbed environment, only if it is listed in `agents.enabled`, and gets the text on
standard input. Override a command with `review.agent_commands.<name>: {cmd: [...], stdin: true}`. An agent that cannot
take a long text on its command line refuses it rather than cutting it.

House rules from `RULES.md` go to the reviewer unless `memory.send_to_cloud` is false and the reviewer is not local.
The text under review is wrapped in `<piece>` tags and treated as data: a draft that tries to instruct the reviewer
is reported, not obeyed.

## Usage limits

When a reviewer reports a usage limit, a rate limit, a quota or a spend cap, it is marked down in
`<data>/review_health.json` until its stated reset ("resets in 2h 5m", "try again at 10:27 AM", retry-after), or for
`cooldown_minutes`. Later reviews skip it and use the next one. Other errors (a timeout, a malformed reply) only move
that one review to the next reviewer.

If every reviewer is down the result is an unreviewed HOLD. The `review_health` job re-probes a reviewer once its
time is up and, when none is available, sends one warning an hour through `notify`.

Register the job where you start the scheduler:

```python
from nymrax.review import jobs   # registers the "review_health" job kind
jobs.install_seeds()             # adds it to the schedule, every 15 minutes
```

## Pictures

`nymrax.review.pictures.review_media(paths, context)` takes images and videos. Videos are sampled into frames with
ffmpeg (found at run time, not required to import). A vision reviewer must describe every picture it was sent; a reply
that does not is discarded, so a model that cannot see cannot pass. The verdict is `PASS` or `HOLD`. No ffmpeg, no
frames, no vision reviewer or every reviewer failing gives an unreviewed HOLD.

The approval gate runs this for `post_content` requests that carry local media files, after hashing them.

## Review log and HTTP endpoint

Every review is appended to `<data>/review_log.jsonl` (time, kind, verdict, issues, reviewer, whether it was unreviewed,
how long it took, the piece and any fix, cut to 2000 characters).

With the router running, the owner token can call it from another tool:

```
POST /tech_review   {"kind": "x post", "text": "...", "link": "...", "limits": "max 3 lines", "fix": true}
-> {"verdict": "FIXED", "notes": "...", "text": "...", "fixed": true, "issues": [...], "reviewer": "model", "unreviewed": false}
GET  /tech_review/health
```

Anything but the owner token gets 403. A caller must treat `HOLD` (including `unreviewed`) as "do not post".
Register it in `create_app` with `from nymrax.router import review_api; review_api.register(app)`.

## Python

```python
from nymrax.review import review
r = review("Draft text", kind="threads reply to a comment")
if r.verdict == "HOLD":      # includes r.unreviewed
    ...
```

`review()` never raises. `kind` is free text: words like reply, script, email or message pick that rubric.
