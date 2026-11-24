"""hopperreport: a beets plugin that says, one line per album, what beets
decided and why. music.sh copies it into the job folder and loads it.

    beets: tagged Album (2001)/ as Artist - Album (98.2%)
    beets: skipped Other/: 87.1% like Artist - Other, needs over 96.0%;
           against it: missing tracks 6.0, tracks 4.2, year 2.7;
           2 of the release's tracks aren't here https://musicbrainz.org/release/...

In quiet mode beets itself only prints "Skipping.", so without this the log
wouldn't say whether an album was refused for its tags, its track count or
because MusicBrainz found nothing. It also writes the album it's on to
hopper's .progress file, and a count at the end.

Settings (music.sh sets them): hopperreport.input, the input folder as beets
sees it, cut from the front of names; hopperreport.progress, the file.
"""
from beets import config
from beets.plugins import BeetsPlugin
from beets.util import displayable_path


class HopperReport(BeetsPlugin):
    def __init__(self):
        super().__init__()
        self.config.add({"input": "", "progress": ""})
        self.started = 0
        self.tagged = 0
        self.register_listener("import_task_start", self.on_start)
        self.register_listener("import_task_choice", self.on_choice)
        self.register_listener("album_imported", self.on_imported)
        self.register_listener("import", self.on_end)

    def folder(self, task):
        """The album's folder, relative to input/."""
        if not task.paths:
            return "?"
        path = displayable_path(task.paths[0])
        top = self.config["input"].as_str().rstrip("/")
        if path == top:
            return "the loose files in input/"
        if path.startswith(top + "/"):
            return path[len(top) + 1:] + "/"
        return path

    def on_start(self, session, task):
        self.started += 1
        progress = self.config["progress"].as_str()
        if progress:
            with open(progress, "a") as f:
                f.write(f"beets: {self.folder(task)}\n")

    def on_imported(self, lib, album):
        self.tagged += 1

    def on_end(self, lib, paths):
        rest = self.started - self.tagged
        line = f"beets: {self.tagged} of {self.started} albums tagged"
        if rest:
            line += f"; {rest} stay in input/ and go to unprocessed"
        say(line)

    def on_choice(self, session, task):
        name = self.folder(task)
        best = task.candidates[0] if task.candidates else None
        if task.apply and task.match is not None:
            say(f"beets: tagged {name} as {title(task.match)} ({similarity(task.match)})")
            return
        if best is None:
            say(f"beets: skipped {name}: no candidates (too few tags to search "
                "on, or it isn't on MusicBrainz)")
            return
        say(f"beets: skipped {name}: {similarity(best)} like {title(best)}, "
            f"{why_not(best)}{against(best)}{counts(best)} {url(best)}")


def say(line):
    print(line, flush=True)


def title(match):
    return f"{match.info.artist} - {match.info.album}"


def similarity(match):
    return f"{(1 - match.distance.distance) * 100:.1f}%"


def url(match):
    return match.info.data_url or match.info.album_id or ""


def why_not(match):
    """Why the best candidate wasn't applied: too far off, or a penalty
    that caps it below a strong match (missing tracks, by default)."""
    threshold = config["match"]["strong_rec_thresh"].as_number()
    if match.distance.distance >= threshold:
        return f"needs over {(1 - threshold) * 100:.1f}%"
    keys = set(match.distance.keys())
    for track_distance in match.distance.tracks.values():
        keys.update(track_distance.keys())
    max_rec = config["match"]["max_rec"]
    capped = sorted(k for k in keys if k in max_rec.keys() and max_rec[k].as_str() != "strong")
    if capped:
        return "close enough, but has " + ", ".join(k.replace("_", " ") for k in capped)
    return "not chosen"


def against(match):
    """The biggest penalties, in points of similarity lost."""
    parts = [f"{key.replace('_', ' ')} {value * 100:.1f}"
             for key, value in list(match.distance.items())[:4]]
    return "; against it: " + ", ".join(parts) if parts else ""


def counts(match):
    notes = []
    if match.extra_tracks:
        n = len(match.extra_tracks)
        notes.append(f"{n} of the release's tracks {'is' if n == 1 else 'are'}n't here")
    if match.extra_items:
        n = len(match.extra_items)
        notes.append(f"{n} {'file does' if n == 1 else 'files do'}n't fit the release")
    return "; " + ", ".join(notes) if notes else ""
