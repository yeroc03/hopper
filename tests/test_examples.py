"""The example modules, run through hopper with stand-ins for FileBot, wrtag and beets.

What's tested is the plumbing: the job folder mounted once, the paths
translated, the tools' exit codes, what ends up in processed and what in
unprocessed. The stand-ins (tests/bin/fake-*) are not the real tools.
"""
import os
import shutil
import subprocess
import unittest

from helpers import FAKE_BIN, REPO, TEMPLATE, Env, temp_root

from hopper import fsops
from hopper.model import JobState, Outcome

MODULES = REPO / "examples" / "modules"


def with_module(env: Env, module: str) -> Env:
    """Mount an example module at /process (and its postprocess/ at /postprocess)."""
    shutil.rmtree(env.module)
    shutil.copytree(MODULES / module, env.module)
    if (MODULES / module / "postprocess").is_dir():
        shutil.rmtree(env.post_dir)
        shutil.copytree(MODULES / module / "postprocess", env.post_dir)
    return env


MOVIES = '. TheMovieDB "{ny} {vf}"'


class ExampleTests(unittest.TestCase):
    def test_movies(self):
        env = with_module(Env(self, name="movies", process=MOVIES, extra_env={
            "FILEBOT_LICENSE": "/volume1/docker/hopper/FileBot.psm"}), "hopper-filebot")
        env.start()
        env.tick()
        env.drop("Some.Movie.2020.1080p/Some.Movie.2020.1080p.mkv", "movie")
        env.drop("Some.Movie.2020.1080p/sample.mkv", "sample")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Some Movie (2020).mkv": "movie"})
        out = env.outcomes(job)
        self.assertEqual(out["Some.Movie.2020.1080p/sample.mkv"][0], Outcome.UNPROCESSED)
        calls = env.docker_log.read_text()
        self.assertIn(f"-v {env.scratch / job.name}:/scratch/job", calls)
        self.assertIn("-v /volume1/docker/hopper/FileBot.psm:/data/filebot/license.txt:ro", calls)
        self.assertIn(f"-v {env.scratch / 'filebot'}:/data", calls)            # its state lasts
        self.assertIn(f"--name hopper-{job.name}-filebot", calls)

    def test_movies_license_from_the_environment(self):
        import base64
        license = base64.b64encode(b"-----BEGIN PGP SIGNED MESSAGE-----\nFileBot\n").decode()
        env = with_module(Env(self, name="movies", process=MOVIES, extra_env={
            "FILEBOT_LICENSE": license, "FILEBOT_CPUS": "2"}), "hopper-filebot")
        env.start()
        env.tick()
        env.drop("Some.Movie.2020.1080p/Some.Movie.2020.1080p.mkv", "movie")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        written = env.scratch / "filebot" / "license.psm"
        self.assertIn(b"FileBot", written.read_bytes())
        self.assertEqual(written.stat().st_mode & 0o777, 0o600)
        calls = env.docker_log.read_text()
        self.assertIn(f"-v {written}:/data/filebot/license.txt:ro", calls)
        self.assertIn("--cpus 2", calls)

    def test_movies_nothing_matched_is_not_a_failure(self):
        env = with_module(Env(self, name="movies", process=MOVIES,
                              extra_env={"FILEBOT_LICENSE": "/x.psm"}), "hopper-filebot")
        env.start()
        env.tick()
        env.drop("home video/clip.mkv", "clip")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertIn("renamed nothing", env.log(job))
        self.assertTrue((env.unprocessed / job.name / "home video" / "clip.mkv").exists())

    def test_movies_without_a_license_setting_fails(self):
        env = with_module(Env(self, name="movies", process=MOVIES), "hopper-filebot")
        env.start()
        env.tick()
        env.drop("Some.Movie.2020/a.mkv")
        job = env.process()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("FILEBOT_LICENSE", job.reason)

    def music_job(self, env: Env):
        """An album, its cover, an album beets can't match, a loose file."""
        env.start()
        env.tick()
        env.drop("Album/01 one.flac", "1")
        env.drop("Album/02 two.flac", "2")
        env.drop("Album/cover.jpg", "jpg")
        env.drop("Unknown Album/01.flac", "u")
        env.drop("loose.flac", "l")
        return env.process()

    def left(self, env: Env, job):
        return sorted(k for k in env.files(env.unprocessed / job.name) if k != "why.txt")

    def test_music(self):
        """The module as shipped: the owner's _beets.yaml decides plugins and paths."""
        env = with_module(Env(self, name="music"), "hopper-beets")
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {
            "Artist/Album/Artist - Album - 01 - 01 one.flac": "1",
            "Artist/Album/Artist - Album - 02 - 02 two.flac": "2"})
        self.assertEqual(self.left(env, job), ["Album/cover.jpg", "Unknown Album/01.flac", "loose.flac"])
        log = env.log(job)
        self.assertIn("skipped Unknown Album/", log)
        self.assertIn("fake-beet: -c hopper.yaml", log)
        self.assertIn("fake-beet: includes yours.yaml", log)
        self.assertIn("fake-beet: plugins [musicbrainz, fetchart, embedart, fromfilename, chroma, "
                      "lastgenre, inline, scrub, hopperreport]", log)
        self.assertIn("fake-beet: strong_rec_thresh 0.25", log)
        # One container, the job folder mounted once, the beet command itself.
        runs = [line for line in env.docker_log.read_text().splitlines() if line.startswith("docker run")]
        self.assertEqual(len(runs), 1)
        self.assertIn("--entrypoint beet", runs[0])
        self.assertIn(f"--name hopper-{job.name}-beets", runs[0])
        self.assertEqual(runs[0].count(" -v "), 1)
        self.assertIn(f"{env.scratch / job.name}:/scratch/job", runs[0])
        # The module's _python/ (titlecase, for the plugin) on beets' path, apart from the plugins.
        self.assertIn("-e PYTHONPATH=/scratch/job/beets/python", runs[0])

    def test_music_python_packages(self):
        """_python/ carries the titlecase package the image lacks, pure Python:
        small words lower, a word in capitals kept. A title all in capitals
        the package recases; the plugin's all_caps: yes is what keeps it."""
        python = MODULES / "hopper-beets" / "_python"
        code = ("import titlecase, sys; print(titlecase.__file__);"
                "[print(titlecase.titlecase(t)) for t in sys.argv[1:]]")
        result = subprocess.run(
            ["python3", "-I", "-c", f"import sys; sys.path.insert(0, {str(python)!r}); {code}",
             "dance the night away", "I CAN'T STOP ME", "Like OOH-AHH"],
            capture_output=True, text=True, check=True)
        where, *titles = result.stdout.splitlines()
        self.assertTrue(where.startswith(str(python)), where)
        self.assertEqual(titles, ["Dance the Night Away", "I Can't Stop Me", "Like OOH-AHH"])
        self.assertTrue((python / "titlecase" / "LICENSE.txt").is_file())

    def test_music_without_a_config(self):
        """The module's own defaults: flat names, musicbrainz and chroma."""
        env = with_module(Env(self, name="music"), "hopper-beets")
        (env.module / "_beets.yaml").unlink()
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist - Album - 01-01 - 01 one.flac": "1",
                                                    "Artist - Album - 01-02 - 02 two.flac": "2"})
        self.assertIn("fake-beet: includes nothing", env.log(job))
        self.assertIn("fake-beet: plugins [musicbrainz, chroma, hopperreport]", env.log(job))

    def test_music_settings(self):
        """Your config in the module is included under hopper's; BEETS_PATH
        names the files when it has no paths, folders and quotes included."""
        env = with_module(Env(self, name="music", extra_env={
            "BEETS_PATH": "$albumartist/$album/$track $title's"}), "hopper-beets")
        (env.module / "_beets.yaml").write_text("match:\n    strong_rec_thresh: 0.1\n")
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist/Album/01 01 one's.flac": "1",
                                                    "Artist/Album/02 02 two's.flac": "2"})
        self.assertIn("fake-beet: includes yours.yaml", env.log(job))
        self.assertIn("fake-beet: strong_rec_thresh 0.1", env.log(job))

    def test_music_plugins(self):
        """Your config's plugins line, in any of YAML's forms; musicbrainz added if missing;
        BEETS_PLUGINS over both."""
        for config, extra, want in (
                ("plugins:\n  - fetchart   # art\n  - chroma\nmatch: {}\n", {},
                 "[musicbrainz, fetchart, chroma, hopperreport]"),
                ("plugins: [fetchart, 'inline']\n", {}, "[musicbrainz, fetchart, inline, hopperreport]"),
                ("plugins: fetchart\n", {"BEETS_PLUGINS": "musicbrainz scrub"},
                 "[musicbrainz, scrub, hopperreport]")):
            with self.subTest(config=config, extra=extra):
                env = with_module(Env(self, name="music", extra_env=extra), "hopper-beets")
                (env.module / "_beets.yaml").write_text(config)
                job = self.music_job(env)
                self.assertEqual(job.state, JobState.DONE, env.log(job))
                self.assertIn(f"fake-beet: plugins {want}", env.log(job))
                if "BEETS_PLUGINS" not in extra:
                    self.assertIn("added the musicbrainz plugin", env.log(job))

    def test_music_bad_settings(self):
        """A plugin name that isn't one, or a config of yours that isn't
        there, fails the job before beets runs: everything goes back raw."""
        for extra, reason in (({"BEETS_PLUGINS": "musicbrainz chroma]"}, "isn't a plugin name"),
                              ({"BEETS_PLUGINS": ""}, "BEETS_PLUGINS is empty"),
                              ({"BEETS_CONFIG": "/process/nothing.yaml"}, "nothing.yaml")):
            with self.subTest(extra=extra):
                env = with_module(Env(self, name="music", extra_env=extra), "hopper-beets")
                job = self.music_job(env)
                self.assertEqual(job.state, JobState.FAILED, env.log(job))
                self.assertIn(reason, job.reason)
                self.assertEqual(env.files(env.processed), {})
                self.assertEqual(len(self.left(env, job)), 5)
                self.assertFalse(env.docker_log.exists() and "docker run" in env.docker_log.read_text())

    def test_music_wrtag(self):
        env = with_module(Env(self, name="music"), "hopper-wrtag")
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist - Album - 1-01 - 01 one.flac": "1",
                                                    "Artist - Album - 1-02 - 02 two.flac": "2"})
        self.assertEqual(self.left(env, job), ["Album/cover.jpg", "Unknown Album/01.flac", "loose.flac"])
        self.assertIn("refused Unknown Album", env.log(job))

    def test_ffmpeg(self):
        july = 1_720_094_400
        env = with_module(Env(self, name="encode", extra_env={"FFMPEG_CPUS": "4"}),
                          "hopper-ffmpeg")
        env.start()
        env.tick()
        env.drop("trip/holiday.mov", "holiday", mtime=july)
        env.drop("trip/broken.mp4", "corrupt")
        env.drop("trip/notes.txt", "notes")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        placed = env.processed / "trip" / "holiday.mkv"
        self.assertEqual(env.files(env.processed), {
            "trip/holiday.mkv": "encoded holiday with -map 0:V -map 0:a? -map 0:s? -map_metadata 0 "
                                "-c:v libsvtav1 -crf 32 -preset 6 -c:a copy -c:s copy\n"})
        self.assertEqual(placed.stat().st_mtime, july)                 # the source's time
        out = {f.path: (f.outcome, f.reason) for f in env.db.job_files.for_job(job.id)}
        self.assertEqual(out["trip/holiday.mov"][0], Outcome.CONSUMED)
        self.assertEqual(out["trip/broken.mp4"][0], Outcome.UNPROCESSED)
        self.assertIn("Invalid data found when processing input", out["trip/broken.mp4"][1])
        self.assertIn("not a video", out["trip/notes.txt"][1])
        runs = [line for line in env.docker_log.read_text().splitlines()
                if line.startswith("docker run")]
        self.assertEqual(len(runs), 2)                                 # not for notes.txt
        self.assertIn(f"--name hopper-{job.name}-ffmpeg --cpus 4", runs[0])
        self.assertIn(f"-v {env.scratch / job.name}:/scratch/job", runs[0])

    def test_ffmpeg_options_of_your_own(self):
        env = with_module(Env(self, name="encode",
                              process=". --ext mp4 -map 0 -c:v libx264 -crf 20"),
                          "hopper-ffmpeg")
        env.start()
        env.tick()
        env.drop("clip.MKV", "clip")                                   # any case
        env.process()
        self.assertEqual(env.files(env.processed),
                         {"clip.mp4": "encoded clip with -map_metadata 0 -map 0 -c:v libx264 "
                                      "-crf 20\n"})


    def test_archive(self):
        """The smallest tool-container module: labelled, so hopper can remove it."""
        env = with_module(Env(self, name="photos"), "hopper-archive")
        env.start()
        env.tick()
        env.drop("Photos/1.jpg", "one")
        env.drop("notes.txt", "notes")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(sorted(env.files(env.processed)), ["Photos.tar.gz", "notes.txt.tar.gz"])
        self.assertEqual({o for o, _ in env.outcomes(job).values()}, {Outcome.CONSUMED})
        calls = env.docker_log.read_text()
        self.assertIn(f"--label hopper.job={env.manager.id}/{job.name}", calls)
        self.assertIn(f"ps -aq --filter label=hopper.job={env.manager.id}/{job.name}", calls)

    def test_the_template_works_as_it_is(self):
        """HOPPER_PROCESS unset is ., the module at /process: the template places everything."""
        env = Env(self)
        shutil.rmtree(env.module)
        shutil.copytree(TEMPLATE, env.module)
        env.start()
        env.tick()
        env.drop("Rel/a.mkv", "a")
        env.drop("b.txt", "b")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(job.process_script, "process.sh")
        self.assertEqual(env.files(env.processed), {"Rel/a.mkv": "a", "b.txt": "b"})


class ByHandTests(unittest.TestCase):
    """A module run by hand on two folders: _hopper.sh reads the module's test.sh."""

    def setUp(self):
        self.root = temp_root()
        self.addCleanup(fsops.remove_tree, self.root)
        self.input, self.output = self.root / "t" / "input", self.root / "t" / "output"
        self.input.mkdir(parents=True)
        self.output.mkdir()
        self.log = self.root / "docker.log"

    def run_entry(self, entry, *args, **env):
        full = {"PATH": f"{FAKE_BIN}:{os.environ['PATH']}", "DOCKER_LOG": str(self.log),
                "HOPPER_WORKSPACE": str(self.root / "workspace"), **env}
        return subprocess.run([str(entry), *map(str, args)], env=full, capture_output=True,
                              text=True, timeout=30)

    def test_filebot_by_hand(self):
        (self.input / "Some.Movie.2020.1080p").mkdir()
        (self.input / "Some.Movie.2020.1080p" / "Some.Movie.2020.1080p.mkv").write_text("movie")
        entry = MODULES / "hopper-filebot" / "process.sh"
        done = self.run_entry(entry, self.input, self.output, "TheMovieDB", "{ny} {vf}",
                              FILEBOT_LICENSE="/volume1/docker/hopper/FileBot.psm",
                              SUDO_UID="1026", SUDO_GID="100")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(p.name for p in self.output.rglob("*.mkv")),
                         ["Some Movie (2020).mkv"])
        calls = self.log.read_text()
        self.assertIn("--label hopper.job=test", calls)                 # test.sh's stand-ins
        self.assertIn("-e PUID=1026 -e PGID=100", calls)                # the user who ran sudo
        self.assertIn(f"-v {self.root / 't'}:/scratch/job", calls)      # both folders, one mount

    def test_archive_by_hand(self):
        (self.input / "Rel").mkdir()
        (self.input / "Rel" / "a.txt").write_text("a")
        done = self.run_entry(MODULES / "hopper-archive" / "process.sh", self.input, self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([p.name for p in self.output.iterdir()], ["Rel.tar.gz"])
        self.assertIn("--label hopper.job=test", self.log.read_text())

    def test_ffmpeg_by_hand_a_folder_or_one_file(self):
        (self.input / "a.mkv").write_text("a")
        (self.input / "b.mkv").write_text("b")
        module = MODULES / "hopper-ffmpeg"
        done = self.run_entry(module / "ffmpeg.sh", self.input / "a.mkv", self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(p.name for p in self.output.iterdir()), ["a.mkv"])
        done = self.run_entry(module / "process.sh", self.input, self.output, "-c:v", "libx264")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("each_file: 1 of 2 files done with ffmpeg.sh", done.stdout)  # a.mkv's taken
        self.assertIn("encoded b with", (self.output / "b.mkv").read_text())

    def test_the_template_by_hand(self):
        (self.input / "Rel").mkdir()
        (self.input / "Rel" / "a.txt").write_text("a")
        done = self.run_entry(TEMPLATE / "process.sh", self.input, self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.output / "Rel" / "a.txt").read_text(), "a")
        self.assertEqual([p for p in self.input.rglob("*") if p.is_file()], [])   # folders stay

    def test_the_folders_must_sit_side_by_side(self):
        entry = MODULES / "hopper-filebot" / "process.sh"
        done = self.run_entry(entry, self.input, "/", "TheMovieDB", "{ny}")
        self.assertEqual(done.returncode, 2)
        self.assertIn("put them side by side", done.stderr)

    def test_without_hopper_or_test_sh_it_says_so(self):
        module = self.root / "mine"
        shutil.copytree(MODULES / "hopper-wrtag", module)
        (module / "test.sh").unlink()
        done = self.run_entry(module / "process.sh", self.input, self.output)
        self.assertEqual(done.returncode, 2)
        self.assertIn("not under hopper, and there's no", done.stderr)
        done = self.run_entry(module / "process.sh", self.input, self.output,
                              HOPPER_ENABLED="1", HOPPER_USER="1:1", HOPPER_LABEL="l",
                              HOPPER_CONTAINER="c")
        self.assertNotIn("not under hopper", done.stderr)               # hopper's own values

    def test_every_module_has_process_sh_test_sh_and_the_template_s_adapter(self):
        for module in sorted(MODULES.iterdir()):
            with self.subTest(module=module.name):
                self.assertTrue((module / "process.sh").is_file())
                self.assertTrue((module / "test.sh").is_file())
                self.assertFalse((module / "dir").exists() or (module / "file").exists())
                for helper in ("_hopper.sh", "_each.py"):
                    copy = module / helper
                    if helper == "_hopper.sh" or copy.exists():
                        self.assertEqual(copy.read_text(), (TEMPLATE / helper).read_text(),
                                         f"{copy} differs from the template's")


if __name__ == "__main__":
    unittest.main()
