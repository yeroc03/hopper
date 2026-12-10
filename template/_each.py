#!/usr/bin/env python3
"""_each.py: run a script once per file, so a processor's work only has to handle one file.

A processor's process calls it through _hopper.sh's each_file:

    each_file SCRIPT [arguments]       runs   _each.py INPUT OUTPUT SCRIPT [arguments]

and for every file under INPUT, in name order, it runs:

    SCRIPT FILE OUTDIR [arguments]

with OUTDIR an empty folder of its own in the job's tmp/. Then:

- exit 0: what the script left in OUTDIR goes to OUTPUT, in the same subfolder
  FILE was in. FILE counts as consumed (_each.py deletes it), unless the
  script moved FILE itself into OUTDIR: that's a rename, and hopper sees the
  file placed under its new name. A script that made nothing and left FILE
  where it was has declined it: FILE stays, and is set aside.
- any other exit code: OUTDIR is thrown away and FILE stays where it was, so
  it's set aside, raw, with the script's last line of output as the reason
  (written to the job's .reasons). One bad file never fails the rest.

A result whose name is already taken in OUTPUT (two files of the job became
the same name) is never overwritten: that file is treated as failed.

It writes "3 of 12: name" to the job's .progress as it goes, and passes
EACH_STARTED (when the run began, in seconds since the epoch) to every run,
so scripts that stamp a time give every file of a job the same one. It
exits 0 unless something went wrong beyond a single file.

The same file in every processor that uses it: copy it from hopper's template/,
never edit it (a test in hopper's repository checks).
"""
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path


def command(entry: Path, args):
    """The script's command line: its #! interpreter (read here, so a script copied
    without its execute bit still runs), else bash."""
    interpreter = ["/bin/bash"]
    try:
        with open(entry, "rb") as fh:
            first = fh.readline(512).decode("utf-8", "replace").strip()
        if first.startswith("#!") and shlex.split(first[2:].strip()):
            interpreter = shlex.split(first[2:].strip())
    except OSError:
        pass
    return [*interpreter, str(entry), *args]


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


def last_line(text: str) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


def files_under(root: Path):
    found = []
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            path = Path(folder) / name
            if path.is_file() and not path.is_symlink():
                found.append(path)
    return found


def main(argv) -> int:
    if len(argv) < 3:
        print("usage: _each.py INPUT OUTPUT SCRIPT [arguments]", file=sys.stderr)
        return 2
    source, target, entry, args = Path(argv[0]), Path(argv[1]), Path(argv[2]), argv[3:]
    job = Path(os.environ.get("HOPPER_JOB_DIR") or source.parent)
    scratch = job / "tmp" / "each"
    reasons = job / ".reasons"
    env = dict(os.environ, EACH_STARTED=str(int(time.time())))
    files = files_under(source)
    failed = 0
    for n, path in enumerate(files, 1):
        rel = path.relative_to(source)
        (job / ".progress").write_text(f"{n} of {len(files)}: {rel}\n")
        outdir = scratch / str(n)
        shutil.rmtree(outdir, ignore_errors=True)
        outdir.mkdir(parents=True)
        inode = path.stat().st_ino
        run = subprocess.run(command(entry, [str(path), str(outdir), *args]), cwd=str(job),
                             env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, errors="replace")
        if run.stdout:
            sys.stdout.write(run.stdout)
            sys.stdout.flush()
        why = None
        if run.returncode != 0:
            why = f"{entry.name} exited with {run.returncode}" + (
                f": {last_line(run.stdout)}" if last_line(run.stdout) else "")
        else:
            results = files_under(outdir)
            if not results and path.exists():
                why = f"{entry.name} made nothing from it" + (
                    f": {last_line(run.stdout)}" if last_line(run.stdout) else "")
            else:
                dest = target / rel.parent
                taken = [r for r in results if os.path.lexists(dest / r.relative_to(outdir))]
                if taken:
                    why = f"{dest / taken[0].relative_to(outdir)} is already taken in output/"
                else:
                    moved_itself = any(r.stat().st_ino == inode for r in results)
                    for r in results:
                        final = dest / r.relative_to(outdir)
                        final.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(r, final)
                    if not moved_itself and path.exists():
                        path.unlink()                    # consumed: made into something new
        if why:
            if not path.exists():                        # the entry moved it, then failed
                for r in files_under(outdir):
                    if r.stat().st_ino == inode:
                        os.rename(r, path)
                        break
            failed += 1
            print(f"each_file: left {rel}: {why}")
            with open(reasons, "a") as fh:
                fh.write(f"{escape(str(rel))}\t{escape(why)}\n")
        shutil.rmtree(outdir, ignore_errors=True)
    shutil.rmtree(scratch, ignore_errors=True)
    print(f"each_file: {len(files) - failed} of {len(files)} files done with {entry.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
