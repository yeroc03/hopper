# Edge cases

Found while designing and building hopper. The first list needs your
decision; the second is how hopper handles the rest today, each a choice
that can be revisited.

## For you to decide

1. **The Docker socket's group on DSM.** hopper joins whatever group owns
   `/var/run/docker.sock`. On DSM that's usually root's group (0), so the
   hopper's user is in the root group inside its container. It only
   matters for files whose group is root with group permissions, but it's
   broader than needed. Options: (a) accept it; (b) a DSM boot task that
   makes a `docker` group and `chgrp`s the socket. *Suggested: (b) if you
   want it tight; (a) is what swatch does today.* A hopper whose module
   runs no tool containers gets no socket at all.

2. **The docker CLI version against DSM's Docker.** The image carries the
   docker CLI 27.5.1, which negotiates the API down to the NAS's Docker.
   Confirm with `hopper check` ("Docker N reachable") on the NAS. If DSM
   ever moves to a Docker that refuses old clients, raise
   `DOCKER_VERSION` in the Dockerfile.

3. **Files changed in place after they were handled.** A file is new when
   its path or inode is new. Syncthing always writes a temporary file and
   renames it, so a re-download is new; but a tool that rewrites a file in
   place (same inode) after hopper handled it isn't processed again.
   Options: (a) as now; (b) a handled file whose size or modification time
   changes counts as new. *Suggested: (a); (b) would re-process files
   touched by indexers and taggers.*

4. **Names that differ only in Unicode form.** macOS clients write
   decomposed names (`é` as `e` + accent); others write composed ones. Two
   such names look identical but aren't the same name, and hopper only
   treats case differences as a clash. Options: (a) as now; (b) also treat a
   difference in Unicode form as a clash. *Suggested: (b) if Macs write to
   these shares.*

5. **Hoppers in a circle.** A's output is B's input and B's output is A's
   input: with `delete` on both, a file goes round for ever (each pass of a
   `rename` hopper makes a new name). One hopper can't see this: it knows
   only its own folders. Options: (a) as now, take care; (b) the group's
   web UI, which reads every hopper's settings, refuses or warns.
   *Suggested: (b).*

6. **Hidden files inside a release.** Anything starting with a dot is
   ignored in the input folder (Syncthing's `.stfolder`, temp files,
   macOS's `._` files). A real file with a dot name in a release isn't
   processed and isn't put in unprocessed: it just stays where it is (and
   `delete` leaves it, since no job took it). *Suggested: keep.*

7. **Growth.** `history`, rows for gone files, job logs and CHANGES files
   are kept forever. Small (a few MB a year), but a `hopper prune --older
   1y` may be wanted eventually.

## Handled, as decided while building

**Staging and identity**

- *Inode numbers get reused.* ext4 gives a deleted file's inode number to
  the next new one at once, so an encode replacing its source looked like
  the source, renamed. hopper checks the inode's generation number too
  (btrfs, ext4 and xfs keep one). Found by the tests.
- *No reflinks.* On a filesystem without them, `reflink-or-copy` (the
  default) makes real copies and alerts once; `reflink` refuses.
- *A file changes or leaves between a scan and its job starting.* It's
  taken out of the job and left for the next scan.
- *Symlinks* in the input folder are skipped. Symlinks and empty folders a
  module makes in `output/` aren't placed.

**Running**

- *The module is edited, or its repo pulled, mid-job.* The job runs from a
  copy taken when it started (`.control/module` in the job folder), and
  reruns from it after a restart, whatever the module has become since.
  Its helpers are found beside `process.sh` (`HOPPER_SCRIPT_DIR`).
- *A module with two `process` files* (`process.sh` and `process.py`) is an
  error (`hopper check`, and the hopper waits with "no script"): which one
  runs is never a guess. So is a module still laid out as 0.2's drafts had
  it (`dir/`, `file/`): the error says to put one `process.sh` at the top.
- *`HOPPER_PROCESS` names a library script while a module is mounted*:
  the library script runs, and `hopper check` warns that the module isn't
  used (write `.` to use it).
- *One bad file in a module that works a file at a time* (`each_file`)
  goes to unprocessed with its reason; the rest of the job carries on.
- *Two inputs, one output name* (FileBot's `--conflict skip`, `move {name}`,
  two files of an `each_file` job made into one name): the second stays in input
  and goes to unprocessed.
- *A tool container started with `-d` and not waited for* is removed when
  the module ends: the label finds it.
- *A tool container writing as root* can leave files hopper can't move; the
  job then fails to publish and retries. Always `--user "$HOPPER_USER"`.
- *A module copying instead of moving*, or mounting input and output
  separately: hopper sees new files. Documented in the module guide.
- *A module exits non-zero after doing good work.* All of it is discarded
  and the inputs go back raw: the exit code is the module's verdict.

**Placing**

- *A name differing only in case* from one in the output folder is a clash.
- *A file standing where a folder is needed* (or the reverse) is a clash.
- *A clashing extra* (a file the module made) goes to `_extras/` in the
  job's unprocessed folder, never dropped.
- *Identical bytes already in the output folder*: a duplicate, nothing
  placed. Comparing reads both files when their sizes match, which takes a
  while for two 50 GB files, so it's done for the whole job before
  anything is placed. A taken file that changes between the comparison and
  the placing is compared again.
- *An input called `why.txt`*: the note is written as `why.hopper.txt`.
- *Names with tabs or newlines* are escaped in CHANGES and `.reasons`
  (`\t`, `\n`, `\\`).
- *Empty fields in CHANGES* are `-`, because bash's `read` merges empty
  tab-separated fields.
- *Step arguments in settings* are written as in a shell, so `gotify
  jellyfin` is one step with an argument, not two steps (that's `gotify;
  jellyfin`). Easy to get wrong (the tests did at once), so `hopper check`
  warns when an argument is itself a step's name.

**Deleting**

- *`delete` in a Syncthing folder*: no special case. It's opt-in, and a
  deleted download can be fetched again. (Send & Receive passes the
  deletion on to the other devices; Receive Only keeps it as a local
  change.)
- *A re-download under the same name* while its job ran: `delete` checks
  inode, size and time, and keeps the new file.
- *`delete` and `cleanup` together*: the one combination that removes files
  for good. Their order doesn't matter (neither reads what the other did);
  `hopper check` says what they do together.
- *Retrying after `delete`*: the originals have gone, so `retry` puts the
  raw leftovers back where they arrived (moved, or copied when the input
  folder is another mount), never over a file that has since taken the
  name.
- *A release folder emptied by `delete`* is removed with its last file.
- *A script named `delete` or `cleanup`* in `/postprocess`: an error; the
  names are the built-ins'.

**Restarts and requests**

- *A clean `docker stop` mid-job* doesn't count as an attempt; a crash
  does. After `HOPPER_MAX_ATTEMPTS` the job fails and its files go to
  unprocessed.
- *The original leaves the input folder while its job was interrupted*: the
  job's own copy is kept and used, never lost. If only a changed copy is
  left, that's used and noted.
- *A stop request during postprocess* skips the remaining steps.
- *Retry* removes the leftover copies it re-queues from their originals,
  and moves back the ones whose originals have gone. It records each
  before moving it, so an interruption never leaves a file claimed twice.
- *A database reset leaves old job folders*: new ones get a suffix
  (`movies-0001-2`), in the workspace and in the unprocessed folder.
- *A request the manager can't read or carry out* gets an answer saying
  why, and changes nothing.
- *`docker exec` runs as root*: hopper becomes `PUID:PGID` before doing
  anything, so nothing in the data folder ends up root's.

**Names**

- *Hoppers sharing an unprocessed folder*: job names carry the hopper's
  name (`movies-0017`, `dated-0003`), so their folders don't collide.
- *A hopper called `job` or `dry`, or ending in `-dry`*: refused, because
  `hopper job dry-3` and `movies-dry-0003` would read two ways.
- *0.1's jobs* keep their names (`job-0017`) after the upgrade, matching
  the folders they left.
- *Two hoppers with one name* on one share would share a workspace: the
  second finds the lock held and says "locked".

**Layout**

- *A share isn't mounted*: hopper never creates the share's folders, so the
  hopper shows "unavailable" instead of filling the container's disk.
- *A share mounted in pieces* (`_download` and `sorted` as two mounts):
  both are on one disk, but renames between mounts fail, so the hopper
  shows "unavailable" with the reason. hopper reads the mount table to
  tell, since the disk alone looks the same.
- *Something mounted at `/input` (or the other link names)*: left alone,
  and said at start; hopper uses the real paths anyway.
- *Hoppers sharing an output folder*: allowed, and the way two streams
  reach one library; each places without overwriting.
- *An output folder inside its own input folder*: `hopper check` refuses it.
- *Shares not mounted at their NAS paths*: `hopper check` compares the
  container's mounts (from `docker inspect`) with their sources.
- *Partial SMB copies*: SMB writes straight to the final name, so the file
  grows in place and the folder isn't quiet until it stops. A copy that
  pauses longer than the quiet time could be taken half-done: keep
  `HOPPER_QUIET_SECONDS` at 120 or more for folders people copy into by
  hand. A hopper fed by another can use less.
- *`HOPPER_MAX_FILES` and big releases*: a release is never split, so a
  single release bigger than the limit goes as one job of its own. A dry
  run's `--limit` works the same way.
