# reminders-sync

Keeps one list in step across **Apple Reminders** (including a list shared
with other people) and **TickTick**, built so more services (Alexa next) can
join. Runs as a small container that checks every list once a minute.

- Add, check off, delete or rename an item anywhere: the others follow.
- Checked off anywhere means checked off everywhere. Deleted, or moved to
  another list, means deleted everywhere.
- Nested items: Reminders sub-items are TickTick checklist items of the parent
  task, and the other way round.
- Two edits to the same item in one minute: the first service in the list
  (Reminders) wins.
- A list that joins later is matched by name, so nothing is duplicated.

## How it signs in

**Apple** has no public Reminders API; this uses [pyicloud]'s CloudKit client,
the same one icloud.com uses. It signs in with another pyicloud service's
saved session (`SHARED_SESSION_DIR`, e.g. [icloud-photos-bridge]'s uploader)
and copies it again whenever its own is refused, so one 2FA sign-in serves
both. With no shared session it can also start from a trust token
(`SHARED_TRUST_TOKEN_FILE`).

**TickTick** uses the [Open API](https://developer.ticktick.com):

1. Register an app at developer.ticktick.com. Set the OAuth redirect URL to
   `http://localhost:8765/callback`.
2. Put its id and secret in `<state>/ticktick-client.json`:
   `{"client_id": "...", "client_secret": "..."}` (mode 600).
3. `docker compose run --rm reminders-sync ticktick-login`, open the link it
   prints, approve, and paste back the address the browser lands on (the page
   itself won't load).

TickTick's tokens last 180 days and can't be renewed: the log warns two
weeks before, and `ticktick-login` again fixes it.

## Run

```yaml
reminders-sync:
  image: ghcr.io/azoff/reminders-sync:0.1.0
  restart: unless-stopped
  user: "1000:1000"
  environment:
    - APPLE_ID_USER_FILE=/secrets/user
    - APPLE_ID_PWD_FILE=/secrets/password
    - SHARED_SESSION_DIR=/shared-session
    - REMINDERS_LIST=Grocery List   # matched ignoring case, spaces and emoji
    - TICKTICK_PROJECT=Grocery List
  volumes:
    - ./state/reminders-sync:/state
    - ./secrets/apple-id:/secrets:ro
    - ./state/icloud-uploader/session:/shared-session:ro
```

| Variable | Default | |
| --- | --- | --- |
| `REMINDERS_LIST` | `Grocery List` | Reminders list name |
| `TICKTICK_PROJECT` | `Grocery List` | TickTick list name |
| `POLL_SECONDS` | `60` | time between passes |
| `SHARED_SESSION_DIR` | | another pyicloud service's session directory |
| `SHARED_TRUST_TOKEN_FILE` | | a pyicloud session file or icloud-photos-sync trust token |
| `STATE_DIR` | `/state` | sync database, own session, TickTick token |

`docker compose exec reminders-sync python -m reminders_sync status` shows the
item count, the last pass and the TickTick token's days left.

## Why polling

iCloud's web push service for CloudKit is gone (its host no longer resolves),
and TickTick's Open API has no webhooks, so each pass reads both lists. A
pass is one query per list.

[pyicloud]: https://github.com/timlaing/pyicloud
[icloud-photos-bridge]: https://github.com/azoff/icloud-photos-bridge
