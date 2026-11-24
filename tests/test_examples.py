"""The media examples, run through hopper with stand-ins for FileBot, wrtag and beets.

What's tested is the plumbing: the job folder mounted once, the paths
translated, the tools' exit codes, what ends up in processed and what in
unprocessed. The stand-ins (tests/bin/fake-*) are not the real tools.
"""
import shutil
import unittest

from helpers import REPO, Env

from hopper.model import JobState, Outcome

EXAMPLES = REPO / "examples" / "media"


def with_examples(env: Env) -> Env:
    for kind in ("process", "postprocess"):
        for script in (EXAMPLES / kind).iterdir():
            shutil.copy(script, env.scripts / kind / script.name)
    return env


class ExampleTests(unittest.TestCase):
    def test_movies(self):
        env = with_examples(Env(self, name="movies", extra_env={
            "FILEBOT_LICENSE": "/volume1/docker/hopper/FileBot.psm"}))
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

    def test_movies_nothing_matched_is_not_a_failure(self):
        env = with_examples(Env(self, name="movies", extra_env={"FILEBOT_LICENSE": "/x.psm"}))
        env.start()
        env.tick()
        env.drop("home video/clip.mkv", "clip")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertIn("renamed nothing", env.log(job))
        self.assertTrue((env.unprocessed / job.name / "home video" / "clip.mkv").exists())

    def test_movies_without_a_license_setting_fails(self):
        env = with_examples(Env(self, name="movies"))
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
        env = with_examples(Env(self, name="music"))
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist - Album - 01-01 - 01 one.flac": "1",
                                                    "Artist - Album - 01-02 - 02 two.flac": "2"})
        self.assertEqual(self.left(env, job), ["Album/cover.jpg", "Unknown Album/01.flac", "loose.flac"])
        log = env.log(job)
        self.assertIn("skipped Unknown Album/", log)
        self.assertIn("fake-beet: -c hopper.yaml", log)
        self.assertIn("fake-beet: includes nothing", log)           # no config of yours
        # One container, the job folder mounted once, the beet command itself.
        runs = [line for line in env.docker_log.read_text().splitlines() if line.startswith("docker run")]
        self.assertEqual(len(runs), 1)
        self.assertIn("--entrypoint beet", runs[0])
        self.assertEqual(runs[0].count(" -v "), 1)
        self.assertIn(f"{env.scratch / job.name}:/scratch/job", runs[0])

    def test_music_settings(self):
        """Your config beside the script is included under hopper's; BEETS_PATH
        names the files, folders and quotes included."""
        env = with_examples(Env(self, name="music", extra_env={
            "BEETS_PATH": "$albumartist/$album/$track $title's"}))
        (env.scripts / "process" / "_beets.yaml").write_text("match:\n    strong_rec_thresh: 0.1\n")
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist/Album/01 01 one's.flac": "1",
                                                    "Artist/Album/02 02 two's.flac": "2"})
        self.assertIn("fake-beet: includes yours.yaml", env.log(job))

    def test_music_bad_settings(self):
        """A plugin name that isn't one, or a config of yours that isn't
        there, fails the job before beets runs: everything goes back raw."""
        for extra, reason in (({"BEETS_PLUGINS": "musicbrainz chroma]"}, "isn't a plugin name"),
                              ({"BEETS_PLUGINS": ""}, "BEETS_PLUGINS is empty"),
                              ({"BEETS_CONFIG": "/scripts/process/nothing.yaml"}, "nothing.yaml")):
            with self.subTest(extra=extra):
                env = with_examples(Env(self, name="music", extra_env=extra))
                job = self.music_job(env)
                self.assertEqual(job.state, JobState.FAILED, env.log(job))
                self.assertIn(reason, job.reason)
                self.assertEqual(env.files(env.processed), {})
                self.assertEqual(len(self.left(env, job)), 5)
                self.assertFalse(env.docker_log.exists() and "docker run" in env.docker_log.read_text())

    def test_music_wrtag(self):
        env = with_examples(Env(self, name="music", process="music-wrtag"))
        job = self.music_job(env)
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist - Album - 1-01 - 01 one.flac": "1",
                                                    "Artist - Album - 1-02 - 02 two.flac": "2"})
        self.assertEqual(self.left(env, job), ["Album/cover.jpg", "Unknown Album/01.flac", "loose.flac"])
        self.assertIn("refused Unknown Album", env.log(job))


if __name__ == "__main__":
    unittest.main()
