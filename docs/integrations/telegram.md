# Telegram

Chat with your assistant from the Telegram app, and get its alerts there. It uses the official Bot API with long polling, so you need no public URL, no webhook and no extra package.

## What it does

- **Two-way chat.** Message your bot and it runs your text through the router, the same as the terminal or Slack, and replies in Markdown.
- **Alerts.** `send(text)` and the `telegram_send_message` tool message you. Hook `notify_sink` into `notify.SINKS` to receive briefings and failure alerts there too.
- **Owner only.** Only the chat id in `owner_chat_id` is answered. Any other chat gets no reply at all, so someone who finds your bot learns nothing. With no id set, the bot answers nobody. Only private chats count; a group is ignored even if it contains you.
- **No approvals by default.** Typing `approve ...` or `reject ...` in Telegram is answered with a note and does nothing. Telegram is not a trusted approval surface (anyone who gets into your Telegram account would also get your approvals). Decide approvals in the terminal, the dashboard or Slack.

## Create the bot

1. In Telegram, open **@BotFather** and send `/newbot`. Pick a name and a username ending in `bot`.
2. Copy the token BotFather gives you (it looks like `123456:ABC...`). Put it in `~/.nymrax/.env`:
   ```
   TELEGRAM_BOT_TOKEN=...
   ```
3. Send your new bot any message (for example "hello") so a chat exists.
4. Find your chat id: open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser (replace `<TOKEN>` with your token) and read `message.chat.id`. Do not share that page, it contains your token in its address.
5. `config.yaml`:
   ```yaml
   integrations:
     telegram:
       enabled: true
       owner_chat_id: "<your chat id>"
       allow_approvals: false
       notify: true
   ```
6. Check it and start it:
   ```bash
   nymrax doctor
   nymrax run telegram
   ```

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Turn the integration on. |
| `owner_chat_id` | empty | The one private chat allowed to talk to the bot. Empty means nobody. |
| `allow_approvals` | `false` | Let `approve` and `reject` reach the router. They still only work if `telegram` is in the router's trusted surfaces. Leave it off. |
| `notify` | `true` | Forward `notify.notify()` alerts to your chat. |
| `poll_timeout` | `30` | Seconds each poll waits for news. |

## Notes

- Long replies are split into parts under Telegram's 4096-character limit. If Telegram cannot parse the Markdown in a reply, it is sent again as plain text.
- The last handled update is remembered in `telegram_state.json` in your data folder, so a restart never answers the same message twice.
- Telegram bots in a long-poll loop and a webhook cannot both run. `nymrax run telegram` clears any webhook first.
- Your token only ever lives in `.env`. Error messages and logs have it removed.
