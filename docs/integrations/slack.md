# Slack

Chat with your assistant from Slack, and approve or reject its requests by reacting with an emoji.

## What it does

- **Two-way chat.** Send the bot a direct message, or @mention it in a channel. It runs your text through the router and replies in the same thread.
- **Approvals by reaction.** Anything that needs your OK (a post, an email, a spend) is announced in the `#approvals` channel with its request id. React with a check mark or thumbs up to approve (the action then runs). React with an X or thumbs down to reject (nothing runs).
- **Talks to you.** The `slack_post_message` tool lets the assistant post into your own workspace, for example a daily summary in a `dept-<name>` channel. This is not gated because it never leaves your workspace.

Only you can use it. By default the assistant answers only the workspace's primary owner, and only the owner's reactions count.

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
    is_enabled: false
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
```

Install the extra: `pip install "nymrax[slack]"`.

To find a Slack user id: click the person's profile, then the three dots, then **Copy member ID**.

## Run and test

1. Start the listener: `python -c "from nymrax.integrations.slack import run_listener; run_listener()"` (or use the `nymrax` command your install provides for listeners).
2. Check the connection: `nymrax doctor` should show Slack as healthy (it calls Slack's `auth.test`).
3. Send the bot a DM: "what is the weather". You should get a threaded reply and a small eyes reaction while it works.
4. Ask it to do something that needs approval. A message appears in `#approvals`. React with a check mark and watch the thread reply.

You can try everything without keys: set `NYMRAX_DEMO=1` and the tools return fake data without touching the network.

## Common problems

- **No reply to DMs.** Turn on the Messages tab (the manifest does this), and check the app has the `message.im` event and `im:history` scope. Re-install the app after changing scopes.
- **`not_in_channel` when posting.** Invite the bot to the channel with `/invite @Nymrax`.
- **Bot ignores a channel message.** In channels it answers @mentions only, unless the channel is listed in `command_channels`.
- **Reactions do nothing.** Make sure `reaction_added` is subscribed and the reaction is on the bot's approval message itself, not a reply. Only the owner (or `allowed_user_ids`) counts.
- **Bot ignores you.** You are not the workspace primary owner. Put your member id in `allowed_user_ids`.
- **`invalid_auth` or health check fails.** Re-copy the tokens; the bot token starts with `xoxb-` and the app token with `xapp-`.
- **Approvals made from the command line or dashboard are not announced.** Requests are announced by the process that runs the listener; ones created in other processes can still be decided with `nymrax approvals`.
