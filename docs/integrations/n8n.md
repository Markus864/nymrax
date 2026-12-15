# n8n

n8n is a workflow tool you host yourself (or rent as n8n Cloud). Nymrax works with it in both directions:

* **Nymrax to n8n** (this integration): list your workflows, read recent runs, switch workflows on or off, trigger a webhook.
* **n8n to Nymrax**: ready-made workflow templates in the `n8n/` folder of the repo call Nymrax's `/ask` endpoint.
  See `n8n/README.md`.

## Tools

| Tool | What it does | Approval |
| --- | --- | --- |
| `n8n_list_workflows` | Workflows with on/off state and id | no |
| `n8n_executions` | Recent runs, optionally by workflow or status | no |
| `n8n_set_active` | Turn a workflow on or off | yes (`change_code`) |
| `n8n_reactivate` | Deactivate then activate again so API edits go live | yes (`change_code`) |
| `n8n_trigger` | Call a webhook you listed in `config.yaml` | yes (`other`), unless the webhook has `safe: true` and `read_only: true` |

## Set up

1. Install n8n: https://docs.n8n.io/hosting/ (Docker is the easiest) or sign up at https://n8n.io/cloud/.
2. In n8n open **Settings > n8n API** and create an API key.
3. Add it to `~/.nymrax/.env`:
   ```
   N8N_API_KEY=your-key
   # Optional: sent as a header with webhook triggers so your webhook can check it
   N8N_WEBHOOK_SECRET=a-long-random-string
   ```
4. Add to `~/.nymrax/config.yaml`:
   ```yaml
   integrations:
     n8n:
       enabled: true
       base_url: http://localhost:5678      # or your n8n Cloud address
       webhooks:
         ask-nymrax: {path: ask-nymrax, safe: true}
         nightly-sync: {url: "https://n8n.example.com/webhook/nightly-sync"}
   ```
   A webhook entry is either `path` (added to `base_url/webhook/`) or a full `url`. A webhook skips your approval only when you
   set BOTH `safe: true` and `read_only: true` on it (two deliberate lines, in your own config file; the model
   cannot add them). Use that only for workflows that just read and report.

   !!! warning "`safe: true` with `read_only: true` skips your approval"
       A safe webhook fires the moment the model or a department calls it, with whatever data it passes.
       If that n8n workflow posts, emails, pays or deletes anything, it does so without asking you.
       Leave both off for any workflow that reaches the outside world. A payload that looks like a key or token is
       never sent without approval, even to a safe webhook.

## Test it

```
nymrax ask "list my n8n workflows"
nymrax ask "n8n executions"
nymrax doctor
```

## The n8n 2.x trap

If you change an ACTIVE workflow through the API, n8n 2.x saves a draft and keeps running the old version. The change
only goes live after the workflow is deactivated and activated again. Use `n8n_reactivate` for that.

## Common problems

* `HTTP 401`: wrong or missing `N8N_API_KEY`, or the API is not enabled on your plan.
* Connection refused: check `base_url` and that n8n is running. From Docker use the host's address, not `localhost`.
* Webhook 404: in n8n, workflows must be active to answer on `/webhook/...` (not `/webhook-test/...`).
