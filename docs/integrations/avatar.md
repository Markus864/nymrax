# Live avatar

A talking video face you can have a real voice conversation with, from a browser or your phone.
You speak, the avatar answers out loud with its lips moving, and the answer comes from your own
Nymrax (the same brain that handles your chat messages).

## Read this first: it costs money

- LiveAvatar (HeyGen) **bills by the minute while a session is running**. LITE mode, which Nymrax
  uses, is about 1 credit per minute. Check the current price on your LiveAvatar plan page before you start.
- Your voice (ElevenLabs or OpenAI) and, if you use it, the cloud speech-to-text also cost a little per use.
- LiveKit Cloud has a free tier that is plenty for personal use. Check its limits on their pricing page.
- Nymrax protects you, but it cannot protect you from forgetting to read the bill:
  - Every session has a hard time limit (`max_session_minutes`, default 15). The same limit is sent to
    LiveAvatar, so the provider ends the session even if your computer crashes.
  - A session stops by itself after 2 minutes of silence (`idle_stop_seconds`), 20 seconds after you
    close the page, or 90 seconds after it starts if you never join.
  - Only one session can run at a time (`max_concurrent_sessions`).
  - Anything overdue is stopped the next time any avatar tool runs.
- Start with a short test: leave `max_session_minutes` at 3 until you are happy with it.

## What you need

| What | Where | Cost |
|---|---|---|
| LiveKit (carries the video and sound) | https://cloud.livekit.io (free tier) or your own self-hosted server: https://docs.livekit.io/home/self-hosting/ | free tier |
| LiveAvatar account (the face) | https://app.liveavatar.com | per minute |
| A voice for the avatar | ElevenLabs https://elevenlabs.io or OpenAI https://platform.openai.com | small per use |
| Speech-to-text | `faster-whisper` on your computer (free) or ElevenLabs | free / small |

## Step by step

### 1. LiveKit

1. Sign up at https://cloud.livekit.io and create a project.
2. Open **Settings > Keys** and create a key. Copy three things: the **URL** (starts with `wss://`),
   the **API key** and the **API secret**.
3. Self-hosting instead? Run the LiveKit server, then use its `ws://` / `wss://` address and the key and
   secret from its config. Your phone needs to reach it, so a plain `localhost` address will only work on the same computer.

### 2. LiveAvatar

1. Sign up at https://app.liveavatar.com.
2. Open https://app.liveavatar.com/developers and create an **API key**.
3. Open https://app.liveavatar.com/avatars, pick a ready-made avatar (or make your own) and copy its **avatar id**
   (a long code with dashes). The avatar must work in LITE mode; the public ones do.

### 3. A voice

Easiest is ElevenLabs: create an API key at https://elevenlabs.io/app/settings/api-keys, then pick a voice
in the Voice Library and copy its **voice id**. If you leave `voice_id` empty, a default public voice is used.
To use OpenAI instead, set `tts_provider: openai` and `voice_id` to a voice name such as `alloy`.

### 4. Install the extras

```
pip install "nymrax[avatar]"
pip install faster-whisper        # local speech-to-text (skip if you set stt_provider: elevenlabs)
```

### 5. Keys: add to `.env` (in your Nymrax home folder)

```
LIVEKIT_URL=wss://your-project.livekit.cloud
LIVEKIT_API_KEY=your-livekit-key
LIVEKIT_API_SECRET=your-livekit-secret
LIVEAVATAR_API_KEY=your-liveavatar-key
ELEVENLABS_API_KEY=your-elevenlabs-key
# OPENAI_API_KEY=only-if-tts_provider-is-openai
```

### 6. Settings: add to `config.yaml`

```yaml
integrations:
  avatar:
    enabled: true
    avatar_id: "paste-the-avatar-id-here"
    max_session_minutes: 15      # hard limit per session
    idle_stop_seconds: 120       # stop after this much silence
    video_quality: medium        # low | medium | high | very_high
    voice_id: ""                 # ElevenLabs voice id (blank = default voice)
    greeting: "Hi, I'm here. What can I help with?"   # blank for no greeting
    client_url: ""               # optional, see "How your phone or browser joins"
```

Other settings you may want: `tts_provider`, `tts_model`, `stt_provider` (`faster_whisper` or `elevenlabs`),
`stt_model` (`base.en` is fast; `small.en` is more accurate), `language`, `voice_threshold` (raise it if the
avatar reacts to background noise), `end_of_speech_seconds` (how long a pause means you finished).

## How your phone or browser joins

Starting a session gives you three things: the LiveKit **URL**, a **token** that lets you into the room
(valid only for that session), and the **room name**. Join with any LiveKit client:

- **Quickest test, no coding:** open https://meet.livekit.io, choose the **Custom** tab, paste the URL and the token,
  allow the microphone, and connect. You will see the avatar and can talk to it. This works on a phone browser too.
- **Your own page or app:** use a LiveKit client library (https://docs.livekit.io/home/client/connect/ for web, iOS, Android
  and React Native). Connect with the URL and token, publish your microphone, and show the avatar's video and audio.
- **A link from Nymrax:** put the address of your page in `client_url`. The start result then includes a `join_url`
  of the form `your-page#url=...&token=...`. The details sit after the `#` so they are never sent to a web server.

Keep the token private; anyone who has it can join that one session until it ends.

## Using it

- From the Nymrax server or app: call the start endpoint (`POST /avatar/start`), join with the result, talk, then
  call `POST /avatar/stop`. Always stop when you finish; do not rely on the automatic stop.
- From chat: "start an avatar session" and "stop the avatar" work as commands. "avatar sessions" lists what is running.
- From the command line (for debugging): `python -m nymrax.integrations.avatar --session <id>` runs the agent for a
  session that is already started.

The tools are:

| Tool | What it does |
|---|---|
| `start_avatar_session` | Opens a room, starts the avatar, launches the listening agent, returns `room`, `token`, `session_id`, `livekit_url`, `join_url`, `max_minutes`. |
| `stop_avatar_session` | Stops the session and the billing. Leave `session_id` blank to stop all. |
| `active_sessions` | Shows running sessions with minutes used and minutes left. Also stops any that are overdue. |

These are not behind the approval gate because you are starting your own session from your own app. The
time limit, idle stop and one-session rule are what keep the cost bounded.

## How it works (short)

1. `start_avatar_session` creates a LiveKit room and three passes: one for you, one for the agent, one for the avatar.
2. It asks LiveAvatar to start a LITE session that joins **your** room as the avatar. LiveAvatar returns a control
   connection used to hand it audio.
3. The agent joins the room and listens only to you. It ignores the avatar's own sound, otherwise it would hear itself and
   reply forever. While the avatar is talking the agent also stops listening, so speaker echo does not start a loop.
4. When you pause, the agent turns your speech into text, asks Nymrax (`router.core.handle(text, surface="avatar")`),
   turns the reply into speech, and sends the audio to LiveAvatar, which plays it and moves the lips.
5. Session records are kept in `avatar_sessions.json` in your Nymrax data folder (owner-only where the system allows it), so a
   restart can still stop a running session.

You cannot interrupt the avatar while it is talking. Wait for it to finish.

## Test it

1. With no keys, set `NYMRAX_DEMO=1`. Starting a session returns fake data and costs nothing:
   `python -m pytest tests/test_avatar.py -q`.
2. For a real check, fill in the keys and settings, then run the Nymrax health check for `avatar`. It confirms the avatar id is set,
   LiveKit answers and LiveAvatar accepts your key (no session is started, nothing is billed).
3. Start a real session with `max_session_minutes: 3`, join with https://meet.livekit.io, say hello, then stop it.
   Open the LiveAvatar dashboard and confirm the session shows as ended.

## Common problems

- **"an avatar session is already running"**: stop it with `stop_avatar_session`, or look at `active_sessions`.
- **"could not reach LiveAvatar to stop the session; call stop again"**: your internet dropped. Call stop again. The record is kept on purpose.
  LiveAvatar will also end it by itself at the time limit.
- **The avatar's face appears but it says nothing**: the agent is not running. Read `avatar_<id>.log` in your Nymrax logs folder.
  Usual causes: `faster-whisper` not installed, a wrong or missing voice key, or `nymrax[avatar]` not installed.
- **It replies to itself or to the room noise**: use headphones, or raise `voice_threshold`.
- **LiveAvatar says the avatar cannot be used**: pick a public avatar from the avatars page, or check that your plan allows LITE mode.
- **Phone cannot connect**: LiveKit must be reachable from the phone. LiveKit Cloud always is; a self-hosted server on your home
  network is not, unless the phone is on the same network or you expose it.
- **Costs keep running**: run `active_sessions`, then `stop_avatar_session`, and check the LiveAvatar dashboard.
