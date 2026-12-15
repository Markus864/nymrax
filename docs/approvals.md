# Approvals

Anything that leaves your machine goes through the approval gate: posts, emails, comment
replies, payments, deletions, changes to automations. The integration calls the function as
usual; the gate files a request instead of running it.

## Where you decide

- **Dashboard**: Approve / Reject buttons, with the reviewer's notes.
- **Slack**: press **Approve** or **Drop** on the card, or react ✅ / ❌. Only the owner counts. High-risk kinds (`delete_data`, `spend_money`, `send_message`) also need a `CONFIRM apv-...` reply in the card's thread. The card is edited to show who decided and the result. See [Slack](integrations/slack.md).
- **Terminal**: `nymrax approvals`, `nymrax approvals approve apv-...`, `nymrax approvals reject apv-... too salesy`
- **Anywhere you chat**: `approve apv-...` or `reject apv-... because ...`
- **Phone app**: the Approvals tab.

Approving runs the action once. Running it again is refused ("already executed"). The dashboard
and Slack show the exact text that will go out, so you approve what you have read.

If the action fails (the service was down, a token expired), fix the cause and run
`nymrax approvals retry apv-...`. After 3 failures the request is cancelled. If Nymrax stopped
in the middle of an action, check whether it happened first, then `retry apv-... --force`.

Requests that look like they contain a password or key are never filed. This is checked again after the
reviewer rewrites a post.

## What keeps a request honest

- **Only you decide.** Approving needs your own surface (terminal, dashboard with the owner token, Slack,
  phone, voice). The API token, MCP clients and n8n cannot approve; they get a 403.
- **Signed.** Each request carries an HMAC-SHA256 signature over its id, kind, summary, requester and exact
  payload, made with a per-install key stored outside the vault (`<data>/keys/approval.key`). If a request file is
  edited, or its signature removed, approving and running are refused and you are alerted. Rejecting still works.
- **Run state is kept apart.** Whether a request is running or already ran lives in `<data>/approval_state/`,
  not in the request file, so editing the file cannot make it run twice. Two approvals at the same moment still
  run the action once.
- **Media is pinned.** Files attached to a request (image, video, and so on) are hashed (SHA-256) when the request is
  filed and checked again before sending; a swapped file is refused. Previews show the hash.
- **Expiry is checked when you approve.** A request past its expiry is cancelled, not approved.
- **Same thing, one request.** A repeat of the same kind and exact payload returns the existing request
  instead of filing a second one (the summary text alone does not count).
- **Long text is never approved from a cut preview.** Slack buttons and reactions refuse a request whose text was cut
  in the preview (the card then offers only Drop); open the dashboard or use the terminal.
- **A decision happens once.** Slack buttons, reactions and CONFIRM share one path with a persisted "already decided"
  set, so a double click or a button pressed after a reaction never approves or runs twice.
- **A reviewer outage holds, never passes.** If no reviewer can run, the post is not filed (see below).
- **Requests from before an upgrade** that were filed without a signature are refused: file them again.

## Review before posts

For `post_content` requests an independent reviewer checks the text against your `RULES.md` and a rubric for its
kind (post, reply, script, email) first, and any local pictures or video frames go to a vision reviewer:

- **PASS**: filed as written.
- **FIXED**: filed with the corrected text; the notes say what changed.
- **HOLD**: not filed at all. You get the reason. A picture HOLD (garbled text, impossible parts, private
  information) blocks the post the same way.
- **UNREVIEWED**: no reviewer could run (all out of quota, not installed, no picture reviewer set). This is a HOLD
  with a flag, never a pass; a scheduled job retries reviewers when their limits lift.

Media files are hashed before they are reviewed and checked again before filing and before sending, so the
pictures reviewed are the files that go out. Remote picture or video links cannot be opened by the gate; the
request is marked "not picture-reviewed" (set `review.pictures.remote: hold` to hold them instead).

Chains, usage-limit handling, rubrics, report-only mode and the review log are in [Review](review.md).
Turn review off with `review: {enabled: false}` (not recommended). Add `send_message` to
`review.gate_kinds` to review outgoing messages too.

## Expiry

| Kind | Expires after |
|---|---|
| drafts | 14 days |
| department recommendations | 3 days |
| everything else | 30 days |

Expired requests are cancelled, never approved. Decided requests move to
`Approvals/decided/YYYY-MM/` after 7 days. Change these under `approvals:` in config.

## Making your own tool gated

```python
from nymrax.approvals import requires_approval
from nymrax.tools import tool

@tool("shop_refund", "Refund an order. Args: order_id, amount.", integration="shop")
@requires_approval("spend_money", summary=lambda order_id, amount, **_: f"Refund {amount} on order {order_id}")
def shop_refund(order_id: str, amount: float) -> dict:
    ...
```

`@tool` goes above `@requires_approval`.
