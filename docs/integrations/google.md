# Google Workspace (Gmail, Calendar, Drive, Sheets, Tasks)

## What it does

| Tool | What it does | Needs your approval? |
|---|---|---|
| `gmail_search` | Search or list mail ("check my email", "unread emails") | No |
| `gmail_read` | Read one message | No |
| `gmail_draft` | Save a draft in Gmail (nothing is sent) | No |
| `gmail_send` | Send an email | Yes (`send_message`) |
| `calendar_list` | Show upcoming events ("what's on my calendar", "my schedule today") | No |
| `calendar_create` | Add an event | Yes only when you add guests (Google emails them). An event with no guests only changes your own calendar, so it runs straight away. |
| `drive_search` | Search Drive by name or text (read only) | No |
| `sheets_read` | Read cells from a sheet | No |
| `sheets_append` | Add rows to the end of a sheet (never overwrites) | No by default. Set `gate_sheet_writes: true` to require approval. |
| `tasks_list`, `tasks_add` | Your Google Tasks ("my tasks") | No |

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
       gate_sheet_writes: false      # true = sheets_append waits for your approval
       # scopes: [...]               # optional, see below
   ```

   There are no `.env` lines. The client JSON is a file, and the sign-in token is created for you.
8. **Sign in once:** `nymrax connect google`. A browser opens. Pick your account, click Continue past the "Google hasn't verified this app" notice (it is your own app), and allow the access. The token is saved to `google_token.json` in your Nymrax data folder and refreshes itself.

## Scopes

Default scopes, kept as narrow as the tools allow:

- `gmail.readonly`: read and search mail
- `gmail.compose`: create drafts and send
- `calendar`: read and create events
- `drive.readonly`: search Drive (cannot change files)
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
- **Nothing found in Drive.** Drive search is plain words. Folder permissions never change: this integration cannot edit or delete files.

## Safety notes

Sending email and inviting guests go through the approval queue, so Nymrax only sends after you approve. Keep `google_client_secret.json` and `google_token.json` private and out of git. Anyone holding the token can read your mail.
