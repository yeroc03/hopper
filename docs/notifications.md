# Notifications

Everything a hopper has to tell you goes to the services named in
`APPRISE_URLS`: its own alerts, the `notify` step's message after each job,
and anything a processor wants to say. Failures can go somewhere louder
(`APPRISE_URGENT_URLS`), and one sender can name a place of its own
(`--urls`). [Apprise](https://appriseit.com/)
does the sending, so any service Apprise reaches (Gotify, ntfy, Discord,
Telegram, Pushover, email, Slack and many more) takes one line to set
up, written exactly as Apprise's documentation gives it.

```
hopper's alerts ───────┐
the notify step ───────┤
a processor's notify ──┼──► hopper notify ──► apprise ──► the places in APPRISE_URLS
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
      HOPPER_POSTPROCESS: cleanup; notify; ${POSTPROCESSORS}/jellyfin.git@v2.0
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

### Failures somewhere louder

Gotify's priority is part of its URL, so one URL can't send good news
quietly and bad news loudly. `APPRISE_URGENT_URLS`, when it's set, takes
every **failure** (a failed job's message, an alert that's an error, a
script's `hopper notify --type failure`) instead of `APPRISE_URLS`; the rest
still go to `APPRISE_URLS`:

```
# .env
APPRISE_URLS=gotify://gotify.home.lan/AbCdEf0123456789
APPRISE_URGENT_URLS=gotify://gotify.home.lan/AbCdEf0123456789?priority=high mailto://you:APPPASSWORD@gmail.com
```

Unset, failures go to `APPRISE_URLS` like everything else. It's a list of
its own, not an addition: name a place in both to hear about failures there
too. Warnings (files left over, most alerts) aren't failures: they stay on
`APPRISE_URLS`.

### One sender somewhere else

A sender can name a variable of its own for its message: `hopper notify
--urls EMAIL_URLS`, and the `notify` step's `--urls`. Its message goes to the
URLs in that variable and nowhere else (`APPRISE_URGENT_URLS` doesn't come
into it), and the rest of the hopper's messages go where they always do.

```
# .env
EMAIL_URLS=mailto://you:APPPASSWORD@gmail.com
```

```yaml
      HOPPER_POSTPROCESS: cleanup; notify; notify problems --urls EMAIL_URLS
```

Every job's message to Gotify, and the ones that went wrong by email too.
`--urls` always takes a variable's **name**: URLs written there are refused
(see [Secrets](#secrets)), and so are names starting `HOPPER_`. A variable
that isn't set is like `APPRISE_URLS` not being set: the message is only
logged.

## What sends a message

| Who | When | Title | Type |
|---|---|---|---|
| hopper itself: an **alert** | something's wrong with the hopper, not a job: its code can't be put in place (a repository it can't clone, a folder that isn't there), the input folder unreadable or a folder unavailable, another hopper holding the lock, a step gone since, an error in its loop | `hopper movies: can't put the code in place` | warning; an error is a failure |
| the **notify step** | after each job it's in the steps of, failed ones too | `hopper movies: movies-0017` | success, warning (files left over) or failure |
| a **processor** | whenever it has something to say (`notify` in `_hopper.sh`) | `hopper movies: what it says` | what it says |
| **you**, or a script of yours | `hopper notify` | `hopper movies: TITLE` | what you say |

Each alert is sent once while its condition lasts, and again if it ends and
comes back. Every alert also goes to the container's log and the hopper's
history first, so you can always find it, sent or not.

The type is Apprise's: services that show one (Discord's colors, an icon)
do; others ignore it. Gotify's priority is part of its URL instead
(`?priority=high`: `low`, `moderate`, `normal`, `high` or `emergency`), so
it's the same for every message that URL takes: hence
[`APPRISE_URGENT_URLS`](#failures-somewhere-louder) for failures.

## The notify step

```
notify [problems] [success] [--urls NAME]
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

Which jobs send one:

| Arguments | Jobs |
|---|---|
| (none) | every job |
| `problems` | only those that failed or left files unprocessed |
| `success` | only those that placed everything |
| `problems success` | every job, the same as none |

`--urls NAME` sends the step's message to the URLs in the variable `NAME`
instead ([One sender somewhere else](#one-sender-somewhere-else)). Two
steps split them: `notify success; notify problems --urls EMAIL_URLS`.

Without the URLs (`APPRISE_URLS`, or the variable `--urls` names) the step
says so in the job's log and succeeds. A
message that couldn't be sent fails the step: `hopper movies job 17` shows
its exit code and why, and the next step runs anyway.

## hopper notify

```
hopper notify [--type info|success|warning|failure] [--urls NAME] TITLE [BODY]
```

The command everything else uses, for you and your scripts:

- The title gets `hopper NAME: ` in front (`HOPPER_NAME`, which every
  hopper and every script it runs has). With one argument, that's the
  message, under the title `hopper NAME`.
- `BODY` `-` reads the message from standard input:
  `ls -l | hopper notify "the library" -`.
- `--type`: `info` by default. A `failure` goes to `APPRISE_URGENT_URLS`
  when it's set.
- `--urls NAME`: to the URLs in the variable `NAME` instead, whatever the
  type. A name, never URLs.
- It prints one line: `notify: sent to gotify, discord`, or why not; with
  the variable when it isn't `APPRISE_URLS`: `sent to mailto (EMAIL_URLS)`.
- Exit status: 0 when it was sent, or when its variable isn't set (it says
  so); 1 when it wasn't sent to every place; 2 for wrong arguments (URLs
  given to `--urls` among them).

In a postprocessor (a step only ever runs under hopper, so it calls it
directly):

```bash
hopper notify --type warning "$HOPPER_JOB" "calibre didn't take 2 books"
```

## From a processor

Every processor's `_hopper.sh` (from hopper's `template/`) has a `notify`
that takes the same arguments:

```bash
notify --type warning "$release" "two TVDB matches: put the right one in choices and retry"
```

- **Under hopper** it's `hopper notify`: the message goes where the
  hopper's go.
- **By hand** it's printed instead (`notify (warning): ...`), so a
  processor still runs on two folders side by side.
- A message that can't be sent never stops the script: it says so in the
  job's log and carries on.

A processor gets `notify` when its `_hopper.sh` is refreshed:
`tools/adapter PROCESSOR...` copies hopper's into its clone. An older copy
still works; it just has no `notify`.

## Secrets

Apprise URLs hold tokens and passwords, so:

- **They live in `.env`**, which is never committed; compose puts them into
  `APPRISE_URLS` when it creates the container.
- **Never in a `HOPPER_` setting or in `HOPPER_POSTPROCESS`.** A hopper
  keeps its settings in its database, and the web UI shows them on a page
  with no login. `APPRISE_URLS`, `APPRISE_URGENT_URLS` and the variables
  `--urls` names aren't hopper settings: they're neither kept nor shown.
  That's why `--urls` takes a variable's name: URLs given to it are
  refused, by `hopper notify` and by `hopper check`.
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
   | `failures go to 2 places: gotify, mailto (APPRISE_URGENT_URLS)` | the same, for failures |
   | `the notify step sends to EMAIL_URLS, which isn't set ...` | a step's `--urls` names a variable the container doesn't have |
   | `apprise understands 1 of the 2 URLs ...: Unparseable URL bogus://…` | a mistyped scheme, or a URL with an unencoded `@`, `/` or `?` in a secret |
   | `... the apprise command isn't installed in this container` | the web UI's image, which sends nothing |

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

## How it's made

- `hopper/notify.py`: `send`, the one function every message goes through:
  picks the variable (`variable_for`: the sender's `--urls`, else
  `APPRISE_URGENT_URLS` for a failure when it's set, else `APPRISE_URLS`),
  runs `apprise` with its URLs in its environment as `APPRISE_URLS`,
  returns what happened in a line that shows only schemes (`schemes`,
  `mask`).
- `hopper notify` (`cli.py`): `send` as a command, for scripts. It reads no
  hopper settings, because a script's environment has none (only
  `HOPPER_NAME` and the job's variables).
- `alerts.py`: hopper's alerts, through `send`.
- `library/postprocessors/notify/postprocess`: the step, which ends in `hopper notify`.
- `template/_hopper.sh`: `notify` for processors.
- `Dockerfile`: Apprise in its own venv at `/opt/apprise`, `apprise` on the
  path, the version pinned by `APPRISE_VERSION`. Only in the `hopper`
  image: the web UI sends nothing, and its image has no Apprise.
- `hopper check` (`checks.py`): asks Apprise (`apprise --dry-run`) how many of
  the URLs it understands, in each variable: `APPRISE_URLS`,
  `APPRISE_URGENT_URLS`, and any a `notify` step names.
- Tests: `tests/test_notify.py`, against a stand-in `apprise` in `tests/bin`
  and, when Apprise is installed where the tests run, the real one and a
  listener (`pip install apprise` to run those); `tests/container/run.sh`
  sends one through the real image.
