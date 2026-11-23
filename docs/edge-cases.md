# Edge cases

Found while designing and building hopper. The first list needs your
decision; the second is how hopper handles the rest today, each a choice
that can be revisited.

## For you to decide

1. **Retrying a leftover whose original has left the watch folder.**
   `hopper retry job-0017` re-queues leftovers from their originals in the
   watch folder. If Syncthing has since deleted an original, the copy in
   `_unprocessed/job-0017` is the only one, and retry leaves it there and
   says so. Options: (a) as now, you move it by hand; (b) retry stages from
   the leftover itself; (c) a later `hopper reprocess FOLDER` that runs a
   pipeline over any folder and publishes, like a dry run that counts.
   *Suggested: (c), with the web UI.*

2. **The Docker socket's group on DSM.** DSM's `/var/run/docker.sock` is
   usually `root:root`, so `DOCKER_GID=0` puts the hopper user in the root
   group inside the container. It only matters for files whose group is
   root with group permissions, but it's broader than needed. Options:
   (a) accept it; (b) a DSM boot task that makes a `docker` group and
   `chgrp`s the socket, then use that group's id. *Suggested: (b) if you
   want it tight; (a) is what swatch does today.*

3. **The docker CLI version against DSM's Docker.** The image carries the
   docker CLI 27.5.1, which negotiates the API down to the NAS's Docker.
   Confirm with `hopper check` ("Docker N reachable") on the NAS. If DSM
   ever moves to a Docker that refuses old clients, raise
   `DOCKER_VERSION` in the Dockerfile.

4. **Files changed in place after they were handled.** A file is new when
   its path or inode is new. Syncthing always writes a temporary file and
   renames it, so a re-download is new; but a tool that rewrites a file in
   place (same inode) after hopper handled it isn't processed again.
   Options: (a) as now; (b) a handled file whose size or modification time
   changes counts as new. *Suggested: (a); (b) would re-process files
   touched by indexers and taggers.*

5. **Names that differ only in Unicode form.** macOS clients write
   decomposed names (`é` as `e` + accent); others write composed ones. Two
   such names look identical but aren't the same name, and hopper only
   treats case differences as a clash. Options: (a) as now; (b) also treat a
   difference in Unicode form as a clash. *Suggested: (b) if Macs write to
   these shares.*

6. **A pipeline taken out of the config while it has an unfinished job.**
   The job is never finished: nothing runs pipelines that aren't
   configured. `hopper status` shows the pipeline as "no longer in the
   config". Options: (a) as now; (b) refuse to start until it's put back or
   the job is stopped; (c) finish (or fail) such jobs at start. *Suggested:
   (c), failing them so the files land in unprocessed.*

7. **Hidden files inside a release.** Anything starting with a dot is
   ignored in the watch folder (Syncthing's `.stfolder`, temp files,
   macOS's `._` files). A real file with a dot name in a release isn't
   processed and isn't put in unprocessed: it just stays in `_download`.
   *Suggested: keep.*

8. **Growth.** `history`, rows for gone files, job logs and CHANGES files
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
- *Symlinks* in the watch folder are skipped. Symlinks and empty folders a
  script makes in `output/` aren't placed.

**Running**

- *The script is edited mid-job.* The job runs from a copy taken when it
  started. Its helpers are found through `HOPPER_SCRIPT_DIR`.
- *Two inputs, one output name* (FileBot's `--conflict skip`, `flatten`):
  the second stays in input and goes to unprocessed.
- *A tool container started with `-d` and not waited for* is removed when
  the script ends: the label finds it.
- *A tool container writing as root* can leave files hopper can't move; the
  job then fails to publish and retries. Always `--user "$HOPPER_USER"`.
- *A script copying instead of moving*, or mounting input and output
  separately: hopper sees new files. Documented in the script guide.
- *A script exits non-zero after doing good work.* All of it is discarded
  and the inputs go back raw: the exit code is the script's verdict.

**Placing**

- *A name differing only in case* from one in the library is a clash.
- *A file standing where a folder is needed* (or the reverse) is a clash.
- *A clashing extra* (a file the script made) goes to `_extras/` in the
  job's unprocessed folder, never dropped.
- *Identical bytes already in the library*: a duplicate, nothing placed.
  Comparing reads both files when their sizes match, which takes a while
  for two 50 GB files.
- *An input called `why.txt`*: the note is written as `why.hopper.txt`.
- *Names with tabs or newlines* are escaped in CHANGES (`\t`, `\n`, `\\`).
- *Empty fields in CHANGES* are `-`, because bash's `read` merges empty
  tab-separated fields.
- *Script arguments in settings* are written as in a shell, so `cleanup
  gotify` is one script with an argument, not two scripts (that's `cleanup;
  gotify`). Easy to get wrong (the tests did at once), so `hopper check`
  warns when an argument is itself a script's name.

**Restarts and requests**

- *A clean `docker stop` mid-job* doesn't count as an attempt; a crash
  does. After `max_attempts` the job fails and its files go to unprocessed.
- *The original leaves the watch folder while its job was interrupted*: the
  job's own copy is kept and used, never lost. If only a changed copy is
  left, that's used and noted.
- *A stop request during postprocess* skips the remaining scripts.
- *Retry* removes the leftover copies it re-queues (the originals are still
  in the watch folder).
- *A database reset leaves old job folders*: new ones get a suffix
  (`job-0001-2`), in `.hopper` and in `_unprocessed`.
- *A request the manager can't read or carry out* gets an answer saying
  why, and changes nothing.

**Layout**

- *A share isn't mounted*: hopper never creates the share's folders, so the
  pipeline shows "unavailable" instead of filling the container's disk.
- *A share mounted in pieces* (`_download` and `sorted` as two mounts):
  both are on one disk, but renames between mounts fail, so the pipeline
  shows "unavailable" with the reason. hopper reads the mount table to tell,
  since the disk alone looks the same.
- *Two hoppers on the same folders*: the second finds the lock held and
  says "locked".
- *Two pipelines in one container sharing a processed folder*: allowed,
  `hopper check` mentions it.
- *A processed folder inside its own watch folder, or pipelines feeding
  each other in a circle*: `hopper check` refuses both.
- *Shares not mounted at their NAS paths*: `hopper check` compares the
  container's mounts (from `docker inspect`) with their sources.
- *Partial SMB copies*: SMB writes straight to the final name, so the file
  grows in place and the folder isn't quiet until it stops. A copy that
  pauses longer than `quiet_seconds` could be taken half-done: keep
  `quiet_seconds` at 120 or more for shares people copy into by hand.
- *`max_files` and big releases*: a release is never split, so a single
  release bigger than `max_files` goes as one job of its own. A dry run's
  `--limit` works the same way.
