# hopper-filebot

A hopper module: [FileBot](https://www.filebot.net) names movies and TV
episodes it can match, in FileBot's own container. What it can't match is
left as it arrived, so it goes to the hopper's unprocessed folder.

One module serves every FileBot hopper: movies and TV differ only in the
database and the naming format, which are the entry's two arguments.
Any other FileBot options go after those two.

When FileBot can't choose between two shows (or movies) for a file, you
choose once, in a small file, and from then on the module does it for you:
see [When FileBot can't choose](#when-filebot-cant-choose).

```
process.sh          the entry hopper runs: process.sh INPUT OUTPUT DATABASE FORMAT [FILEBOT ARGS...]
lookup.sh           by hand: the IDs of shows or movies by name (lookup.sh TheTVDB "DAN DA DAN")
test.sh             stand-ins for hopper's variables, for running by hand
_filebot.sh         FileBot's container: the license, running it, what its exit codes mean
_ids.py             your choices for ambiguous files: reading FileBot's output and ids.txt
_lookup.groovy      the lookup of the candidates' IDs, run by FileBot itself
_hopper.sh          the adapter (from hopper's template/; never edit it)
```

## Using it

```yaml
movies:
  image: hopper:latest
  restart: unless-stopped
  init: true
  stop_grace_period: 30s
  container_name: hopper-movies
  environment:
    PUID: ${PUID}
    PGID: ${PGID}
    HOPPER_NAME: movies
    HOPPER_INPUT: /volume2/movies/_download
    HOPPER_OUTPUT: sorted
    HOPPER_PROCESS: '. TheMovieDB "{ny} {vf}"'      # . is this module, then its arguments
    HOPPER_POSTPROCESS: cleanup; notify
    FILEBOT_LICENSE: ${FILEBOT_LICENSE}
  volumes:
    - /var/run/docker.sock:/var/run/docker.sock
    - /volume2/movies:/volume2/movies
    - /volume1/docker/hopper/modules/hopper-filebot:/process:ro
    - /volume1/docker/hopper/media/movies/data:/data
```

For TV, the same with `HOPPER_PROCESS: '. TheTVDB "{ny}/{n} - {s00e00} - {t}"'`.

## Testing by hand

Run it yourself on a few samples before it goes into a hopper. Put
two folders side by side, copy samples into the first, and run it,
once over the whole folder, as hopper does:

```bash
mkdir -p /volume1/tmp/t/input /volume1/tmp/t/output
cp ~/samples/* /volume1/tmp/t/input/
sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm \
    ./process.sh /volume1/tmp/t/input /volume1/tmp/t/output TheMovieDB "{ny} {vf}"
```

`output/` then holds what hopper would place; what's still in `input/` is
what hopper would set aside (with any reasons it gave in
`/volume1/tmp/t/.reasons`).
Copy the samples in again for each try: the module moves them.

Outside hopper, `_hopper.sh` reads `test.sh` (beside it),
which stands in for hopper's variables. Give real values, like a license,
on the command line after `sudo` rather than in `test.sh`: it's committed.
By hand the workspace is `/tmp/hopper-test-workspace`, so `ids.txt` is read
from `/tmp/hopper-test-workspace/filebot/ids.txt`; to use a hopper's, give
its workspace too: `HOPPER_WORKSPACE=/volume2/tv/.hopper/tv`.

## Arguments

| | |
|---|---|
| `DATABASE` | FileBot's `--db`: `TheMovieDB`, `TheTVDB`, `AniDB` ... |
| `FORMAT` | FileBot's `--format`, relative to the output folder: `{ny} {vf}`, `{ny}/{n} - {s00e00} - {t}` |

Both are required. FileBot evaluates the format as code, so it comes from
your compose file and never from anything that arrives.

Anything after `FORMAT` goes to FileBot unchanged, after the module's
own arguments, so you can use any FileBot option without changing the module:

```yaml
HOPPER_PROCESS: >-
  . TheTVDB "{ny}/{n} - {s00e00} - {t}"
  --order Airdate --lang en -non-strict
```

| You might add | Does |
|---|---|
| `--lang de` | names in another language |
| `--order Airdate`, `DVD`, `Absolute` | episode order (TV) |
| `-non-strict` | accepts less confident matches (more renamed, more mistakes) |
| `--filter EXPR` | only matches the expression accepts |
| `--mapper EXPR` | maps episodes, e.g. to another database's numbering |
| `--def KEY=VALUE` | sets a value for the format to use |
| `--log fine` | more detail (replaces the module's `--log info`) |
| `-exec CMD ...` | runs a command per file; everything after it belongs to the command, so put it last |

The module sets some arguments itself and stops the job if you give them:
`-rename`, `-r`, `--action`, `--output`, `--conflict`, `--db`, `--format`,
and FileBot's other commands (`-check`, `-script`, ...). hopper tracks each
file by its inode from `input/` to `output/`, so FileBot has to move files
into the output folder, never copy, link or overwrite them, and work
only on the input. `--filter`, `--mapper` and `-exec` are code, like the
format: they come from compose.

## When FileBot can't choose

**The problem.** The module runs FileBot in strict mode, so FileBot never
guesses: a wrong guess would put an episode in the wrong show, and the
library is meant to stay right. When a file's name fits two shows equally
well (`[SubsPlease] Dandadan - 13 (1080p).mkv` could be *DAN DA DAN* or
*Dandan*), FileBot says so and leaves the file:

```
Multiple options for ambiguous file path: /scratch/job/input/DAN DA DAN (2024)/[SubsPlease] Dandadan - 13 (1080p).mkv: [DAN DA DAN, Dandan]
```

Running it again changes nothing: the same name gets the same question.
Only you know the answer, and you give it once.

**The quirk that makes it work.** FileBot reads a database ID written in a
folder's name, like `{tvdb-353712}` (it's how FileBot's own `{plex.id}`
names folders), and then looks the show up by that ID instead of by its
name, with nothing left to choose. The module uses that, without ever
renaming anything of yours:

1. FileBot runs over the job as usual. What it matches is placed.
2. For each file FileBot couldn't choose for, the module looks for the
   question (the candidates FileBot listed) in `ids.txt`.
3. **Answered:** inside the job folder only (your input folder, Syncthing's
   `_download`, is never touched), the module moves the file into a folder
   named like its release folder with the ID added,
   `DAN DA DAN (2024) {tvdb-353712}/`, and runs FileBot a second time over
   those files. FileBot reads the ID and names them.
4. **Not answered yet:** the module looks up each candidate's ID (FileBot
   does the searching, with `_lookup.groovy`) and leaves the file, which goes
   to the unprocessed folder with the lines you could add to `ids.txt`.

So the first time a question comes up, you answer it and retry the job.
Every time after that (next week's episode), it's answered already.

### What to do when it happens

You'll see the files in the web UI's Unprocessed tab (and in the job's
`why.txt`) with a reason like this:

```
FileBot couldn't choose: DAN DA DAN | Dandan. Add one line to
/volume2/tv/.hopper/tv/filebot/ids.txt and retry: "353712 | DAN DA DAN | Dandan"
(DAN DA DAN, 2024) or "300832 | DAN DA DAN | Dandan" (Dandan, 2008)
```

The job's log (`hopper tv log tv-0004`, or the job's page in the web UI)
has the same, once per question, with the network and a link to each
candidate's page so you can check which is which:

```
filebot: FileBot couldn't choose: DAN DA DAN | Dandan (12 files, e.g. DAN DA DAN (2024)/[SubsPlease] Dandadan - 13 (1080p).mkv).
filebot: To choose, add one of these lines to /volume2/tv/.hopper/tv/filebot/ids.txt, then retry the job (hopper tv retry tv-0004):
filebot:     353712 | DAN DA DAN | Dandan    # DAN DA DAN, 2024, MBS, https://thetvdb.com/dereferrer/series/353712
filebot:     300832 | DAN DA DAN | Dandan    # Dandan, 2008, NHK, https://thetvdb.com/dereferrer/series/300832
```

(DAN DA DAN's ID in these examples is made up; Dandan's is real. The module
prints the real ones.)

1. **Pick the right one.** Open the links if the names don't tell you.
2. **Copy its line into `ids.txt`.** It's in FileBot's folder of the
   hopper's workspace: `<the share>/.hopper/<the hopper's name>/filebot/ids.txt`,
   so `/volume2/tv/.hopper/tv/filebot/ids.txt` for the `tv` hopper. Create
   it if it isn't there. (`.hopper` is hidden: over SMB, show hidden files,
   or use the NAS's shell.) Copying the whole line, comment included, is fine.
3. **Retry the job:** `hopper tv retry tv-0004` on the NAS, or **Retry** on
   the job's page in the web UI. Its leftovers go through again, and this
   time the second run names them.

That's all. The next file with the same question is placed without you.

### ids.txt

One line per question: the ID you chose, then the candidates FileBot
listed, separated by `|`.

```
# tv: my answers to FileBot's questions
353712 | DAN DA DAN | Dandan                                # DAN DA DAN, 2024
NNNNNN | My Dress-Up Darling | My Dress-Up Darling (2024)
NNNNNN | Oshi no Ko | OSHI NO KO (2024)
```

- **The candidates are the question.** A line answers a file only when
  FileBot offers exactly those candidates, in any order. If a new show
  joins the list one day, that's a new question, and you're asked again
  rather than an old answer being reused.
- **The ID is yours to choose,** usually one of the candidates'. If neither
  is right, put the right show's ID: FileBot looks that one up instead.
- **Only you write it.** The module reads it at the start of every job and
  never changes it. Edit it whenever you like: the next job (or retry) uses it.
- `#` followed by a space starts a comment (a name can hold a `#`, like
  *Show #1*). Blank lines are fine.
- A line that can't be used (an ID that isn't a number, a single candidate,
  two different answers to one question) is named in the job's log and
  skipped. Two answers to one question: neither is used until one goes.
- Each hopper has its own `ids.txt`, in its own workspace, and its IDs are
  its database's: TheTVDB's for `tv`, TheMovieDB's for `movies`.

| Database (`DATABASE`) | Written in the folder's name as | The ID is the number on |
|---|---|---|
| `TheTVDB` | `{tvdb-353712}` | the show's page on thetvdb.com ("TheTVDB.com Series ID") |
| `TheMovieDB` | `{tmdb-1091}` | the movie's page on themoviedb.org: the number in its address |
| `TheMovieDB::TV` | `{tmdb-240411}` | the show's page on themoviedb.org: the number in its address |
| `AniDB` | `{anidb-12345}` | the anime's page on anidb.net: the number in its address |

With another database, FileBot's questions still leave the file with its
reason, but `ids.txt` can't answer them.

### If it doesn't work

Two parts depend on FileBot itself, and can't be tested without it. Check
both the first time, on a copy:

- **Does your FileBot read the ID from the folder's name?** Copy an
  ambiguous release into the share's `_test` folder with the ID added to
  its name, and dry-run the hopper over it. A dry run places nothing:

  ```bash
  cp -r --reflink=always "/volume2/tv/_unsorted/tv-0004/DAN DA DAN (2024)" \
     "/volume2/tv/_test/DAN DA DAN (2024) {tvdb-353712}"
  hopper tv dry-run --source /volume2/tv/_test --wait
  ```

  If the report says FileBot still couldn't choose, try FileBot's other
  spelling, `FILEBOT_ID_MARKER: "%dbid-%id"` in compose (`tvdbid-353712`).
  When a second run doesn't match, the file's reason says so ("FileBot
  didn't match it by ID either"), and it goes to unprocessed as it came.
- **Does the lookup work?** Run it by hand, the way the module does:

  ```bash
  sudo FILEBOT_LICENSE=/volume1/docker/hopper/filebot.psm ./lookup.sh TheTVDB "DAN DA DAN" Dandan
  ```

  It prints each match's ID, name, year, network and page. If it fails, or
  a job's log says "the lookup didn't work", the lines in the log say `ID`
  where the number goes: find the ID on the database's site (the table
  above) and put it there. Everything else works without the lookup.

A few things to know:

- A candidate whose name holds `, ` (*Love, Chunibyo*) is read as two, since
  FileBot's list is separated by `, ` too. The line the module suggests is
  split the same way, so it still matches; only the lookup can miss it.
- hopper keeps 300 characters of a reason. A question with long names or
  three candidates won't fit, so `why.txt` points to the job's log instead.
- Dry runs read `ids.txt` too, so they show what a retry would do.

## Environment

| Variable | Default | |
|---|---|---|
| `FILEBOT_LICENSE` | **required** | Your license: the `.psm` file's contents as one line of base64 (`base64 -w0 FileBot_License_P1234567.psm`), or the file's NAS path. Put it in `.env`, never in a repo or an argument. |
| `FILEBOT_IMAGE` | `rednoah/filebot:latest` | Pin a version you've tested: a FileBot that changes changes your library. |
| `FILEBOT_CPUS` | no limit | `docker run --cpus` for FileBot. |
| `FILEBOT_ID_MARKER` | `{%db-%id}` | How an ID is written in a folder's name for FileBot to read: `%db` is `tvdb`, `tmdb` or `anidb`, `%id` the ID. `%dbid-%id` is FileBot's other spelling. |

FileBot keeps its state (cache, logs, the license) in `filebot/` in the
hopper's workspace (`.hopper/movies/filebot`), so it lasts between jobs and
each hopper has its own. `ids.txt` is there too.

## Exit codes

FileBot exits 0 when it renamed something, and 100 when it had nothing to
do. When it renamed nothing because it matched nothing, it exits 3 (older
versions 1) and says so ("Failed to identify or process any files"). All
of these are a finished job: whatever wasn't matched goes to unprocessed.
2 (license), and 1 or 3 without that line, are failures, as is anything
else: the job fails and everything goes back raw.

The second run, by ID, doesn't fail the job (unless the license does):
what it doesn't match goes to unprocessed with the reason, and what the
first run placed stays.

## Installing

Clone it on the NAS, check out the version you've tried, and mount the
clone at `/process` (see above):

```bash
cd /volume1/docker/hopper/modules
git clone <this repository's URL> hopper-filebot
git -C hopper-filebot checkout <tag or commit>
```

To upgrade, check out a newer version: the next job uses it, and a job
already running keeps the copy it started with. Needs hopper 0.2 or later.

This repository is made from hopper's `examples/modules/hopper-filebot` by hopper's
`tools/module-repo`, and tested there, against a stand-in for the tool.
