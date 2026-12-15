# n8n workflow templates

Five importable n8n workflows that connect n8n to Nymrax. They hold no credentials, no workflow ids and no real
addresses. Everything you must fill in is a placeholder.

| File | What it does |
| --- | --- |
| `01-news-digest-to-slack.json` | Every morning, asks Nymrax for the latest news on a topic and posts it to a Slack channel. |
| `02-ask-nymrax-webhook.json` | A webhook you can call from anything. It sends `{"text": "..."}` to Nymrax and returns `{"answer": "..."}`. |
| `03-daily-text-post-drafter.json` | Every day, asks the marketing department for one short text post and tells you in Slack. It never posts anything. |
| `04-error-and-staleness-alert.json` | Slack alert when any n8n workflow fails, and an hourly check that Nymrax answers and that approvals are not piling up. |
| `05-approvals-waiting-reminder.json` | Every two hours, lists the requests waiting for your OK in Slack. It can only remind you: n8n can never approve or reject. |

## 1. Make Nymrax reachable

Nymrax listens on port 9101 (`nymrax serve`). Set an API token in your `.env` (`NYMRAX_API_TOKEN=...`; `nymrax setup`
makes one). That is the **API** token: n8n can ask questions, read and file requests, but it can never approve
anything. Approvals are decided by you with `NYMRAX_OWNER_TOKEN` (dashboard, terminal, Slack); never put the owner token
into n8n.

* n8n in Docker on the same machine: the templates already use `http://host.docker.internal:9101`. On Linux add
  `extra_hosts: ["host.docker.internal:host-gateway"]` to the n8n service in your compose file.
* n8n and Nymrax on one machine without Docker: change the address to `http://localhost:9101`.
* Different machines: use the address of the Nymrax machine on your private network. Do not expose Nymrax to the
  public internet.

The address lives in one place per workflow: the node named **Config** (field `nymrax_url`).

## 2. Create the credentials in n8n

Open **Credentials** in n8n and create:

1. **Nymrax API token** (type Header Auth): Name `Authorization`, Value `Bearer <your NYMRAX_API_TOKEN>`.
2. **Slack account** (type Slack API): a bot token with `chat:write` (and `chat:write.public` if the bot is not in the
   channel).
3. **Webhook caller key** (type Header Auth, only for workflow 02): Name `X-Nymrax-Key`, Value a long random
   string. Anyone with it can call that webhook, so keep it secret.

## 3. Import

In n8n: **Workflows > Import from file**, pick a template. The workflow is imported switched off. In each node that
shows a red warning (HTTP Request, Slack, Webhook) choose the credential you made above. Edit the **Config** node
(Slack channel names, topic, and so on), run it once with **Execute workflow**, then switch it on.

## What to know

* Template 03 only drafts. For every draft to land in the approval queue (instead of the vault output folder), set the
  marketing department to propose-only in `config.yaml`:
  `departments: {marketing: {tier: propose}}`. Posting itself always goes through Nymrax approvals.
* No template can approve. A workflow that calls the Nymrax API as `api` gets a 403 on `/approvals/<id>/approve`.
  If you want a button, have it open the dashboard.
* n8n 2.x blocks `$env` in nodes by default, which is why these templates use the **Config** node instead of
  environment variables.
* n8n 2.x trap: if you edit an ACTIVE workflow through the API, n8n saves a draft and keeps running the old version.
  Deactivate and activate it again. In Nymrax: "n8n_reactivate" (needs your approval).
