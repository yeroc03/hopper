"""The media examples, run through hopper with stand-ins for FileBot and wrtag.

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

    def test_music(self):
        env = with_examples(Env(self, name="music"))
        env.start()
        env.tick()
        env.drop("Album/01 one.flac", "1")
        env.drop("Album/02 two.flac", "2")
        env.drop("Album/cover.jpg", "jpg")
        env.drop("Unknown Album/01.flac", "u")
        env.drop("loose.flac", "l")
        job = env.process()
        self.assertEqual(job.state, JobState.DONE, env.log(job))
        self.assertEqual(env.files(env.processed), {"Artist - Album - 1-01 - 01 one.flac": "1",
                                                    "Artist - Album - 1-02 - 02 two.flac": "2"})
        left = sorted(k for k in env.files(env.unprocessed / job.name) if k != "why.txt")
        self.assertEqual(left, ["Album/cover.jpg", "Unknown Album/01.flac", "loose.flac"])
        self.assertIn("no confident match for Unknown Album", env.log(job))


if __name__ == "__main__":
    unittest.main()
