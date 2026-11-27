# The web UI

One page per group (media, documents ...) that shows every pipeline in the
group side by side, what each hopper is doing, what each job did with each
file, and what's waiting for you. It can also start jobs, pause, stop, run
dry runs, retry leftovers and **revert** a job. It's the CLI's twin: the
same reading (`hopper.view`) and the same requests (`hopper.inbox`), so
anything one can do, the other can.

It's an image of its own, `hopper-web`, built from the same commit as the
hoppers' `hopper` image, and it needs no Docker socket and no shares. It
reads the hoppers' databases read-only and writes nothing but request files.

## Running it

In the group's compose file (it's in `compose.yaml` already):

```yaml
  ui:
    image: ${REGISTRY:-}hopper-web:${IMAGE_TAG:-latest}   # the hoppers' tag
    pull_policy: ${PULL_POLICY:-never}
    container_name: hopper-media-ui
    restart: unless-stopped                      # no init: it handles docker stop itself
    environment:
      PUID: ${PUID}                              # requests are written as the hoppers' user
      PGID: ${PGID}
      TZ: ${TZ:-America/New_York}
    ports: ["8380:8380"]
    volumes:
      - ${HOPPERS}/media:/hoppers                # finds /hoppers/<name>/data/hopper.db
    read_only: true                              # it writes nothing in its own container
    tmpfs: [/tmp]
    cap_drop: [ALL]
    cap_add: [SETUID, SETGID]                    # to become PUID:PGID, then never again
    security_opt: ["no-new-privileges:true"]
```

`docker compose --profile build build` builds it with the hoppers' image;
`docker compose up -d ui` starts or updates it alone, and no hopper
restarts. Then `http://<nas>:8380`, or a proxy host in Nginx Proxy Manager
(`hopper.home.lan` to port 8380). There's no login: put an access list on
the proxy host if anyone else is on your network, or start it with
`--read-only` to look without being able to change anything.

The container starts as root only to become `PUID:PGID`, the user the
hoppers run as, so the requests it leaves in their data folders are theirs.
Without `PUID` it refuses to start ("won't serve as root"). The image has
its own healthcheck (`hopper-web --health`, which asks `/api/health` and
reads no database), and a `docker stop` stops it at once.

The command is `hopper-web`, and these are its options (as `command:`):

| Option | Default | |
|---|---|---|
| `--root DIR` | `/hoppers` | the group's folder: each hopper's data folder is `DIR/<name>/data` (or `DIR/<name>`) |
| `--port N` | `8380` | inside the container: to reach it on another port, publish it there (`"9000:8380"`), because the healthcheck asks 8380 |
| `--bind ADDR` | `0.0.0.0` | |
| `--read-only` | off | no buttons, and every request refused |
| `--health` | | don't serve: exit 0 if the UI on `--port` answers (the healthcheck) |
| `--version` | | |

A hopper added to the group shows up on the next refresh; nothing needs
restarting.

## When the UI and a hopper run different versions

Built from one commit with one tag, they don't. When they do (you updated
one and not the other), each side says so instead of guessing:

| | |
|---|---|
| a hopper's database is **older** than the UI's (it hasn't restarted since an upgrade) | shown, with a note at the top of the board; its jobs can't be reverted or followed until it restarts |
| a hopper's database is **newer** than the UI's | drawn in its lane from its settings, and nothing else of it is read: its node says "newer than this web UI", its page and its requests answer 409 with the reason. Update the UI's image |
| a request in a **newer format** than the hopper's (requests carry `v`) | the hopper refuses it and says to update the hopper |

## One UI per group, every pipeline in it side by side

**Why per group.** A group is already the unit you run: one compose stack,
one folder of data folders, hoppers that share shares. A UI per group needs
nothing set up (it finds its hoppers by that folder), keeps two groups'
job names apart (`movies-0017` only has to be unique in its group), and
keeps unrelated work (media, documents) on separate pages, maybe for
separate people. Two groups side by side are two browser tabs.

**Why not one per pipeline.** Pipelines aren't separate enough. They share
folders: an encode chain and FileBot both file into `movies/sorted`, and a
splitter feeds two pipelines from one folder. A UI per pipeline would need
to be told which hoppers belong to which, and the shared folders would be
in two UIs at once. So within a group, the UI shows every pipeline, each as
a **lane**, side by side.

**How it finds the pipelines.** It doesn't need telling. Every hopper's
config snapshot (in its database) names its input, output and unprocessed
folders, and a hopper whose input is another's output folder (or a folder
inside it, after a splitter) is the next stage:

```
 movies/_download ─▶ [filter] ─▶ .hopper/filtered ─▶ [movies] ─▶ movies/sorted
 movies/_camera   ─▶ [encode] ───────────────────────────────────▶ (the same folder)

 tv/_download     ─▶ [tv]     ─▶ tv/sorted

 music/_download  ─▶ [music]  ─▶ music/sorted
```

That's three lanes. A lane is the hoppers joined by folders: a series,
streams that merge into one output folder, a splitter and what follows it.
Each is named after where it ends up (`movies/sorted`). Folders are drawn
by what they're for: where files arrive (dashed), a hand-off between
hoppers, and an output nothing in the group reads (the library). A
hopper is drawn as a funnel. Its exits are the output wire and the count of
files left in the unprocessed folder. Wires into and out of a running
hopper move.

**Problems it points out**, at the top of the board:

- two hoppers with one name (the second is left out until it's renamed: job
  names would collide);
- hoppers in a circle (A's output is B's input and B's output is A's): with
  `delete` on both, a file would go round for ever;
- a hopper that hasn't been restarted with this version yet (its database is
  older): it's shown, but its jobs can't be reverted or followed.

## Following a file through a pipeline

Each job's page links every file one step up and down its pipeline ("from
filter-0003", "taken by movies-0017"), and **follow** shows its whole way
through the group, from where it first arrived to where it is now.

It works by inode, across the hoppers' databases. When a hopper places a
file, the placed file keeps the inode of the job's copy (hopper records it:
`staged_inode` for an input, `inode` for a file the module made). The next
hopper takes that same file, and records the inode it found there. So:

- the job that **took** a file from upstream is the downstream hopper's job
  with that path (relative to its input folder) and that inode;
- the job that **placed** it is the upstream hopper's job with that
  `final_path` and that inode.

Nothing is added to a file and nothing is guessed from names: two hoppers
that never knew about each other line up afterwards.

## The pages

| Page | Shows | Can |
|---|---|---|
| **Board** `#/` | each lane: folders, hoppers (status, the running job and its progress, the last job, leftovers), problems; the latest events | open a hopper |
| **A hopper** `#/h/movies` | what it's doing, files waiting, what's left for you in its unprocessed folder and why, its settings, its jobs and dry runs, what feeds it and what it feeds | **Start now**, pause or resume, stop the running job, start a dry run (another process, folder or limit), reset |
| **A job** `#/h/movies/j/movies-0017` | what happened to every file (one bar of outcomes; filter by outcome), where each is now and why, each file's trail, its postprocess steps, its log (live while it runs), its history; a dry run's report | **revert** the job or the files you pick, retry its leftovers, run its postprocess again, stop it, follow a file |
| **Activity** `#/activity` | every hopper's history, merged, newest first | filter by hopper |

**Start now** starts the next job with what's waiting, without waiting for
the folder to be quiet (and even when the hopper is paused, which it stays).

**Revert** asks the hopper first what it would do (`check`), and shows that:
which files leave the output folder and where they'll wait, which can't be
reverted and why (moved since, replaced, taken by the next hopper). Nothing
changes until you confirm. See [design](design.md#revert) for what revert
does and doesn't do.

The page refreshes itself every few seconds (less often in a background
tab) and only redraws what changed, so a selection or a scrolled log
survives.

## How it's made

- `hopper/web/cli.py`: the `hopper-web` command: becomes `PUID:PGID`, then
  serves until `SIGTERM`.
- `hopper/web/server.py`: the standard library's threading HTTP server; a
  JSON API (`/api/health`, `/api/board`, `/api/hoppers/NAME`,
  `/api/hoppers/NAME/jobs/JOB`, `.../log`, `.../follow`, `/api/activity`;
  `POST /api/hoppers/NAME/requests`) and the page. Every request opens what
  it reads afresh: nothing is shared between threads, and nothing is cached
  that could go stale. The board reads each hopper's database once per
  refresh, and a log is read from its end, so polling a big encode's log
  stays cheap.
- `hopper/group.py`: the group read together: lanes, trails, problems,
  merged history. Built only on `hopper.view` (a test checks the web UI and
  the group import nothing else of hopper's but `inbox`, and that the
  command uses only `hopper.user`'s `wanted` and `become`).
- `hopper/web/static/`: one HTML file, one stylesheet, one script, no build
  step, no framework. Barlow (SIL Open Font License, `fonts/OFL.txt`) is
  bundled so the page looks the same offline.

A request is a POST with the header `X-Hopper: web`: a browser won't send
that header to another site without asking first, so another page can't
make your browser revert a job. Nor can another page show this one in a
frame and trick a click on it (`X-Frame-Options: DENY`, `frame-ancestors
'none'`), and the page runs only its own script (`Content-Security-Policy:
script-src 'self'`), so a downloaded file's name can never become a script,
whatever it holds. The server waits a few seconds for the hopper's answer;
a hopper that's down gets the request when it starts, and the page says so.

## Not yet

- **Hints**: "sort this leftover as *Title (Year)*" needs a way to hand a
  module a hint per file (see [design](design.md#open-questions)).
- **Reverting along a pipeline.** Revert works on one hopper's job, and
  takes back only what's still where that job put it. A file the next hopper
  has taken (and, with `delete`, removed from the hand-off folder) is that
  hopper's to revert: revert its job, and the file waits in its unprocessed
  folder as it arrived there, that is, as the earlier hopper made it. The
  earlier job then says "taken by a later hopper", and follow shows which.
- **Notifications in the page.** Gotify has those.
