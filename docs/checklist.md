# Checklist: what you need

Run `nymrax checklist` for a personal version that ticks off what you already have.

## Everyone

- [ ] Python 3.11, 3.12 or 3.13 (or Docker)
- [ ] A model: Ollama on your machine (free) or a key from one of the providers below
- [ ] About 1 GB of disk for Nymrax; more for local models

| Model provider | Key | Get it |
|---|---|---|
| Ollama (local, free) | `-` | https://ollama.com/download |
| Anthropic Claude | `ANTHROPIC_API_KEY` | https://console.anthropic.com/ |
| OpenAI | `OPENAI_API_KEY` | https://platform.openai.com/api-keys |
| Google Gemini | `GEMINI_API_KEY` | https://aistudio.google.com/apikey |
| OpenRouter (many models, one key) | `OPENROUTER_API_KEY` | https://openrouter.ai/keys |
| Any OpenAI-compatible server (LM Studio, vLLM, Groq ...) | `OPENAI_COMPATIBLE_API_KEY` | - |
| Demo (no model, canned answers) | `-` | - |

## Per integration (only the ones you turn on)

### n8n

See your n8n workflows and recent runs, switch workflows on or off, and trigger webhooks. Changes and unsafe triggers wait for your approval.

- [ ] n8n (self-hosted with Docker or npm, or n8n Cloud)
- [ ] `N8N_API_KEY`: n8n API key - n8n > Settings > n8n API > Create an API key
- [ ] `N8N_WEBHOOK_SECRET`: Shared secret sent with webhook triggers (optional) - Any long random string; set the same value in the webhook's Header Auth credential (optional)
- [ ] Setup guide: [integrations/n8n.md](integrations/n8n.md)

### Live avatar (LiveKit + HeyGen LiveAvatar) (paid service)

A talking video avatar you can speak with in real time from a browser or phone. Billed per minute by LiveAvatar; sessions are capped and always stopped.

- [ ] `pip install "nymrax[avatar]"`
- [ ] faster-whisper (pip install faster-whisper) for local speech-to-text, or use stt_provider: elevenlabs
- [ ] `LIVEKIT_URL`: LiveKit server URL (wss://...) - https://cloud.livekit.io (project settings) or your own LiveKit server
- [ ] `LIVEKIT_API_KEY`: LiveKit API key - LiveKit Cloud: Settings > Keys
- [ ] `LIVEKIT_API_SECRET`: LiveKit API secret - LiveKit Cloud: Settings > Keys
- [ ] `LIVEAVATAR_API_KEY`: HeyGen LiveAvatar API key - https://app.liveavatar.com/developers
- [ ] `ELEVENLABS_API_KEY`: ElevenLabs key (the avatar's voice) - https://elevenlabs.io/app/settings/api-keys (optional)
- [ ] `OPENAI_API_KEY`: OpenAI key (only if tts_provider is openai) - https://platform.openai.com/api-keys (optional)
- [ ] Setup guide: [integrations/avatar.md](integrations/avatar.md)

### Slack

Talk to your assistant from Slack (DMs and @mentions) and approve or reject its requests with an emoji reaction.

- [ ] `pip install "nymrax[slack]"`
- [ ] `SLACK_BOT_TOKEN`: Bot token (starts with xoxb-) - api.slack.com/apps > your app > OAuth & Permissions > Bot User OAuth Token
- [ ] `SLACK_APP_TOKEN`: App-level token (starts with xapp-) - api.slack.com/apps > your app > Basic Information > App-Level Tokens (scope connections:write)
- [ ] Setup guide: [integrations/slack.md](integrations/slack.md)

### Google Workspace (Gmail, Calendar, Drive, Sheets, Tasks)

Read and search your mail, draft or send email (send needs your approval), view and add calendar events, search Drive, read and append to Sheets, and manage Google Tasks. Uses an OAuth client you create in your own Google Cloud project.

- [ ] `pip install "nymrax[google]"`
- [ ] Setup guide: [integrations/google.md](integrations/google.md)

### News headlines (RSS and NewsAPI)

Latest headlines from the RSS/Atom feeds you choose. Optional NewsAPI key for topic search.

- [ ] `NEWSAPI_KEY`: NewsAPI key (optional, for topic search) - https://newsapi.org/register (optional)
- [ ] Setup guide: [integrations/info.md](integrations/info.md)

### Weather (Open-Meteo)

Current weather and today's forecast for your town. Free, no account.

- [ ] Setup guide: [integrations/info.md](integrations/info.md)

### Web search (Brave, Tavily, Perplexity, SearXNG) (paid service)

Search the web and get results (or a cited answer from Perplexity). You choose the backend.

- [ ] SearXNG (only if you pick that backend; self-hosted, no key)
- [ ] `BRAVE_API_KEY`: Brave Search API key - https://brave.com/search/api/ (optional)
- [ ] `TAVILY_API_KEY`: Tavily API key - https://app.tavily.com/ (optional)
- [ ] `PERPLEXITY_API_KEY`: Perplexity API key - https://www.perplexity.ai/settings/api (optional)
- [ ] Setup guide: [integrations/info.md](integrations/info.md)

### LinkedIn

Publish text, image or link posts to your LinkedIn profile. Posting waits for your approval.

- [ ] `pip install "nymrax[social]"`
- [ ] `LINKEDIN_CLIENT_ID`: LinkedIn app client ID - https://www.linkedin.com/developers/apps
- [ ] `LINKEDIN_CLIENT_SECRET`: LinkedIn app client secret - https://www.linkedin.com/developers/apps
- [ ] Setup guide: [integrations/social.md#linkedin](integrations/social.md#linkedin)

### Meta (Facebook Page + Instagram)

Post to a Facebook Page and an Instagram professional account, reply to comments, read post stats. Everything outward waits for your approval.

- [ ] `pip install "nymrax[social]"`
- [ ] `META_APP_ID`: Meta app ID (only needed for `nymrax connect meta`) - https://developers.facebook.com/apps/ (optional)
- [ ] `META_APP_SECRET`: Meta app secret (only needed for `nymrax connect meta`) - https://developers.facebook.com/apps/ (optional)
- [ ] `META_PAGE_ACCESS_TOKEN`: Page access token (skip if you use `nymrax connect meta`) - https://developers.facebook.com/tools/explorer/ (optional)
- [ ] Setup guide: [integrations/social.md#meta-facebook-page-and-instagram](integrations/social.md#meta-facebook-page-and-instagram)

### Threads

Post text or an image to Threads, reply to posts, read per-post stats. Posting waits for your approval.

- [ ] `pip install "nymrax[social]"`
- [ ] `THREADS_APP_ID`: Threads app ID (Meta developer dashboard, Threads use case) - https://developers.facebook.com/apps/ (optional)
- [ ] `THREADS_APP_SECRET`: Threads app secret - https://developers.facebook.com/apps/ (optional)
- [ ] `THREADS_ACCESS_TOKEN`: Long-lived Threads token (skip if you use `nymrax connect threads`) - https://developers.facebook.com/docs/threads/get-started/long-lived-tokens (optional)
- [ ] Setup guide: [integrations/social.md#threads](integrations/social.md#threads)

### TikTok (Content Posting API)

Upload a video to TikTok (direct post or draft in your app) and read your video stats. Posting waits for your approval. Unaudited apps can only post privately.

- [ ] `pip install "nymrax[social]"`
- [ ] `TIKTOK_CLIENT_KEY`: TikTok app client key - https://developers.tiktok.com/apps/
- [ ] `TIKTOK_CLIENT_SECRET`: TikTok app client secret - https://developers.tiktok.com/apps/
- [ ] Setup guide: [integrations/social.md#tiktok](integrations/social.md#tiktok)

### X (Twitter) (paid service)

Post, reply to and delete posts on X, and read your own post stats. Everything outward waits for your approval.

- [ ] `pip install "nymrax[social]"`
- [ ] `X_API_KEY`: API key (consumer key), OAuth 1.0a - https://developer.x.com/en/portal/dashboard (optional)
- [ ] `X_API_SECRET`: API key secret, OAuth 1.0a - https://developer.x.com/en/portal/dashboard (optional)
- [ ] `X_ACCESS_TOKEN`: Access token, OAuth 1.0a (must have Read and Write) - https://developer.x.com/en/portal/dashboard (optional)
- [ ] `X_ACCESS_TOKEN_SECRET`: Access token secret, OAuth 1.0a - https://developer.x.com/en/portal/dashboard (optional)
- [ ] `X_CLIENT_ID`: OAuth 2.0 client ID (only for `nymrax connect x`) - https://developer.x.com/en/portal/dashboard (optional)
- [ ] `X_CLIENT_SECRET`: OAuth 2.0 client secret (only for `nymrax connect x`) - https://developer.x.com/en/portal/dashboard (optional)
- [ ] Setup guide: [integrations/social.md#x-twitter](integrations/social.md#x-twitter)

### YouTube (Data API v3)

Upload videos and Shorts, list your videos, read stats and comments, reply to comments. Uploads and replies wait for your approval.

- [ ] `pip install "nymrax[social]"`
- [ ] `YOUTUBE_CLIENT_ID`: Google OAuth client ID (Desktop app) - https://console.cloud.google.com/apis/credentials
- [ ] `YOUTUBE_CLIENT_SECRET`: Google OAuth client secret - https://console.cloud.google.com/apis/credentials
- [ ] Setup guide: [integrations/social.md#youtube](integrations/social.md#youtube)

### Cameras and vision

Look through webcams and IP cameras, describe what is seen with a vision model, keep a history, make a daily digest and alert when something changes.

- [ ] `pip install "nymrax[vision]"`
- [ ] Optional: an RTSP bridge for cameras that don't speak RTSP
- [ ] Optional: Ollama with a vision model (moondream or llava) to keep images fully local
- [ ] Setup guide: [integrations/cameras.md](integrations/cameras.md)

### Voice (speech in, speech out)

Talk to Nymrax. Local speech-to-text with faster-whisper, spoken answers through ElevenLabs, Kokoro or your system voice, and an optional wake-word loop.

- [ ] `pip install "nymrax[voice]"`
- [ ] PortAudio (microphone and speaker)
- [ ] ffmpeg (optional, for odd audio formats)
- [ ] `ELEVENLABS_API_KEY`: ElevenLabs API key (only for the elevenlabs voice) - https://elevenlabs.io/app/settings/api-keys (optional)
- [ ] Setup guide: [integrations/voice.md](integrations/voice.md)
