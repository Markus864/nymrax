# Social media (official APIs only)

Nymrax posts to social networks only through each network's own official API. There is no phone
automation, no browser automation and no scraping. Every post, reply and delete is an outward
action, so it waits in the approval queue until you approve it (posts use the `post_content`
approval kind, replies use `send_message`).

| Platform | Module | Sign-in | What it can do |
|---|---|---|---|
| YouTube | `youtube` | `nymrax connect youtube` | upload video or Short, list your videos, stats, read and reply to comments |
| Facebook Page + Instagram | `meta` | `nymrax connect meta` | Page posts, photos, videos, Reels, Instagram image, carousel and Reel, comment replies, stats |
| Threads | `threads` | `nymrax connect threads` | text and image posts, replies, stats |
| LinkedIn | `linkedin` | `nymrax connect linkedin` | text, image or link posts on your profile |
| X | `x` | keys in `.env`, or `nymrax connect x` | post, reply, delete, stats |
| TikTok | `tiktok` | `nymrax connect tiktok` | upload a video (direct or draft), stats |

Install the extra once: `pip install -e ".[social]"`.

## How `nymrax connect <platform>` works

1. Put the app keys in `~/.nymrax/.env` (listed per platform below).
2. Run `nymrax connect <platform>`. Nymrax prints a web address and tries to open your browser.
3. Approve access on the platform's own page. The browser then lands on
   `http://127.0.0.1:<port>/callback`, a tiny one-time server that only listens on your own
   computer. You see "Nymrax is connected" and the token is saved to
   `<data folder>/tokens/<platform>.json` (readable only by you).
4. If your computer cannot run the local server (a remote box, a locked-down network), run
   `nymrax connect <platform> --manual`. Approve in a browser on any machine, then paste the full
   address from the browser bar (the page itself will not load, that is fine).

`nymrax connect` calls the `connect()` function in each module, so an agent can also call
`nymrax.integrations.<module>.connect()` directly. Each platform has its own port in `config.yaml`
(`redirect_port`) and the redirect address must be registered in the app exactly as
`http://127.0.0.1:<port>/callback`.

Turn a platform on in `config.yaml` with `enabled: true`, then run `nymrax doctor`.

## Demo mode

With `NYMRAX_DEMO=1` every tool returns realistic fake results and never contacts the network.
Use it to see what a tool does before you connect anything.

---

## YouTube

**Tools:** `youtube_upload` (approval), `youtube_reply_comment` (approval), `youtube_my_videos`,
`youtube_stats`, `youtube_comments`.

1. Sign in at <https://console.cloud.google.com/>, create a project.
2. Enable **YouTube Data API v3** (APIs and Services, Library).
3. Set up the **OAuth consent screen**. Add yourself as a test user while the app is in Testing.
4. Credentials, Create credentials, **OAuth client ID**, type **Desktop app**. Copy the client ID and secret.
5. `.env`:
   ```
   YOUTUBE_CLIENT_ID=...
   YOUTUBE_CLIENT_SECRET=...
   ```
6. `config.yaml`:
   ```yaml
   integrations:
     youtube:
       enabled: true
       privacy: private        # private | unlisted | public
       category_id: "28"
       made_for_kids: false
       default_tags: []
       redirect_port: 8765
   ```
7. `nymrax connect youtube`. Scopes requested: `youtube.upload`, `youtube.force-ssl`, `youtube.readonly`.

**Realities**
- Uploads from an API project that has not passed YouTube's **API compliance audit** are locked
  to private. Apply at <https://support.google.com/youtube/contact/yt_api_form>. Until then, upload
  as private and publish in YouTube Studio.
- While the consent screen is in Testing, refresh tokens expire after 7 days. Publish the consent
  screen to Production (no review is needed for personal use with sensitive scopes under 100 users, but
  Google shows an "unverified app" warning) to stop that.
- Default quota is 10,000 units a day. One upload costs about 1,600, one comment reply about 50.
- A **Short** is a vertical video up to 3 minutes. Use `short=true` and Nymrax adds `#Shorts`.

## YouTube comment replies

**Job:** `nymrax.integrations.youtube_comments` (tool `youtube_comment_sweep`). It never posts. It drafts and files approvals.

Every `interval_hours` (default 4) a sweep:

1. lists your latest videos and their recent comments,
2. keeps comments that have no reply yet and that it has not handled before,
3. asks your crew model for a short reply (or to skip spam and abuse) and for any video idea the comment sparks,
4. files each reply as an approval through the gated `youtube_reply_comment` tool,
5. saves video ideas to `00-Inbox/Video-Ideas.md` in your vault and sends you a summary through `notify` (vault log, Slack, and Telegram if hooked up).

You then approve or reject each reply with `nymrax approvals`, the dashboard or Slack. Comments are treated as untrusted text: the model sees them only as quoted data, and replies are capped at 500 characters.

```yaml
integrations:
  youtube: {enabled: true}
  youtube_comments:
    enabled: true
    interval_hours: 4
    max_videos: 5
    max_comments_per_video: 20
    max_replies_per_run: 10
    reply_prefix: "(AI-assisted reply)"   # optional disclosure, added to every reply
    skip_authors: ["My Channel Name"]     # never reply to these display names
```

Run one sweep by hand with `nymrax ask "sweep youtube comments"`, or from Python with `youtube_comments.run_once()`. For the schedule call `youtube_comments.run_if_due()` from any scheduler as often as you like (it only works once per interval), or run `youtube_comments.run_loop()` as a small always-on process. Handled comment ids are remembered in `youtube_comments_state.json`, so nothing is drafted twice. If the model is down, the comment is simply retried next time.

## Meta (Facebook Page and Instagram)

**Tools:** `facebook_post`, `facebook_post_video`, `facebook_reply_comment`, `facebook_delete_post`,
`instagram_post_image`, `instagram_post_carousel`, `instagram_post_reel`, `instagram_reply_comment`
(all approval), plus `facebook_stats` and `instagram_stats`.

1. You need a Facebook **Page** you administer, and an Instagram **professional** (Business or Creator)
   account linked to that Page.
2. Create an app at <https://developers.facebook.com/apps/> (use case: Other, type: Business).
3. Add the Facebook Login product and add `http://127.0.0.1:8766/callback` to
   Valid OAuth Redirect URIs.
4. Permissions used: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`,
   `pages_manage_engagement`, `read_insights`, `instagram_basic`, `instagram_content_publish`,
   `instagram_manage_comments`, `instagram_manage_insights`, `business_management`.
5. `.env`:
   ```
   META_APP_ID=...
   META_APP_SECRET=...
   ```
6. `config.yaml`:
   ```yaml
   integrations:
     meta:
       enabled: true
       page_id: ""      # optional if you manage only one Page
       redirect_port: 8766
   ```
7. `nymrax connect meta`. It stores a Page token that does not expire plus your Page and Instagram ids.
   Prefer to paste a token yourself? Set `META_PAGE_ACCESS_TOKEN` and `page_id` / `ig_user_id`.

**Realities**
- **The app must be Live.** An app left in Development mode still accepts posts through the API, but
  the posts are visible only to people with a role on the app. Switch the app to **Live**
  (Settings, Basic, add a privacy policy URL and category, then flip the toggle). This is the most
  common "my post vanished" cause.
- Apps in Development mode work with your own accounts without App Review. Standard access is
  enough to post to a Page you own. If you later serve other people's accounts you need App Review
  and Business Verification.
- Instagram and Reels take a **public https address** for the image or video, not a local file.
  Host the file somewhere public first. Facebook video and photo posts accept local files.
- Instagram allows about 100 API-published posts per 24 hours. Images should be JPEG.
  Reels: vertical MP4, 3 to 90 seconds.
- Carousels take 2 to 10 images.

## Threads

**Tools:** `threads_post`, `threads_reply` (approval), `threads_stats`.

1. In the same Meta developer dashboard (<https://developers.facebook.com/apps/>), create an app and
   add the **Threads API** use case. Add yourself as a Threads Tester (App roles) and accept the
   invite in the Threads app (Settings, Account, Website permissions, Invites).
2. Add `http://127.0.0.1:8767/callback` as a redirect URI. If Meta insists on https, use
   `nymrax connect threads --manual` with an https page you control as the redirect address.
3. `.env`:
   ```
   THREADS_APP_ID=...
   THREADS_APP_SECRET=...
   ```
4. `config.yaml`: `integrations.threads.enabled: true`.
5. `nymrax connect threads`. Permissions: `threads_basic`, `threads_content_publish`,
   `threads_manage_replies`, `threads_read_replies`, `threads_manage_insights`.

**Realities**
- Posts are limited to 500 characters. About 250 API posts a day.
- The token lasts 60 days and Nymrax refreshes it automatically whenever it is within 7 days of ending
  and you use it. If Nymrax sits unused for more than 60 days, run `connect` again.
- Like Facebook, the app must be Live for posts to be public; testers can always see them.

## LinkedIn

**Tools:** `linkedin_post` (approval), `linkedin_stats`.

1. Create an app at <https://www.linkedin.com/developers/apps>. It needs a LinkedIn Page to attach to.
2. Products tab: add **Share on LinkedIn** and **Sign In with LinkedIn using OpenID Connect**.
   Both are self-serve.
3. Auth tab: add `http://127.0.0.1:8768/callback` as a redirect URL. Copy the client ID and secret.
4. `.env`:
   ```
   LINKEDIN_CLIENT_ID=...
   LINKEDIN_CLIENT_SECRET=...
   ```
5. `config.yaml`:
   ```yaml
   integrations:
     linkedin:
       enabled: true
       api_version: "202606"   # LinkedIn-Version header; raise it if LinkedIn says it is retired
       visibility: PUBLIC
   ```
6. `nymrax connect linkedin`. Scopes: `openid profile w_member_social`.

**Realities**
- The token lasts about 60 days and normal apps get no refresh token. Run `nymrax connect linkedin` again
  when it expires; `nymrax doctor` tells you.
- Posting to a **company page** needs the Community Management API, which LinkedIn approves
  per app. This integration posts as your own profile.
- Post analytics for a personal profile need the restricted `r_member_social` permission. Without it,
  `linkedin_stats` says so instead of guessing.

## X (Twitter)

**Tools:** `x_post`, `x_reply`, `x_delete_post` (approval), `x_stats`.

1. Sign in at <https://developer.x.com/en/portal/dashboard> and create a project and app.
2. **Plans:** posting through the API needs a paid plan with write access (Basic or higher; prices and
   limits change, check the portal). The free tier is very limited and X changes it often. Reading your own
   post stats also depends on the plan.
3. In the app's **User authentication settings** set permissions to **Read and write**.
   - Easiest: **OAuth 1.0a.** Generate API key, API key secret, Access token and Access token secret
     (regenerate the access token after setting Read and write).
     ```
     X_API_KEY=...
     X_API_SECRET=...
     X_ACCESS_TOKEN=...
     X_ACCESS_TOKEN_SECRET=...
     ```
   - Or **OAuth 2.0:** set type "Web App, Automated App or Bot", callback
     `http://127.0.0.1:8769/callback`, then
     ```
     X_CLIENT_ID=...
     X_CLIENT_SECRET=...
     ```
     and run `nymrax connect x`.
4. `config.yaml`:
   ```yaml
   integrations:
     x:
       enabled: true
       max_chars: 280    # raise (up to 25000) if your account has long posts
   ```

**Realities**
- If the OAuth 1.0a keys are all set they are used; otherwise the OAuth 2.0 token is used.
- Image upload uses the v2 media endpoint and needs the `media.write` scope on OAuth 2.0.
- `403` or `402` errors mean your plan does not include that action.

## TikTok

**Tools:** `tiktok_post_video` (approval), `tiktok_stats`.

1. Register at <https://developers.tiktok.com/> and create an app. Add the products **Login Kit** and
   **Content Posting API** (turn on **Direct Post** if you want to post without opening the TikTok app).
2. Scopes to request: `user.info.basic`, `user.info.stats`, `video.publish`, `video.upload`, `video.list`.
3. Add the redirect address. TikTok may refuse plain `http://127.0.0.1`. If so, set
   `integrations.tiktok.redirect_uri` to an https page you control (it only has to show the address
   bar) and connect with `--manual`.
4. `.env`:
   ```
   TIKTOK_CLIENT_KEY=...
   TIKTOK_CLIENT_SECRET=...
   ```
5. `config.yaml`:
   ```yaml
   integrations:
     tiktok:
       enabled: true
       mode: direct          # direct = post now, inbox = draft waiting in your TikTok app
       privacy: SELF_ONLY
   ```
6. `nymrax connect tiktok`.

**Realities**
- **Unaudited apps post privately.** Until TikTok audits your app, every Direct Post is forced to
  `SELF_ONLY` (only you can see it), no matter what privacy you ask for. Submit the audit in the developer
  portal (Content Posting API, app review) with a demo video of the flow. Also add your own TikTok
  account as a **Target User** while testing.
- `mode: inbox` uploads the video as a draft you finish inside the TikTok app. It needs only `video.upload`.
- Videos upload from a local file in chunks. Access tokens last 24 hours; Nymrax refreshes them using the
  refresh token (valid about a year).
- TikTok limits how many posts an account can make per day through the API.

## How to test

```
NYMRAX_DEMO=1 nymrax ask "youtube stats"     # fake data, no network
nymrax doctor                                # real check for enabled platforms
```

Then ask for a harmless private post (for example a YouTube upload with `privacy: private`, or a TikTok
`SELF_ONLY` post), approve it from the approval queue, and look at the platform to confirm it arrived.

## Common problems

- **"is not connected"**: run `nymrax connect <platform>`.
- **Browser says the redirect address is not allowed**: the address in the app settings must match
  `http://127.0.0.1:<port>/callback` exactly, or use `--manual`.
- **"cannot listen on 127.0.0.1"**: another program uses the port; change `redirect_port`.
- **Post exists but nobody can see it**: Meta app not Live, YouTube API project not audited, or TikTok app not audited.
- **Token expired**: LinkedIn (about 60 days) needs `connect` again; others refresh themselves.
- **Instagram "media not ready" or error**: the file address must be public https and serve the file
  without a login; use a JPEG image or an MP4 (H.264) video.
