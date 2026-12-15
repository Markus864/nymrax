# Social pipeline

A scheduling layer for the platforms Nymrax already posts to (X, Threads, Facebook, Instagram,
LinkedIn, TikTok, YouTube). It keeps a queue of posts written and reviewed ahead of time, books
collision-free posting times, files each due post for your approval, collects stats, learns your
voice and drafts replies to comments.

**Nothing here posts by itself.** Every post and every reply goes through the gated platform tools
(`x_post`, `threads_post`, `facebook_post`, `instagram_post_*`, `linkedin_post`, `tiktok_post_video`,
`youtube_upload`, and the `*_reply*` tools), so each one becomes an [approval request](approvals.md)
you approve in Slack, the dashboard or the terminal. Official platform APIs only.

```
 marketing crew --> second-model review --> post queue (SQLite)
                         HOLD never enters         |
                                                   v
 slot book (times, gaps, windows, lock) --> due-slot publisher --> approval request --> you approve --> posted
                                                   ^                                           |
                                                   +---------- reconcile (published / rejected)+
 stats (daily) -----> signals ------> learned voice note (05-Departments/marketing/PROFILE.md)
 comments --> reply drafts (verify target, review) --> approval request
```

## Turn it on

Nothing runs until you set `social.enabled`. In `config.yaml`:

```yaml
social:
  enabled: true
  pre_approve: false            # see "Approve ahead of time" below
  min_gap_minutes: {default: 30, x: 20}
  windows:                      # when posts may be scheduled, local time (config `timezone`)
    default: [["08:00", "21:30"]]
    threads: [["00:00", "24:00"]]        # around the clock
  jitter_minutes: 7
  late_limit_hours: 48          # a slot more than this late is skipped, never posted late
  claim_stale_minutes: 45
  queue_stale_days: 14
  banned_phrases: []
  max_chars: {}                 # per-platform overrides of the length lint
  streams:                      # one block per platform you post to
    x:        {per_day: 3, target_ready: 6}
    threads:  {per_day: 2, target_ready: 4}
    linkedin: {per_day: 1, target_ready: 3}
  voice: {days: 14, min_signals: 5}
  replies: {platforms: [youtube], max_per_run: 10, reply_prefix: "", skip_authors: [], save_ideas: true}
```

Connect each platform first (`nymrax connect <service>`, see [Integrations](integrations/index.md)).
Then add the five jobs, either one by one with `nymrax work add --meta ...` or in code:

```python
from nymrax.social import jobs
jobs.install_seeds()      # adds the ones that are missing; safe to run twice
```

| Job kind | Recommended schedule | What it does |
|---|---|---|
| `post_queue_fill` | `every:21600` (6 h) | Tops each text stream up to `target_ready` |
| `publish_due` | `every:300` (5 min) | Plans slots, files due posts for approval, closes the loop on earlier ones |
| `stats_collect` | `daily@05:00` | Per-platform stats into SQLite and a vault note |
| `voice_learn` | `daily@04:30` | Rewrites the learned-voice note |
| `reply_drafts` | `every:14400` (4 h) | Drafts replies to new comments and files them |

## The post queue

`post_queue.fill()` asks the marketing department crew (`run_department("marketing", ..., tier="execute")`)
for the posts a stream is missing, then runs **every** draft through the second-model review
(`nymrax.review.tech_review`) before it enters the queue:

- PASS enters as written, FIXED enters with the corrected text, **HOLD never enters**.
- If the reviewer is down, the draft does not enter either. Nothing unreviewed is ever queued.
- Duplicates, placeholders, secret-looking text, banned phrases and over-length posts are dropped
  before a model is asked.

Because the queue already holds reviewed posts, a model outage only delays the top-up; the next
slot still has something to publish. The crew writes text-only posts (X, Threads, Facebook,
LinkedIn). Posts with media come in through `post_queue.add(platform, text, media={...}, tool=...)`,
which uses the same lint and review; for example a finished Short with `tool="youtube_upload"`.

## The slot book

`slot_book` owns posting times:

- two posts never share a minute, and one platform never gets two posts closer than its minimum gap;
- daily windows per platform, around the clock if you want;
- picks are random inside the windows (that is the jitter), and `book_near()` books the free minute
  nearest a time you chose, plus or minus `jitter_minutes`;
- booking is one transaction behind a unique index, and claiming a slot is one atomic update, so two
  jobs cannot take the same slot;
- `lock_take(name, owner)` / `lock_free()` is a named lock with a time limit for anything else two
  jobs must not do at once (a shared device, one platform's publisher);
- `day_report()` lists the day's timeline and any collision.

A claim that never finished (a crash mid-run) becomes `stale` and you are told. It is never retried
automatically, because the post may or may not have happened.

## The due-slot publisher

Each `publish_due` run:

1. reconciles: an approved-and-executed request marks the post published; a rejected or cancelled one
   closes it, and your decision is recorded as a learning signal;
2. tops up the slot book to `streams.<platform>.per_day` for today and tomorrow;
3. for each due slot: **claims the slot first**, takes the oldest ready post, and calls the gated
   tool. The gate (secret scan, second-model review) files an approval request and the slot waits as
   `filed`. A slot that finds an empty queue is marked `empty` and you are told; a slot more than
   `late_limit_hours` late is skipped and the post stays in the queue.

### Approve ahead of time (`social.pre_approve`)

If you would rather approve a batch in the morning than at each slot, set `social.pre_approve: true`.

- For every booked slot in the next `pre_approve_lead_hours` (default 48) the publisher files the
  **real approval request** for that post, marked "runs no earlier than" the slot time. You read the
  actual text and media and approve it like any other request.
- Approving does not post. The gate keeps an approved request waiting and refuses to run it before its
  time. At the slot, the publisher (or the scheduler tick, via `gate.run_deferred`) runs it, once.
- A request nobody approved by `late_limit_hours` after its slot is cancelled and the post goes back in
  the queue. A rejected request closes the slot and is a learning signal.

The social code never approves anything: the only approvals are yours.

### Repost to several platforms

```python
from nymrax.social import publisher
publisher.repost("video-2026-03-02", [
    {"platform": "youtube", "tool": "youtube_upload", "args": {"path": "...", "title": "..."}},
    {"platform": "x", "tool": "x_post", "args": {"text": "..."}},
])
```

Each step is recorded before it is filed. Calling again after a crash or retry skips steps already
filed or done and retries only the ones that failed to file, so the same post is never filed twice.
`repost_state(key)` shows where each step is.

## Stats

`stats.collect()` calls the existing `x_stats`, `threads_stats`, `facebook_stats`, `instagram_stats`,
`linkedin_stats`, `tiktok_stats` and `youtube_my_videos` tools for each enabled platform and stores one
row per post per day in `<data>/social.db`, plus a note `20-Output/social/Stats-<day>.md` in your vault.
A platform whose API fails is recorded as **missing** for the day with the reason, and the run carries
on; nothing is guessed. `stats.register_fallback(platform, fn)` adds a second source tried only when
the platform's own tool fails. Each platform's best posts become `engagement` signals.

## Learned voice

`voice_learning` keeps a store of signals: what you approved and rejected (with your reasons), which
posts did well, what the audience said. Nightly, `synth()` writes
`05-Departments/marketing/PROFILE.md`. Every department crew already reads that file as part of its
backstory, so the next draft starts from it.

- Anything between `<!-- owner -->` and `<!-- /owner -->` in that file is yours and is carried over
  unchanged (an empty block is created on the first run for your own notes).
- It only rewrites when the evidence changed, and waits for `voice.min_signals` signals first.
- Audience comments are untrusted: quoted as data, clipped, never obeyed.

## Reply drafts

`replies.run_once()` lists recent comments on each platform that has a source, skips ones already
answered or already seen, drafts a short reply, **re-reads the comments to confirm the target still
exists and is unanswered**, runs the reply through the second-model review, and files it through the
gated reply tool. You approve each reply; nothing is posted directly.

YouTube works out of the box. For any other platform a read tool named `<platform>_comments`
(taking `limit`, returning `{"ok": True, "comments": [{"comment_id", "text", "author", "replies",
"post_title"}]}`) is picked up automatically, or call `replies.register_source(platform, fn)`.
If you use this, turn off the older `youtube_comments` sweep so a comment is not drafted twice.

## Files

| File | Contents |
|---|---|
| `<data>/social.db` | queue, slots, locks, seen-set, signals, stats, repost state |
| `<vault>/05-Departments/marketing/PROFILE.md` | learned voice (your owner block is kept) |
| `<vault>/20-Output/social/Stats-<day>.md` | the day's stats note |
| `<vault>/00-Inbox/Content-Ideas.md` | ideas sparked by comments |
