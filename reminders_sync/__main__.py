"""reminders-sync: keep one list in step across Apple Reminders, TickTick, Alexa, Google Tasks and Google Keep.

Commands:
  run             sync forever (the container's default)
  once            one pass, then exit
  status          item count, token lifetime, last pass
  ticktick-login  print TickTick's approval link, then read the redirect URL
                  (or just its code) from stdin and save the token
  tasks-login     sign in to Google Tasks: reads the OAuth client and then the
                  approval's redirect URL from stdin; prints the .env lines
  keep-login      read the Google account and its oauth_token cookie from
                  stdin; print KEEP_EMAIL and KEEP_MASTER_TOKEN lines for .env
"""

from __future__ import annotations

import json
import math
import logging
import os
import secrets
import sys
import time
import urllib.parse

from .alerts import Alerts
from .config import Config
from .providers.icloud import NeedsLogin, Reminders
from .providers.amazon import Amazon, AmazonAuthError
from .providers.gtasks import GoogleTasks, TasksAuthError, authorize_url as tasks_authorize_url
from .providers.gtasks import exchange_code as tasks_exchange_code, new_verifier
from .providers.keep import Audit, Keep, KeepAuthError, exchange, guard
from .providers.ticktick import TickTick, TickTickAuthError, authorize_url, exchange_code
from .store import Store
from .order import sync_order
from .sync import reconcile

log = logging.getLogger("reminders-sync")
WARN_DAYS = 14
RETRY_SECONDS = 600
KEEP_RETRY_SECONDS = 3600  # Google is quick to disable accounts that look automated


def _parts(cfg: Config):
    """The providers, in rename-priority order, and the store."""
    rem = Reminders(cfg.apple_id, cfg.apple_password, cfg.state_dir, cfg.reminders_list,
                    shared_session_dir=cfg.shared_session_dir,
                    shared_trust_token_file=cfg.shared_trust_token_file)
    tt = TickTick(cfg.ticktick_token, cfg.ticktick_project, cfg.ticktick_token_expires)
    others = [Amazon(cfg.amazon_cookies, cfg.amazon_list_id)] if cfg.amazon_cookies and cfg.amazon_list_id else []
    if cfg.tasks_client_id and cfg.tasks_refresh_token:
        others.append(GoogleTasks(cfg.tasks_client_id, cfg.tasks_client_secret, cfg.tasks_refresh_token,
                                  cfg.tasks_list))
    if cfg.keep_email and cfg.keep_master_token:
        guard(Audit(os.path.join(cfg.state_dir, "keep-audit.json")))
        others.append(Keep(cfg.keep_email, cfg.keep_master_token, cfg.keep_list, poll_seconds=cfg.keep_poll_seconds))
    return rem, tt, others, Store(os.path.join(cfg.state_dir, "sync.db"))


def _beat(cfg: Config) -> None:
    with open(os.path.join(cfg.state_dir, "heartbeat"), "w", encoding="utf-8") as f:
        f.write(str(int(time.time())))


FAILS_BEFORE_ALERT = 3  # a blip isn't worth a text: alert after this many failures in a row


def _why(name: str, e: Exception) -> tuple[float, str, bool]:
    """How long an optional provider sits out after failing, what to tell you, and whether to tell you now."""
    if isinstance(e, KeepAuthError):
        return math.inf, "Google refused the Keep sign-in. Run `make keep-login` on the NUC.", True
    if isinstance(e, AmazonAuthError):
        return RETRY_SECONDS, "amazon.com signed the session out. Update AMAZON_COOKIES_B64.", True
    if isinstance(e, TasksAuthError):
        return KEEP_RETRY_SECONDS, f"{e}. Run `make tasks-login` on the NUC.", True
    wait = KEEP_RETRY_SECONDS if name == "keep" else RETRY_SECONDS
    return wait, f"{type(e).__name__}: {e}"[:200], False


def run(cfg: Config, forever: bool = True) -> int:
    rem, tt, others, store = _parts(cfg)
    alerts = Alerts(cfg.notice_url, cfg.notice_token, store)
    log.info("syncing %s", ", ".join(p.name for p in [rem, tt, *others]))
    warned = 0.0
    away_until: dict[str, float] = {}  # optional providers sitting out after a failure
    fails: dict[str, int] = {}  # failures in a row, per provider ("pass" = the whole pass)

    def failed(name: str, e: Exception) -> None:
        wait, why, now = _why(name, e)
        away_until[name] = time.time() + wait
        fails[name] = fails.get(name, 0) + 1
        log.warning("%s sits out %s: %s", name, "until restarted" if wait == math.inf else f"{wait:.0f}s",
                    rem.redact(why))
        if now or fails[name] >= FAILS_BEFORE_ALERT:
            alerts.down(name, rem.redact(why))

    while True:
        wait = cfg.poll_seconds
        try:
            if rem.api is None:
                rem.connect()
            here = [p for p in others if away_until.get(p.name, 0) <= time.time()]
            res = reconcile([rem, tt, *here], store, optional=frozenset(p.name for p in others))
            for name, e in res.failed.items():
                failed(name, e)
            if sync_order([rem, tt, *(p for p in here if p.name not in res.failed)], store):
                log.info("synced the order")
            for name in ["pass", rem.name, tt.name, *(p.name for p in here if p.name not in res.failed)]:
                fails.pop(name, None)
                alerts.up(name)
            store.put("last_pass", str(int(time.time())))
            if res.changed():
                log.info("synced: %s", res.counts())
            days = tt.days_left()
            if days is not None and days < WARN_DAYS and time.time() - warned > 86400:
                log.warning("TickTick token expires in %.0f days: run `ticktick-login`", days)
                alerts.send(f"the TickTick token expires in {days:.0f} days. Run `ticktick-login`.")
                warned = time.time()
            _beat(cfg)
        except NeedsLogin as e:
            log.error("%s; retrying in %ds", e, RETRY_SECONDS)
            alerts.down(rem.name, f"{e}. Sign in again through the uploader's session.")
            rem.api = None
            wait = RETRY_SECONDS
        except TickTickAuthError as e:
            log.error("%s: run `ticktick-login`; retrying in %ds", e, RETRY_SECONDS)
            alerts.down(tt.name, f"{e}. Run `ticktick-login`.")
            wait = RETRY_SECONDS
        except (AmazonAuthError, KeepAuthError, TasksAuthError) as e:  # a change sent mid-pass was refused
            failed({KeepAuthError: "keep", TasksAuthError: "tasks"}.get(type(e), "alexa"), e)
        except Exception as e:  # noqa: BLE001 - keep the loop alive, sign in again next pass
            why = rem.redact(f"{type(e).__name__}: {e}")[:300]
            log.warning("pass failed: %s", why)
            fails["pass"] = fails.get("pass", 0) + 1
            if fails["pass"] >= FAILS_BEFORE_ALERT:
                alerts.down("pass", why[:200])
            if any(s in str(e) for s in ("401", "421", "Authentication", "session")):
                rem.api = None
        if not forever:
            return 0
        time.sleep(wait)


def status(cfg: Config) -> int:
    store = Store(os.path.join(cfg.state_dir, "sync.db"))
    last = store.get("last_pass")
    days = TickTick(cfg.ticktick_token, cfg.ticktick_project, cfg.ticktick_token_expires).days_left()
    print(json.dumps({
        "items": len(store.items()),
        "last_pass_seconds_ago": int(time.time()) - int(last) if last else None,
        "ticktick_token_days_left": round(days) if days is not None else None,
        "alexa": bool(cfg.amazon_cookies and cfg.amazon_list_id),
        "keep": bool(cfg.keep_email and cfg.keep_master_token),
        "tasks": bool(cfg.tasks_client_id and cfg.tasks_refresh_token),
        "keep_google_requests": Audit(os.path.join(cfg.state_dir, "keep-audit.json")).data,
    }))
    return 0


def ticktick_login(cfg: Config) -> int:
    state = secrets.token_hex(8)
    print("Open this, approve, then paste the address the browser lands on (it won't load; that's fine):")
    print(authorize_url(cfg.ticktick_client_id, state))
    line = sys.stdin.readline().strip()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(line).query) if "://" in line else {"code": [line], "state": [state]}
    if q.get("state", [""])[0] != state or not q.get("code"):
        print("That isn't the approval for this request.", file=sys.stderr)
        return 1
    token = exchange_code(cfg.ticktick_client_id, cfg.ticktick_client_secret, q["code"][0])
    print("Put these in .env, then recreate the container:")
    print(f"TICKTICK_TOKEN={token['access_token']}")
    print(f"TICKTICK_TOKEN_EXPIRES={int(time.time()) + int(token.get('expires_in', 0))}")
    return 0


def tasks_login(cfg: Config) -> int:
    """Prompts go to stderr and the .env lines to stdout, so `> file` keeps only the lines."""
    def ask(prompt: str) -> str:
        print(prompt, file=sys.stderr)
        return sys.stdin.readline().strip()
    client_id = cfg.tasks_client_id or ask("OAuth client ID:")
    secret = cfg.tasks_client_secret or ask("OAuth client secret:")
    state, verifier = secrets.token_hex(8), new_verifier()
    print("Open this, sign in with the account Gemini uses and approve. The browser then fails to load a",
          "localhost page; that's fine: paste its full address here.", file=sys.stderr)
    print(tasks_authorize_url(client_id, state, verifier), file=sys.stderr)
    line = sys.stdin.readline().strip()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(line).query)
    if q.get("state", [""])[0] != state or not q.get("code"):
        print("That isn't the approval for this request.", file=sys.stderr)
        return 1
    try:
        refresh = tasks_exchange_code(client_id, secret, q["code"][0], verifier)
    except Exception as e:  # noqa: BLE001
        print(f"Google didn't accept the approval: {e}", file=sys.stderr)
        return 1
    print(f"GOOGLE_TASKS_CLIENT_ID={client_id}")
    print(f"GOOGLE_TASKS_CLIENT_SECRET={secret}")
    print(f"GOOGLE_TASKS_REFRESH_TOKEN={refresh}")
    print("Done: recreate the container to start syncing Google Tasks.", file=sys.stderr)
    return 0


def keep_login(cfg: Config) -> int:
    """Prompts go to stderr and the .env lines to stdout, so `>> .env` keeps only the lines."""
    print("Google account the Keep list is shared with:", file=sys.stderr)
    email = sys.stdin.readline().strip()
    print("oauth_token cookie from accounts.google.com/EmbeddedSetup:", file=sys.stderr)
    token = sys.stdin.readline().strip()
    if not email or not token.startswith("oauth2_4/"):
        print("That isn't an account and an oauth2_4/ token.", file=sys.stderr)
        return 1
    try:
        master = exchange(email, token)
    except KeepAuthError as e:
        print(f"{e}; the cookie lasts minutes, so get a fresh one and retry.", file=sys.stderr)
        return 1
    print(f"KEEP_EMAIL={email}")
    print(f"KEEP_MASTER_TOKEN={master}")
    print("Done: recreate the container to start syncing Keep.", file=sys.stderr)
    return 0


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pyicloud").setLevel(logging.WARNING)
    cmd = argv[1] if len(argv) > 1 else "run"
    cfg = Config.from_env()
    if cmd == "run":
        return run(cfg)
    if cmd == "once":
        return run(cfg, forever=False)
    if cmd == "status":
        return status(cfg)
    if cmd == "ticktick-login":
        return ticktick_login(cfg)
    if cmd == "tasks-login":
        return tasks_login(cfg)
    if cmd == "keep-login":
        return keep_login(cfg)
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
