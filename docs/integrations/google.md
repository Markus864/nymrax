# Google Workspace (Gmail, Calendar, Drive, Sheets, Tasks)

## What it does

| Tool | What it does | Needs your approval? |
|---|---|---|
| `gmail_search`, `gmail_read` | Search, list and read mail ("check my email", "unread emails") | No |
| `gmail_summarize` | A few bullets with asks and deadlines. The message text goes to your configured model, so with a cloud model it leaves your machine. | No |
| `gmail_draft` | Save a draft in Gmail (nothing is sent) | No (a write tool, see below) |
| `gmail_draft_reply` | Save a reply to a message as a draft in the same thread, addressed to the sender only | No (a write tool) |
| `gmail_send` | Send an email | **Yes** (`send_message`) |
| `calendar_list`, `calendar_next_meeting` | Upcoming events, and the next timed one ("what's on my calendar", "next meeting") | No |
| `calendar_create` | Add an event | **Yes only when you add guests** (Google emails them). With no guests it only changes your own calendar and runs at once (a write tool). |
| `calendar_create_nl` | Add an event to your own calendar from plain words: "schedule Strategy Review tomorrow at 3 PM for 30 minutes". Never invites anyone. | No (a write tool) |
| `calendar_delete` | Delete an event (guests are not emailed) | **Yes** (`delete_data`) |
| `drive_search` | Search all of Drive by name or text, read only. `in_folder: true` limits it to your Nymrax folder. | No |
| `drive_list_folder`, `drive_read` | List and read files in your Nymrax Drive folder. Reads text, Google Docs/Sheets/Slides, docx, xlsx and pdf. | No |
| `drive_write_text`, `drive_upload`, `drive_rename` | Save a text file, upload a local file, or rename a file, inside your Nymrax Drive folder only. Never overwrite. | No (write tools) |
| `drive_delete` | Move a file in the folder to the Drive trash (recoverable for 30 days). The request names the file's id, and only that id is trashed when you approve. | **Yes** (`delete_data`) |
| `sheets_read` | Read cells from a sheet | No |
| `sheets_append` | Add rows to the end of a sheet (never overwrites) | **Yes by default.** Only `gate_sheet_writes: false` written in your config turns the approval off. A missing setting counts as "ask". |
| `tasks_list` | Your open tasks, with ids | No |
| `tasks_add` | Add a task. `due` takes plain words: tomorrow, friday, in 3 days, next week, Dec 18, 2026-12-18. Google keeps the date only. | No (a write tool) |
| `tasks_complete`, `tasks_uncomplete` | Mark a task done or reopen it, by title (or part of it) or id | No (write tools) |
| `tasks_delete`, `tasks_clear_completed` | Delete one task, or clear all completed tasks | **Yes** (`delete_data`) |

**Write tools** (`calendar_create` without guests, `calendar_create_nl`, `gmail_draft`, `gmail_draft_reply`, `drive_write_text`, `drive_upload`, `drive_rename`, `tasks_add`, `tasks_complete`, `tasks_uncomplete`) change your own accounts but nothing leaves them and each is easy to undo, so they run without asking. Crews that are read-only never get them; crews that can execute do. Everything that emails other people, or deletes, waits for your approval.

It uses an OAuth client that you create in your own Google Cloud project. Nothing is shared with anyone else, and Nymrax never sees your Google password.

## Step by step

1. **Install the Google libraries:** `pip install "nymrax[google]"`
2. **Create a project.** Go to https://console.cloud.google.com/projectcreate, name it (for example "Nymrax"), and create it. Make sure it is selected in the top bar.
3. **Turn on each API.** Open https://console.cloud.google.com/apis/library and enable all of these (search by name, click Enable):
   - Gmail API
   - Google Calendar API
   - Google Drive API
   - Google Sheets API
   - Google Tasks API
4. **Set up the consent screen.** Go to https://console.cloud.google.com/apis/credentials/consent
   - User type: **External**. Fill in the app name and your email. Save.
   - Leave publishing status on **Testing**.
   - Under **Test users**, click Add users and add **your own Google address**. Only listed test users can sign in.
   - Under Data access (scopes) you can skip adding scopes. Nymrax asks for them at sign-in.
5. **Create the client.** Go to https://console.cloud.google.com/apis/credentials, click Create credentials, then OAuth client ID. Application type: **Desktop app**. Create it, then click **Download JSON**.
6. **Save the file** as `google_client_secret.json` inside your Nymrax home folder (the `NYMRAX_HOME` folder, `~/.nymrax` by default). Or save it anywhere and point `client_secret_file` at it (below).
7. **Add the config** to `config.yaml`:

   ```yaml
   integrations:
     google:
       enabled: true
       client_secret_file: ""        # empty = <NYMRAX_HOME>/google_client_secret.json
       calendar_id: primary
       tasklist_id: "@default"
       timezone: ""                  # for example America/Chicago. Empty = this computer's time zone
       gate_sheet_writes: true       # true (also when missing) = sheets_append waits for your approval
       drive_folder_id: ""           # the ONE Drive folder Nymrax may read and write (see below)
       upload_dir: ""                 # where drive_upload may read from; empty = <data folder>/drive_outbox
       # scopes: [...]               # optional, see below
   ```

   There are no `.env` lines. The client JSON is a file, and the sign-in token is created for you.
8. **Sign in once:** `nymrax connect google`. A browser opens. Pick your account, click Continue past the "Google hasn't verified this app" notice (it is your own app), and allow the access. The token is saved to `google_token.json` in your Nymrax data folder and refreshes itself.

## The Nymrax Drive folder

Make a folder in Drive (for example "Nymrax"), open it, and copy the long id from the end of its address into `drive_folder_id`. Nymrax then reads, writes, renames and trashes files **only** inside that folder (sub-folders count). Before every one of those actions it walks the file's parents up to your folder; if it cannot prove the file is inside, it refuses. It also refuses the folder itself, names that match two files (it asks for the id instead), and name clashes (nothing is overwritten). With no `drive_folder_id` set, every folder tool refuses.

This is a software boundary, not a Google one: the `drive` scope that lets Nymrax write also lets the token see the rest of your Drive. Keep the token private.

`drive_upload` only reads local files from the upload folder (`upload_dir`, default `drive_outbox` in your Nymrax data folder), so a model cannot push arbitrary files from your disk to Drive. Copy a file there first.

Reading is limited to files under `max_read_bytes` (25 MB). docx and xlsx are read with no extra install; PDFs need `pip install pypdf` (without it, reading a PDF is refused with that hint).

## Dates and times in plain words

`tasks_add` and `calendar_create_nl` understand: today, tomorrow, day after tomorrow, a weekday (the coming one), in N days or weeks, next week, Dec 18, 18th of December, 12/18 (month first), and 2026-12-18. Times: 3pm, 3:30 pm, 15:00, noon, midnight, and a length like "for 30 minutes" or "for an hour". A bare "at 7" or "7:30" is not guessed (it asks): say 7pm, 19:00 or 07:30. A date with no time becomes an all-day event. If the plain parser gives up, your configured model is asked once to read the sentence.

## Scopes

Default scopes, kept as narrow as the tools allow:

- `gmail.readonly`: read and search mail
- `gmail.compose`: create drafts and send
- `calendar`: read and create events
- `drive.readonly`: search Drive (cannot change files). When you set `drive_folder_id`, Nymrax swaps this for the full `drive` scope so it can write into your folder (run `nymrax connect google` again). To keep Google's narrower `drive.file` scope instead, list it in `scopes` yourself; then Nymrax only sees files it created.
- `spreadsheets`: read and append to sheets
- `tasks`: read and add tasks

If you do not want a feature, remove its scope from `scopes` in `config.yaml` and run `nymrax connect google` again. That tool will then fail with a clear permission error.

## Test it

- `nymrax health` (or ask Nymrax) checks that the token is present and valid.
- Say "check my email" or "what's on my calendar today".
- Demo mode (`NYMRAX_DEMO=1`) returns sample data without touching Google.

## Common problems

- **"Access blocked: app has not completed verification" or error 403 access_denied.** Your address is not in the Test users list (step 4). Add it and try again.
- **"Google client file not found".** The JSON is not where Nymrax looks. Check the file name and the `client_secret_file` setting.
- **"API has not been used in project ... or it is disabled".** Enable that API in step 3 and wait a minute.
- **Sign-in stops working after about a week.** Apps in Testing mode have refresh tokens that expire after 7 days. Run `nymrax connect google` again. You can avoid this by moving the consent screen to "In production" for personal use, which still shows the unverified-app notice but keeps the token.
- **"insufficient authentication scopes".** You changed `scopes` after signing in. Delete `google_token.json` and run `nymrax connect google` again.
- **Events show at the wrong time.** Set `timezone` to your IANA zone name, or include the offset in the time you give (`2026-12-18T15:00-06:00`).
- **Nothing found in Drive.** Drive search is plain words and only matches what Google has indexed.
- **"no Drive folder is set".** The folder tools refuse until `drive_folder_id` is set (below).
- **`{"_unavailable": true, "_reason": "..."}` in a result.** Google is not connected: no token, the libraries are missing, or the sign-in was revoked. The `_reason` says which. Fix it and run `nymrax connect google`.

## Safety notes

Sending email, inviting guests and every delete go through the approval queue, so Nymrax only does them after you approve. `drive_delete` moves to the Drive trash; it never erases. Keep `google_client_secret.json` and `google_token.json` private and out of git. Anyone holding the token can read your mail.
