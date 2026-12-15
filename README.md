# reminders-sync

Keeps one list in step across **Apple Reminders** (including a list shared
with other people), **TickTick**, **Alexa's shopping list**, **Google Tasks**
and a **Google Keep** checklist. Runs as a
small container that checks every list once a minute. Every credential comes
from the environment: no auth files.

- Add, check off, delete or rename an item anywhere: the others follow.
- Checked off anywhere means checked off everywhere. Deleted, or moved to
  another list, means deleted everywhere.
- Nested items: Reminders sub-items are TickTick checklist items of the parent
  task, subtasks in Google Tasks, indented items in Keep, and `[Parent] Item` on Alexa (which has no
  nesting).
- Two edits to the same item in one minute: the first service in the list
  (Reminders) wins.
- A list that joins later is matched by name, so nothing is duplicated.
- If Alexa, Google Tasks or Keep is down, the other lists keep syncing; whatever was
  checked off or deleted meanwhile is closed there once it's back.
- When a list stops syncing, and again when it's back, it posts one message to
  `NOTICE_URL` (with `NOTICE_TOKEN`). With [imessage-server]'s `/notice`, that
  arrives as a text from "Server notices".

## How it signs in

**Apple** has no public Reminders API; this uses [pyicloud]'s CloudKit client,
the same one icloud.com uses. It signs in with another pyicloud service's
saved session (`SHARED_SESSION_DIR`, e.g. [icloud-photos-bridge]'s uploader)
and copies it again whenever its own is refused, so one 2FA sign-in serves
both. With no shared session it can also start from a trust token
(`SHARED_TRUST_TOKEN_FILE`).

**TickTick** uses the [Open API](https://developer.ticktick.com):

1. Register an app at developer.ticktick.com with the OAuth redirect URL
   `http://localhost:8765/callback`; set `TICKTICK_CLIENT_ID` and
   `TICKTICK_CLIENT_SECRET`.
2. `docker compose run --rm reminders-sync ticktick-login`, open the link it
   prints, approve, and paste back the address the browser lands on (the page
   itself won't load). Put the two lines it prints (`TICKTICK_TOKEN`,
   `TICKTICK_TOKEN_EXPIRES`) in `.env`.

TickTick's tokens last 180 days and can't be renewed: the log warns two
weeks before.

**Alexa** has no public list API since 2024; this uses the amazon.com list
page's own requests, signed in with a browser's cookies. In a signed-in
browser, open the list on amazon.com (Your Lists), copy any request's `Cookie`
header from the developer tools, and set `AMAZON_COOKIES_B64` to it,
base64-encoded (`base64 -w0`), and `AMAZON_LIST_ID` to the id in the list's
URL (`/hz/wishlist/ls/<id>`). Unofficial: expect to refresh the cookies now
and then (the log says so).

**Google Tasks** uses the official Tasks API, with access to tasks only. Gemini
on Android adds to the default task list and can't pick another, so rename the
default list to the grocery list's name (`TASKS_LIST`). Subtasks are sub-items.

1. In Google Cloud Console, in a project of your own: enable the Google Tasks
   API; set up the OAuth consent screen (External) and publish it, or the
   sign-in lapses after 7 days; create an OAuth client of type *Desktop app*.
2. `docker compose run --rm -T reminders-sync tasks-login > tasks.env`, then
   type the client ID, the secret, and, after approving in the browser, the
   address it fails to load (`http://localhost:8765/callback?...`). Move the
   three lines into `.env`.

**Google Keep** has no public API for personal accounts; this uses
[gkeepapi], which speaks Keep's Android sync protocol with a Google master
token. A master token opens the whole Google account, so give it to a Google
account made for this and share the Keep list with that account:

1. In a private window, sign in to that account at
   `https://accounts.google.com/EmbeddedSetup` and accept. Copy the
   `oauth_token` cookie (`oauth2_4/…`) from the developer tools.
2. Within a few minutes, run
   `docker compose run --rm -T reminders-sync keep-login >> .env` and type the
   account, then the cookie. It appends `KEEP_EMAIL` and `KEEP_MASTER_TOKEN`.

Keep is read once an hour (`KEEP_POLL_SECONDS`): Google disabled an account
that was polled every minute. Changes from the other lists still reach Keep
right away. A token Google refuses is never retried: run `keep-login` again.

With Keep on, the process refuses to send Google anything but Keep's sync and
the token request for Keep's scopes, and counts every Google request it sees
(`status` shows them under `keep_google_requests`). That guards this code,
not the token: keep `.env` readable only by you.

## Run

```yaml
reminders-sync:
  image: ghcr.io/azoff/reminders-sync:0.6.0
  restart: unless-stopped
  user: "1000:1000"
  environment:
    - APPLE_ID_USER=${APPLE_ID_USER:?}
    - APPLE_ID_PWD=${APPLE_ID_PWD:?}
    - SHARED_SESSION_DIR=/shared-session
    - REMINDERS_LIST=Grocery List   # matched ignoring case, spaces and emoji
    - TICKTICK_PROJECT=Grocery List
    - TICKTICK_CLIENT_ID=${TICKTICK_CLIENT_ID:?}
    - TICKTICK_CLIENT_SECRET=${TICKTICK_CLIENT_SECRET:?}
    - TICKTICK_TOKEN=${TICKTICK_TOKEN:?}
    - TICKTICK_TOKEN_EXPIRES=${TICKTICK_TOKEN_EXPIRES:-}
    - AMAZON_COOKIES_B64=${AMAZON_COOKIES_B64:-}   # unset: no Alexa
    - AMAZON_LIST_ID=${AMAZON_LIST_ID:-}
    - KEEP_EMAIL=${KEEP_EMAIL:-}   # unset: no Keep
    - KEEP_MASTER_TOKEN=${KEEP_MASTER_TOKEN:-}
    - KEEP_LIST=Grocery List
    - GOOGLE_TASKS_CLIENT_ID=${GOOGLE_TASKS_CLIENT_ID:-}   # unset: no Google Tasks
    - GOOGLE_TASKS_CLIENT_SECRET=${GOOGLE_TASKS_CLIENT_SECRET:-}
    - GOOGLE_TASKS_REFRESH_TOKEN=${GOOGLE_TASKS_REFRESH_TOKEN:-}
    - TASKS_LIST=Grocery List
    - NOTICE_URL=http://imessage-server:1235/notice   # optional
    - NOTICE_TOKEN=${NOTICE_TOKEN:-}
  volumes:
    - ./state/reminders-sync:/state
    - ./state/icloud-uploader/session:/shared-session:ro
```

| Variable | Default | |
| --- | --- | --- |
| `REMINDERS_LIST` | `Grocery List` | Reminders list name |
| `TICKTICK_PROJECT` | `Grocery List` | TickTick list name |
| `POLL_SECONDS` | `60` | time between passes |
| `SHARED_SESSION_DIR` | | another pyicloud service's session directory |
| `SHARED_TRUST_TOKEN_FILE` | | a pyicloud session file or icloud-photos-sync trust token |
| `APPLE_ID_USER`, `APPLE_ID_PWD` | | the Apple ID (or `*_FILE` variants) |
| `TICKTICK_CLIENT_ID`, `TICKTICK_CLIENT_SECRET`, `TICKTICK_TOKEN`, `TICKTICK_TOKEN_EXPIRES` | | TickTick app and token |
| `AMAZON_COOKIES_B64`, `AMAZON_LIST_ID` | | Alexa's list; unset = no Alexa |
| `GOOGLE_TASKS_CLIENT_ID`, `GOOGLE_TASKS_CLIENT_SECRET`, `GOOGLE_TASKS_REFRESH_TOKEN` | | Google Tasks sign-in; unset = no Tasks |
| `TASKS_LIST` | `Grocery List` | Google Tasks list title |
| `KEEP_EMAIL`, `KEEP_MASTER_TOKEN` | | the Keep account and its token; unset = no Keep |
| `KEEP_LIST` | `Grocery List` | Keep list title |
| `KEEP_POLL_SECONDS` | `3600` | time between Keep reads |
| `NOTICE_URL`, `NOTICE_TOKEN` | | where to post "stopped syncing" / "syncing again"; unset = log only |
| `STATE_DIR` | `/state` | sync database and the iCloud session |

`docker compose exec reminders-sync python -m reminders_sync status` shows the
item count, the last pass, the TickTick token's days left and Keep's Google
requests.

## Why polling

iCloud's web push service for CloudKit is gone (its host no longer resolves),
and neither TickTick's Open API, amazon.com nor Keep notifies anyone, so each pass
reads every list: one request per list.

[pyicloud]: https://github.com/timlaing/pyicloud
[gkeepapi]: https://github.com/kiwiz/gkeepapi
[imessage-server]: https://github.com/azoff/imessage-server
[icloud-photos-bridge]: https://github.com/azoff/icloud-photos-bridge
