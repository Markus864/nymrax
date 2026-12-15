# Slack

Chat with your assistant from Slack, and approve or reject its requests with buttons or an emoji.

## What it does

- **Two-way chat.** Send the bot a direct message, or @mention it in a channel. It runs your text through the router and replies in the same thread.
- **Approvals with buttons or reactions.** Anything that needs your OK (a post, an email, a spend) is announced in the `#approvals` channel as a card: the request id, the exact text that will go out, what the independent reviewer said, and **Approve** and **Drop** buttons. You can also react with a check mark or thumbs up (approve) or an X or thumbs down (reject). Buttons and reactions take the same path: approving runs the action once, rejecting runs nothing.
- **The card tells you what happened.** After a decision the buttons disappear and the card says who decided, when, and the result ("approved and done", or why it did not run).
- **High-risk kinds need a second step.** For the kinds in `confirm_kinds` (default `delete_data`, `spend_money`, `send_message`), reply `CONFIRM apv-...` (with that request's id, exactly) in the card's thread first. Then Approve works. A button or emoji alone never approves them.
- **Only the owner decides.** Set `owner_user_id` to your member id. Anyone else pressing a button, reacting, or typing CONFIRM is ignored. A double click, or a button after a reaction, never decides twice.
- **Text that is too long to read in Slack cannot be approved there.** The card then shows only Drop; approve it in the dashboard or terminal where you can read all of it.
- **Rejected posts are rewritten.** Drop a post and (unless `approvals.redraft.enabled` is false) the marketing crew gets the rejected draft plus your reason (type your reason as a reply in the card's thread before pressing Drop). The new draft goes through the same review and comes back as a new card. At most two rewrites per post; nothing is ever posted without your approval.
- **Talks to you.** The `slack_post_message` tool lets the assistant post into your own workspace, for example a daily summary in a `dept-<name>` channel. It posts straight away only to your notify and approvals channels. Any other channel or person gets an approval request first, because a post there is seen by other people.

Only you can use it. By default the assistant answers only the workspace's primary owner, and only the owner's buttons, reactions and CONFIRM replies count.

## Sign up

Slack is free. Make a workspace for yourself at https://slack.com/get-started if you do not have one.

## Create the Slack app

1. Go to https://api.slack.com/apps and click **Create New App**, then **From a manifest**.
2. Pick your workspace, choose **YAML**, and paste this (change the two names if you like):

```yaml
display_information:
  name: Nymrax
  description: Personal AI assistant
features:
  bot_user:
    display_name: Nymrax
    always_online: true
  app_home:
    home_tab_enabled: false
    messages_tab_enabled: true
    messages_tab_read_only_enabled: false
oauth_config:
  scopes:
    bot:
      - app_mentions:read
      - channels:history
      - channels:read
      - chat:write
      - files:write
      - groups:history
      - groups:read
      - im:history
      - im:read
      - im:write
      - reactions:read
      - reactions:write
      - users:read
settings:
  event_subscriptions:
    bot_events:
      - app_mention
      - message.channels
      - message.groups
      - message.im
      - reaction_added
  interactivity:
    is_enabled: true
  org_deploy_enabled: false
  socket_mode_enabled: true
  token_rotation_enabled: false
```

3. Click **Create**, then **Install to Workspace** and allow it.
4. Copy the **Bot User OAuth Token** (starts with `xoxb-`) from **OAuth & Permissions**.
5. Under **Basic Information**, find **App-Level Tokens**, click **Generate Token and Scopes**, add the scope `connections:write`, and copy the token (starts with `xapp-`).
6. In Slack, create a channel called `approvals` and invite the bot: type `/invite @Nymrax` in it. Do the same for any `dept-...` channel you want it to post in.

## Configure

Add the keys to your `.env` file:

```
SLACK_BOT_TOKEN=xoxb-...
SLACK_APP_TOKEN=xapp-...
```

Add this to `config.yaml`:

```yaml
integrations:
  slack:
    enabled: true
    approvals_channel: approvals
    department_channel_prefix: "dept-"
    allowed_user_ids: []        # empty = owner only. Or list ids like ["U012ABCDEF"]
    command_channels: []        # channels where every message is a command, e.g. ["assistant"]
    bot_handles: []             # extra words that address the bot, e.g. ["nymrax"]
    owner_user_id: "U012ABCDEF" # the only person who may press Approve/Drop, react, or CONFIRM
    confirm_kinds: [delete_data, spend_money, send_message]   # these also need "CONFIRM <id>" in the thread

approvals:
  redraft:
    enabled: true               # a dropped post goes back to the crew with your reason
    department: marketing
    max_rounds: 2
```

Install the extra: `pip install "nymrax[slack]"`.

Buttons need **Interactivity** switched on. The manifest above does it (`interactivity: is_enabled: true`); with Socket Mode no request URL is needed. If you made the app before this option existed, open **Interactivity & Shortcuts** in the app settings and turn it on.

To find a Slack user id: click the person's profile, then the three dots, then **Copy member ID**.

## Run and test

1. Start the listener: `python -c "from nymrax.integrations.slack import run_listener; run_listener()"` (or use the `nymrax` command your install provides for listeners).
2. Check the connection: `nymrax doctor` should show Slack as healthy (it calls Slack's `auth.test`).
3. Send the bot a DM: "what is the weather". You should get a threaded reply and a small eyes reaction while it works.
4. Ask it to do something that needs approval. A card appears in `#approvals`. Press **Approve** and watch the card change and the thread reply. Reactions work the same way.

You can try everything without keys: set `NYMRAX_DEMO=1` and the tools return fake data without touching the network.

## Common problems

- **No reply to DMs.** Turn on the Messages tab (the manifest does this), and check the app has the `message.im` event and `im:history` scope. Re-install the app after changing scopes.
- **`not_in_channel` when posting.** Invite the bot to the channel with `/invite @Nymrax`.
- **Bot ignores a channel message.** In channels it answers @mentions only, unless the channel is listed in `command_channels`.
- **Buttons do nothing or Slack shows a warning triangle.** Interactivity is off. Turn it on (see above) and restart the listener. Cards posted before that keep dead buttons: react instead, or ask for a new card.
- **I pressed Approve and it asked for CONFIRM.** The kind is in `confirm_kinds`. Reply `CONFIRM <id>` in the card's thread (from your own account), then press Approve.
- **Reactions do nothing.** Make sure `reaction_added` is subscribed and the reaction is on the bot's approval message itself, not a reply. Only the owner (or `allowed_user_ids`) counts.
- **Bot ignores you.** You are not the workspace primary owner. Put your member id in `allowed_user_ids`.
- **`invalid_auth` or health check fails.** Re-copy the tokens; the bot token starts with `xoxb-` and the app token with `xapp-`.
- **Approvals made from the command line or dashboard are not announced.** Requests are announced by the process that runs the listener; ones created in other processes can still be decided with `nymrax approvals`.

- **The rewrite never arrives.** Redrafts run as a scheduled job (`redraft_post`). Import `nymrax.approvals.redraft` in the process that runs the scheduler (the Slack listener already does).
- **Saying `approve apv-...` in a chat message.** That chat command is a separate path and does not ask for CONFIRM; use the card for high-risk kinds.
