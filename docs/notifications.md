# Notifications

Everything a hopper has to tell you goes to one place: the services named
in `APPRISE_URLS`. That's its own alerts, the `notify` step's message after
each job, and anything a module wants to say. [Apprise](https://appriseit.com/)
does the sending, so any service Apprise reaches (Gotify, ntfy, Discord,
Telegram, Pushover, email, Slack and many more) takes one line to set
up, written exactly as Apprise's documentation gives it.

```
hopper's alerts ───────┐
the notify step ───────┤
a module's notify ─────┼──► hopper notify ──► apprise ──► the places in APPRISE_URLS
you, or a script ──────┘
```

(The alerts call the same code from inside hopper; everything else runs the
`hopper notify` command.)

## Setting it up

**1. Find your service's URL.** Apprise documents each service on a page of
its own: [appriseit.com/services](https://appriseit.com/services/). Gotify's,
for example, is `gotify://HOST/TOKEN` (`gotifys://` over https).

**2. Put it in `APPRISE_URLS`**, in every hopper's environment, with the
secret taken from `.env`. In the group's `compose.yaml` that's one line in
the `x-env` block the hoppers share:

```yaml
x-env: &env
  PUID: ${PUID:?set PUID}
  PGID: ${PGID:?set PGID}
  APPRISE_URLS: gotify://gotify.home.lan/${GOTIFY_TOKEN:?set GOTIFY_TOKEN}
```

and in `.env`, beside it (never committed):

```
GOTIFY_TOKEN=AbCdEf0123456789
```

(For Gotify: Apps > Create application, then the token it shows.) Compose
fills in `${GOTIFY_TOKEN}` when it starts the container, so `compose.yaml`
holds no secret and can be committed.

**3. Add `notify` to the steps** of every hopper you want to hear from
after each job:

```yaml
      HOPPER_POSTPROCESS: cleanup; notify; jellyfin
```

hopper's own alerts need nothing more: with `APPRISE_URLS` set, they're
sent.

**4. Start it and try it.** An environment is read when a container is
created, so `docker compose up -d` (it recreates the hoppers whose settings
changed; a hopper recreated mid-job runs that job again, so do it between
jobs). Then, from the NAS:

```
$ hopper movies notify "a test" "hello from hopper"
notify: sent to gotify
$ hopper movies check | grep notify
ok    notify       messages go to 1 place: gotify
```

(`hopper movies ...` is `tools/hopper.bash`; without it, `sudo docker exec
hopper-movies hopper notify "a test" "hello from hopper"`.) The message
arrives titled **hopper movies: a test**.

## One line per service

Some of the URLs Apprise takes, with their secrets in `.env` (names of your
choosing). Each service's page at [appriseit.com/services](https://appriseit.com/services/)
has the details and the options (`?priority=`, `?format=` ...).

| Service | `APPRISE_URLS` |
|---|---|
| Gotify | `gotify://gotify.home.lan/${GOTIFY_TOKEN}` |
| Gotify over https, another port | `gotifys://gotify.example.com:8443/${GOTIFY_TOKEN}` |
| ntfy, your own | `ntfy://ntfy.home.lan/hopper` (the topic is `hopper`) |
| ntfy.sh | `ntfys://ntfy.sh/${NTFY_TOPIC}` |
| Discord | `discord://${DISCORD_WEBHOOK_ID}/${DISCORD_WEBHOOK_TOKEN}` (a webhook's URL ends `/webhooks/ID/TOKEN`) |
| Telegram | `tgram://${TELEGRAM_BOT_TOKEN}/${TELEGRAM_CHAT_ID}` |
| Pushover | `pover://${PUSHOVER_USER_KEY}@${PUSHOVER_APP_TOKEN}` |
| Email | `mailtos://${MAIL_USER}:${MAIL_PASSWORD}@smtp.example.com?to=you@example.com` |

Two things to watch in a URL:

- A secret with `:`, `/`, `@`, `?`, `#` or `%` in it must be URL-encoded
  (`@` is `%40`), or Apprise reads it as part of the URL.
- In `.env`, put a value holding a `$` in single quotes
  (`MAIL_PASSWORD='pa$$word'`), or compose reads the `$` as a variable.

### Several places at once

Every message goes to every URL. Separate them with spaces, commas or, in a
YAML block, new lines:

```yaml
  APPRISE_URLS: >-
    gotify://gotify.home.lan/${GOTIFY_TOKEN}
    discord://${DISCORD_WEBHOOK_ID}/${DISCORD_WEBHOOK_TOKEN}
```

### One hopper somewhere else

`APPRISE_URLS` is each container's own. In `x-env` it's the whole group's;
set in one service's `environment:` as well, it wins there (the service's
own keys win over the ones it merges in), so that hopper's messages go
elsewhere:

```yaml
  personal:
    <<: *hopper
    environment:
      <<: *env
      APPRISE_URLS: discord://${DISCORD_WEBHOOK_ID}/${DISCORD_WEBHOOK_TOKEN}
      HOPPER_NAME: personal
      ...
```

A hopper without `APPRISE_URLS` sends nothing, and says so where it would
have.

## What sends a message

| Who | When | Title | Type |
|---|---|---|---|
| hopper itself: an **alert** | something's wrong with the hopper, not a job: no process script, the input folder unreadable or a folder unavailable, another hopper holding the lock, a postprocess step missing, a module from git it can't fetch, an error in its loop; or it's running dev code | `hopper movies: no process script` | warning; an error is a failure, dev code is info |
| the **notify step** | after each job it's in the steps of, failed ones too | `hopper movies: movies-0017` | success, warning (files left over) or failure |
| a **module** | whenever it has something to say (`notify` in `_hopper.sh`) | `hopper movies: what it says` | what it says |
| **you**, or a script of yours | `hopper notify` | `hopper movies: TITLE` | what you say |

Each alert is sent once while its condition lasts, and again if it ends and
comes back. Every alert also goes to the container's log and the hopper's
history first, so you can always find it, sent or not.

The type is Apprise's: services that show one (Discord's colors, an icon)
do; others ignore it. Gotify's priority is part of its URL instead
(`?priority=high`: `low`, `moderate`, `normal`, `high` or `emergency`), so
it's the same for every message that URL takes.

## The notify step

```
notify [problems]
```

After a job, a message saying what happened: counts by outcome, and the
first ten names that reached the library.

```
hopper movies: movies-0017
2 processed, 1 trashed, 1 unprocessed
+ Heat (1995)/Heat (1995).mkv
+ Heat (1995)/Heat (1995).en.srt
leftovers: /volume2/movies/_unsorted/movies-0017
```

| The job | Type | Also |
|---|---|---|
| placed everything | success | |
| left files unprocessed (or lost any) | warning | where they wait (`leftovers: ...`) |
| failed | failure | the reason first, and `failed` in the title |

`problems`: only jobs that failed or left files unprocessed send one
(`notify problems`, for a hopper whose good news another step already
gives).

Without `APPRISE_URLS` the step says so in the job's log and succeeds. A
message that couldn't be sent fails the step: `hopper movies job 17` shows
its exit code and why, and the next step runs anyway.

## hopper notify

```
hopper notify [--type info|success|warning|failure] TITLE [BODY]
```

The command everything else uses, for you and your scripts:

- The title gets `hopper NAME: ` in front (`HOPPER_NAME`, which every
  hopper and every script it runs has). With one argument, that's the
  message, under the title `hopper NAME`.
- `BODY` `-` reads the message from standard input:
  `ls -l | hopper notify "the library" -`.
- `--type`: `info` by default.
- It prints one line: `notify: sent to gotify, discord`, or why not.
- Exit status: 0 when it was sent, or when `APPRISE_URLS` isn't set (it
  says so); 1 when it wasn't sent to every place; 2 for wrong arguments.

In a postprocess script of yours (in `/postprocess`), or a module's own
postprocess step (they only ever run under hopper, so they call it
directly):

```bash
hopper notify --type warning "$HOPPER_JOB" "calibre didn't take 2 books"
```

## From a module

Every module's `_hopper.sh` (from hopper's `template/`) has a `notify` that
takes the same arguments:

```bash
notify --type warning "$release" "two TVDB matches: put the right one in choices and retry"
```

- **Under hopper** it's `hopper notify`: the message goes where the
  hopper's go.
- **By hand** it's printed instead (`notify (warning): ...`), so a module
  still runs on two folders side by side.
- A message that can't be sent never stops the script: it says so in the
  job's log and carries on.

A module in a repository of its own (`hopper-filebot`, say) gets `notify`
when its `_hopper.sh` is refreshed: `tools/module-repo` does that, or copy
`template/_hopper.sh` over it. An older copy still works; it just has no
`notify`.

## Secrets

Apprise URLs hold tokens and passwords, so:

- **They live in `.env`**, which is never committed; compose puts them into
  `APPRISE_URLS` when it creates the container.
- **Never in a `HOPPER_` setting or in `HOPPER_POSTPROCESS`.** A hopper
  keeps its settings in its database, and the web UI shows them on a page
  with no login. `APPRISE_URLS` isn't a hopper setting: it's neither kept
  nor shown.
- **hopper shows only the schemes**: `sent to gotify, discord` in a job's
  log, `messages go to 2 places: gotify, discord` in `hopper check`. When
  Apprise explains a failure, hopper masks every URL and every part of one
  but its host name before repeating it.
- **Apprise gets them in its environment**, never on its command line.
- Like anything in a container's environment, they're visible to whoever
  can run `docker inspect` on the NAS.

## When nothing arrives

1. **`hopper movies check`**, its `notify` line:

   | It says | So |
   |---|---|
   | `APPRISE_URLS isn't set: ... only logged` | set it, then `docker compose up -d` |
   | `messages go to 1 place: gotify` | the URL reads; go on to 2 |
   | `apprise understands 1 of the 2 URLs ...: Unparseable URL bogus://…` | a mistyped scheme, or a URL with an unencoded `@`, `/` or `?` in a secret |
   | `... the apprise command isn't installed in this container` | an image older than 0.6, or the web UI's image |
   | `GOTIFY_URL and GOTIFY_TOKEN are no longer read` | see [Upgrading](#upgrading-from-the-gotify-step) |

2. **`hopper movies notify test hello`**: it sends one and says what went
   wrong, as Apprise saw it:

   ```
   notify: not sent to every place (gotify): A Connection error occurred sending Gotify notification to gotify.home.lan.
   ```

   A connection error is the network: the host name, the port, `gotify://`
   where it should be `gotifys://`, or a container that can't reach that
   host. A refusal from the service (an HTTP 401 or 403) is usually a wrong
   token.

3. **A job's message**: `hopper movies log 17` has the step's `notify: ...`
   line; `hopper movies job 17` its exit code.

4. **An alert**: `hopper movies history` has every alert, and the container's
   log (`sudo docker logs hopper-movies`) says `couldn't send the alert: ...`
   when one didn't get through.

**Apprise's cache.** Apprise can keep a little state between messages, which
a few services use to stay logged in. hopper runs it without (it keeps
nothing on disk) unless `APPRISE_STORAGE_PATH` is set: `APPRISE_STORAGE_PATH:
/data/apprise` keeps it in the hopper's data folder.

## Upgrading from the gotify step

0.6 replaced the `gotify` step and its settings:

| Up to 0.5 | From 0.6 |
|---|---|
| `GOTIFY_URL: http://gotify.home.lan` and `GOTIFY_TOKEN` | `APPRISE_URLS: gotify://gotify.home.lan/${GOTIFY_TOKEN}`; `https://` becomes `gotifys://`, a port or a path stays (`gotify://host:8080/path/TOKEN`) |
| `HOPPER_POSTPROCESS: ...; gotify` | `...; notify` |
| `gotify problems` | `notify problems` |
| `GOTIFY_PRIORITY: 5` | `?priority=normal` at the end of the URL |
| a failed job sent 3 priorities higher | the same priority as every other message; its type is failure and its title says failed |
| alerts titled `hopper movies: movies: no process script` | `hopper movies: no process script` |

A hopper still naming `gotify` says what to write instead: `hopper check`
fails with it, and the step, when a job reaches it, is recorded as missing
with the same hint (and alerted, once).

## How it's made

- `hopper/notify.py`: `send`, the one function every message goes through:
  reads `APPRISE_URLS`, runs `apprise` with the URLs in its environment,
  returns what happened in a line that shows only schemes (`schemes`,
  `mask`).
- `hopper notify` (`cli.py`): `send` as a command, for scripts. It reads no
  hopper settings, because a script's environment has none (only
  `HOPPER_NAME` and the job's variables).
- `alerts.py`: hopper's alerts, through `send`.
- `scripts/postprocess/notify.sh`: the step, which ends in `hopper notify`.
- `template/_hopper.sh`: `notify` for modules.
- `Dockerfile`: Apprise in its own venv at `/opt/apprise`, `apprise` on the
  path, the version pinned by `APPRISE_VERSION`. Only in the `hopper`
  image: the web UI sends nothing, and its image has no Apprise.
- `hopper check` (`checks.py`): asks Apprise (`apprise --dry-run`) how many of
  the URLs it understands.
- Tests: `tests/test_notify.py`, against a stand-in `apprise` in `tests/bin`
  and, when Apprise is installed where the tests run, the real one and a
  listener (`pip install apprise` to run those); `tests/container/run.sh`
  sends one through the real image.
