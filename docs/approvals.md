# Approvals

Anything that leaves your machine goes through the approval gate: posts, emails, comment
replies, payments, deletions, changes to automations. The integration calls the function as
usual; the gate files a request instead of running it.

## Where you decide

- **Dashboard**: Approve / Reject buttons, with the reviewer's notes.
- **Slack**: react ✅ to approve, ❌ to reject on the request message.
- **Terminal**: `nymrax approvals`, `nymrax approvals approve apv-...`, `nymrax approvals reject apv-... too salesy`
- **Anywhere you chat**: `approve apv-...` or `reject apv-... because ...`
- **Phone app**: the Approvals tab.

Approving runs the action once. Running it again is refused ("already executed"). The dashboard
and Slack show the exact text that will go out, so you approve what you have read.

If the action fails (the service was down, a token expired), fix the cause and run
`nymrax approvals retry apv-...`. After 3 failures the request is cancelled. If Nymrax stopped
in the middle of an action, check whether it happened first, then `retry apv-... --force`.

Requests that look like they contain a password or key are never filed.

## Review before posts

For `post_content` requests a second model checks the text against your `RULES.md` first:

- **PASS**: filed as written.
- **FIXED**: filed with the corrected text; the notes say what changed.
- **HOLD**: not filed at all. You get the reason.

Set the reviewer with `model.review_provider` / `model.review_name`. Turn review off with
`review: {enabled: false}` (not recommended).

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
@requires_approval("spend_money", summary="Refund {amount} on order {order_id}")
def shop_refund(order_id: str, amount: float) -> dict:
    ...
```

`@tool` goes above `@requires_approval`.
