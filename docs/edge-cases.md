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
   want it tight; (a) works.* A hopper whose processor runs no tool containers
   gets no socket at all, nor does the web UI.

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

5. **Reverting a file another job has since matched as a duplicate.** Job 17
   places `Heat (1995).mkv`; job 18 finds the same bytes and records a
   duplicate, placing nothing. Reverting 17 takes the file out, and 18's
   record still says "already in the library". Options: (a) as now: revert
   does what it says for the job named, and 18's record stays as it was;
   (b) revert refuses while another job's duplicate points at the file.
   *Suggested: (a); a retry of 17 puts it back, and 18 is right again.*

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

- *A file edited in place after its job took it*: the job's record is of the file it took, so
  `delete` leaves the edited one alone, and it isn't new, so it isn't processed (3 above).
  `retry` sends it through as it is now, as another arrival.
- *A file replaced in the input folder while its job runs*: the job carries on with the one it
  took; the new one waits its turn.
- *A tag rewritten in place, with the size and the time as they were*: `delete` notices
  something has touched the file, and that its first and last MiB aren't the same: it stays.
- *A hash that no longer fits its file*: ignored, and the file is read. So is one that can't be
  read, on a filesystem without attributes, or on a file hopper may not write to.
- *Inode numbers get reused.* ext4 gives a deleted file's inode number to
  the next new one at once, so an encode replacing its source looked like
  the source, renamed. hopper checks the inode's generation number too
  (btrfs, ext4 and xfs keep one). Found by the tests.
- *No reflinks.* On a filesystem without them, `reflink-or-copy` (the
  default) makes real copies and alerts once; `reflink` refuses.
- *A file changes or leaves between a scan and its job starting.* It's
  taken out of the job and left for the next scan.
- *Symlinks* in the input folder are skipped. Symlinks and empty folders a
  processor makes in `output/` aren't placed.

**Running**

- *The processor is edited, or a new version checked out, mid-job.* The job
  runs from a copy taken when it started (`.control/processor` in the job
  folder), and reruns from it after a restart, whatever the processor has
  become since. Its helpers are found beside `process` (`HOPPER_SCRIPT_DIR`).
- *The code can't be put in place* (a repository that can't be cloned, a
  folder that isn't there, a step laid out as before 0.11): the hopper waits,
  "no script",
  with the reason and one alert, and setup is tried again every scan.
  Nothing it put in place before runs meanwhile.
- *A repository that can't be fetched, with a clone already there*: the
  commit checked out runs, and the history says so.
- *One bad file in a processor that works a file at a time* (`each_file`)
  goes to unprocessed with its reason; the rest of the job carries on.
- *Two inputs, one output name* (FileBot's `--conflict skip`, `move {name}`,
  two files of an `each_file` job made into one name): the second stays in input
  and goes to unprocessed.
- *A tool container started with `-d` and not waited for* is removed when
  the processor ends: the label finds it.
- *A tool container writing as root* can leave files hopper can't move; the
  job then fails to publish and retries. Always `--user "$HOPPER_USER"`.
- *A processor copying instead of moving*, or mounting input and output
  separately: hopper sees new files. Documented in scripts.md.
- *A processor exits non-zero after doing good work.* All of it is discarded
  and the inputs go back raw: the exit code is the processor's verdict.

**Placing**

- *A name differing only in case* from one in the output folder is a clash.
- *A file standing where a folder is needed* (or the reverse) is a clash.
- *A clash* leaves its finished file in `.clash/`, in the job's unprocessed
  folder, by the name it wanted, whatever the steps; a file the processor made
  too. `clash` places it, `cleanup` throws it away; otherwise it stays.
- *You take a clash's original out by hand, or the next hopper does*: its finished
  file stays in `.clash/`, in `why.txt` too, until `clash`, `cleanup` or you
  empty it. `ls -A` shows it.
- *A clash on a filesystem without hard links*: the finished file is a copy.
- *The `clash` step can't cure a folder in the way* (a file where a folder is
  needed, or a folder differing only in case): no number changes that, so the
  file stays set aside.
- *A power cut while `clash` places a file*: it's a second link first, then
  recorded, then let go of in the unprocessed folder. Placed and not recorded,
  it's found by its identity, and isn't placed twice.
- *A power cut while an original is copied back* for a file that clashed: the
  copy has its name only once it's whole.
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
- *Step arguments in settings* are written as in a shell, so `notify
  cleanup` is one step with an argument, not two steps (that's `notify;
  cleanup`). Easy to get wrong (the tests did at once), so `hopper check`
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
- *A step from a repository or a file named `delete` or `cleanup`* (or
  `notify` ...): an error; the names are hopper's own.
- *Sorting the unprocessed folder by hand*: moving a file out (into the
  library, say) or deleting it is how leftovers get sorted, so it's not an
  error. Every five minutes the hopper looks for what its finished jobs
  left there, records each file that's gone as `cleared` (with one history
  line per job), rewrites `why.txt` and removes the job's folder once it's
  empty. Only finished real jobs are looked at: a postprocess step deleting
  a leftover is still `trashed`, and a dry run leaves nothing there.
- *The unprocessed folder missing* (a share not mounted, a folder renamed):
  the hopper doesn't look, since every file would seem gone. It records
  nothing until the folder is back.
- *A file renamed inside its job's unprocessed folder*: it's not where it
  was put, so it counts as cleared. (Following it by inode would be possible;
  a rename by hand there reads as "I've dealt with this".)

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

**Revert**

- *A placed file moved, renamed, replaced or deleted in the library since*:
  stuck, left where it is, the plan says which ("no longer in the output
  folder", "a different file now"). Checked by inode and generation.
- *A placed file the next hopper has taken* (with `delete`): stuck, "taken by
  a later hopper"; that hopper's job is the one to revert. The web UI's
  trail shows which.
- *The processor changed the placed file* (beets' tags): a fresh copy of the
  original, if it's still in the input folder, and the changed file goes.
  If the original has gone, the changed file is set aside, and why.txt says
  it's the processor's copy.
- *Staging set to `reflink` on a filesystem without reflinks*: a fresh copy
  can't be made, so the changed file is set aside instead (never a failure).
- *An input the processor consumed*: a fresh copy of its original if it's still
  there (beside the extra it became, under `.revert/`); else nothing to
  revert, said so.
- *Duplicates, leftovers, trashed, cleared and retried files*: nothing was
  placed, so nothing to revert; named explicitly, the plan says why.
- *A job from before the hopper's folders were changed*: it's reverted where it placed its
  files, into the unprocessed folder it had then. If those folders aren't mounted any more,
  it says so.
- *Extras placed before schema 3* (no identity recorded): left, "move it by hand".
- *Cut off part way* (a restart, a full disk, a permission): each file is
  recorded as `reverting` before it moves; on restart the manager (or the
  request's replay) finishes it, recognising a move that happened, a fresh
  copy that happened, and a link made but not yet unlinked. A step that
  fails puts the file back where it was, so it's always in exactly one place
  and the record says which.
- *A name in the job's unprocessed folder already taken* (by hand): stuck,
  before an interruption or after one: the library's file is removed only
  once its copy there is recognisably its own (the same inode, or a fresh
  copy with the original's size and time).
- *Folders left empty in the library*: removed, up to the output folder; a
  folder another job's file is still in stays. A hopper placing into one of
  them at that very moment fails its publish and tries again next turn.
- *A revert or start request made while the manager is starting*: carried
  out after its first turn (once it has its lock and folders), or refused
  with its status if it can't get them ("isn't ready: locked").
- *Revert's check* changes nothing and isn't written to the history.

**The group, in the web UI**

- *Hoppers in a circle* (A's output is B's input and B's output is A's): one
  hopper can't see it, so the web UI, which reads every hopper's settings,
  says "hoppers in a circle: a → b → a" at the top of the board (it was an
  open question; this was the suggestion). It refuses nothing: it only asks.
- *Two hoppers with one name in a group*: the second is left out of the UI
  until it's renamed, and the board says why.
- *A hopper still running an older version* (its database is an older
  schema): shown, with a note; its jobs can't be reverted or followed until
  it restarts with this one.
- *A hopper running a newer version than the UI* (the UI's image wasn't
  updated): drawn in its lane from its settings, and nothing else of it is
  read, since the UI doesn't know its schema. Its node says "newer than this
  web UI", and its page and requests answer 409 with the reason.
- *A request in a newer format than the hopper knows* (requests carry `v`):
  refused, saying to update the hopper. Unknown actions and fields are
  refused too, whatever the version.
- *Its name*: the group's folder's name ("hopper (media)"), since the UI has
  no Docker socket to ask its container's or compose project's name. Mount
  the group at its NAS path and pass `--root` (as `compose.yaml` does);
  mounted at the default `/hoppers`, the title is just "hopper".
- *The UI started without `PUID`*: it refuses to start rather than serve as
  root and leave root's request files in the hoppers' data folders.
- *A file followed across hoppers*: matched by path and inode (the next
  hopper records the inode of the file it took, which is the placed file's).
  Nothing is guessed from names.

**Names**

- *Hoppers sharing an unprocessed folder*: job names carry the hopper's
  name (`movies-0017`, `dated-0003`), so their folders don't collide.
- *A hopper called `job` or `dry`, or ending in `-dry`*: refused, because
  `hopper job dry-3` and `movies-dry-0003` would read two ways.
- *Jobs from the first version* keep their names (`job-0017`) after the
  upgrade, matching the folders they left.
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
