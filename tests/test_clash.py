"""clash: a job's clashes placed under another name. Nothing in the output is overwritten, a file is
placed once, and what's recorded is what happened."""
import errno
import unittest
from unittest import mock

from helpers import Env

from hopper import fsops, inbox
from hopper.jobs import identity
from hopper.model import Outcome

TAG = 'cd "$1"; for i in *; do printf TAG >>"$i"; mv "$i" "$2"/; done'       # a processor that changes files, as beets does


class ClashTests(unittest.TestCase):
    def clashing(self, postprocess, taken, dropped, process="copy"):
        """A hopper whose output already holds taken, after a job of dropped ({path: content})."""
        env = Env(self, process=process, postprocess=postprocess)
        for rel, content in taken.items():
            path = env.processed / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        env.start()
        env.tick()
        for rel, content in dropped.items():
            env.drop(rel, content)
        return env, env.process()

    def ask(self, env, what, job):
        """A request, carried out: post, revert or retry."""
        inbox.submit(env.data / "requests", what, job=job.name)
        env.tick()
        env.finish()

    def left(self, env, job):
        """What's in the job's unprocessed folder, but for the note."""
        return {name: text for name, text in env.files(env.unprocessed / job.name).items() if name != "why.txt"}

    def restart(self, env, postprocess):
        """The hopper started again, with other steps."""
        env.manager.shutdown()
        env.env["HOPPER_POSTPROCESS"] = postprocess
        env.start()
        env.tick()

    # -- the clash folder ----------------------------------------------------------------------

    def test_every_clash_leaves_its_finished_file_whether_or_not_clash_is_listed(self):
        env, job = self.clashing("none", {"films/x-a.mkv": "old"}, {"Rel/a.mkv": "new"}, process='move "films/x-{name}"')
        self.assertEqual(self.left(env, job), {"Rel/a.mkv": "new", ".clash/films/x-a.mkv": "new"})
        why = env.files(env.unprocessed / job.name)["why.txt"]
        self.assertIn("already in the library as films/x-a.mkv", why)
        self.assertRegex(why, r"\.clash/films/x-a\.mkv +finished by move: its name was taken")

    def test_the_finished_file_without_hard_links(self):
        with mock.patch("hopper.fsops.os.link", side_effect=OSError(errno.EPERM, "not here")):
            env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.assertEqual(self.left(env, job), {"a.mkv": "new", ".clash/a.mkv": "new"})

    def test_one_the_processor_only_renamed_costs_no_space(self):
        env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        folder = env.unprocessed / job.name
        self.assertEqual((folder / "a.mkv").stat().st_ino, (folder / ".clash/a.mkv").stat().st_ino)

    def test_a_hopper_watching_the_unprocessed_folder_sees_it_once(self):
        env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        found, _ = fsops.walk(env.unprocessed)
        self.assertEqual(sorted(found), [f"{job.name}/a.mkv", f"{job.name}/why.txt"])

    def test_the_original_taken_by_hand_leaves_the_finished_file(self):
        env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        (env.unprocessed / job.name / "a.mkv").unlink()
        env.advance(600)
        env.tick()
        self.assertEqual(env.outcomes(job)["a.mkv"][0], Outcome.CLEARED)
        self.assertEqual(self.left(env, job), {".clash/a.mkv": "new"})
        self.assertIn(".clash/a.mkv", env.files(env.unprocessed / job.name)["why.txt"])
        self.restart(env, "clash")
        self.ask(env, "post", job)                                           # the folder is what says there's work
        self.assertEqual(env.files(env.processed), {"a.mkv": "old", "a (1).mkv": "new"})
        self.assertFalse((env.unprocessed / job.name).exists())

    def test_a_retry_takes_the_finished_file_away(self):
        env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.ask(env, "retry", job)
        self.assertFalse((env.unprocessed / job.name / ".clash").exists())

    def test_with_no_finished_file_it_says_to_retry(self):
        """A job from before hopper kept them, or cleanup has thrown it away."""
        env, job = self.clashing("cleanup; clash", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})
        self.assertEqual(self.left(env, job), {"a.mkv": "new"})
        self.assertIn(f"1 has no finished file any more: hopper retry {job.name}", env.log(job))

    def test_a_file_an_older_hopper_kept_in_extras(self):
        env = Env(self, postprocess="none")
        env.script("process", "p", 'rm "$1"/*; echo made > "$2/poster.jpg"')
        env.processed.mkdir()
        (env.processed / "poster.jpg").write_text("another")
        env.start()
        env.tick()
        env.drop("a.mkv")
        job = env.process()
        folder = env.unprocessed / job.name
        (folder / ".clash").rename(folder / "_extras")
        env.db.execute("UPDATE job_files SET current_path = ? WHERE file_id IS NULL", (f"{job.name}/_extras/poster.jpg",))
        self.restart(env, "clash")
        self.ask(env, "post", job)
        self.assertEqual(env.files(env.processed), {"poster.jpg": "another", "poster (1).jpg": "made\n"})
        self.assertFalse(folder.exists())

    # -- the name ------------------------------------------------------------------------------

    def test_the_new_file_gets_a_free_name(self):
        env, job = self.clashing("clash", {"Film/a.mkv": "old", "Film/a (1).mkv": "older"}, {"Film/a.mkv": "new"})
        self.assertEqual(env.files(env.processed),
                         {"Film/a.mkv": "old", "Film/a (1).mkv": "older", "Film/a (2).mkv": "new"})
        self.assertEqual(env.files(env.unprocessed), {})
        self.assertFalse((env.unprocessed / job.name).exists())
        p = env.db.passes.taken(job.id)[0]
        self.assertEqual((p.decision, p.outcome, p.wanted_path, p.current_path),
                         (Outcome.UNPROCESSED, Outcome.PROCESSED, "Film/a.mkv", "Film/a (2).mkv"))
        self.assertIn("already in the library as Film/a.mkv", p.why)
        self.assertIn("placed as Film/a (2).mkv by clash", p.why)
        self.assertIn("placed 1 clash under another name", env.log(job))

    def test_a_higher_number_is_always_a_newer_file(self):
        env, _ = self.clashing("clash", {"a.mkv": "old", "a (3).mkv": "third"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed)["a (4).mkv"], "new")       # not the gap, a (1)

    def test_rules_and_a_clash_none_of_them_names(self):
        env, job = self.clashing('clash *.mkv "{parent}/{stem}{num: - alt%d}{suffix}"',
                                 {"a.mkv": "old", "a.nfo": "old"}, {"a.mkv": "new", "a.nfo": "new"})
        self.assertEqual(env.files(env.processed), {"a.mkv": "old", "a.nfo": "old", "a - alt1.mkv": "new"})
        left = env.files(env.unprocessed)
        self.assertEqual(left[f"{job.name}/a.nfo"], "new")
        self.assertNotIn("a.mkv", left[f"{job.name}/why.txt"])
        self.assertIn("placed 1 clash under another name, left 1", env.log(job))

    def test_the_fields_are_the_wanted_name_s(self):
        """Not the one it arrived with: move has given it another by then."""
        env, _ = self.clashing('clash films/* "{parent}/{stem}{repeat}{suffix}"', {"films/x-a.mkv": "old"},
                               {"Rel/a.mkv": "new"}, process='move "films/x-{name}"')
        self.assertEqual(env.files(env.processed), {"films/x-a.mkv": "old", "films/x-a (copy).mkv": "new"})

    def test_the_date_is_the_job_s_and_the_number_only_when_needed(self):
        env, job = self.clashing('clash "{stem} {date} {num}{suffix}"', {"a.mkv": "old"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed)[f"a {job.started_at[:10]}.mkv"], "new")
        env.drop("a.mkv", "newer")
        env.process()
        self.assertEqual(env.files(env.processed)[f"a {job.started_at[:10]} (1).mkv"], "newer")

    def test_a_folder_s_number_counts_only_when_the_file_is_in_it(self):
        env, _ = self.clashing('clash "dupes{num}/{name}"', {"a.jpg": "1", "b.jpg": "2", "dupes/a.jpg": "3"},
                               {"a.jpg": "4", "b.jpg": "5"})
        placed = env.files(env.processed)
        self.assertEqual((placed["dupes (1)/a.jpg"], placed["dupes/b.jpg"]), ("4", "5"))

    def test_without_a_number_the_second_of_one_name_stays(self):
        env, job = self.clashing('clash "dupes/{name}"', {"x/a.jpg": "1", "y/a.jpg": "2"},
                                 {"x/a.jpg": "3", "y/a.jpg": "4"})
        self.assertEqual(env.files(env.processed)["dupes/a.jpg"], "3")
        self.assertEqual(env.files(env.unprocessed)[f"{job.name}/y/a.jpg"], "4")

    def test_a_folder_in_the_way_isn_t_cured_by_a_number(self):
        for taken in ({"film/b.mkv": "x"}, {"Film": "a file"}):              # differs only in case; not a folder
            env, job = self.clashing("clash", taken, {"Film/a.mkv": "new"})
            self.assertEqual(env.files(env.processed), taken)
            self.assertEqual(env.files(env.unprocessed)[f"{job.name}/Film/a.mkv"], "new")

    def test_a_name_differing_only_in_case(self):
        env, _ = self.clashing("clash", {"A.mkv": "old", "A (1).mkv": "older"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed), {"A.mkv": "old", "A (1).mkv": "older", "a (2).mkv": "new"})

    # -- which files ---------------------------------------------------------------------------

    def test_only_clashes(self):
        env, job = self.clashing("clash", {}, {"a.mkv": "a", "a.nfo": "b"}, process="move *.mkv")
        self.assertEqual(env.files(env.processed), {"a.mkv": "a"})
        self.assertIn(f"{job.name}/a.nfo", env.files(env.unprocessed))       # no rule of move's names it
        self.assertIn("no clashes", env.log(job))

    def test_not_a_failed_job_s_files(self):
        env = Env(self, postprocess="clash")
        env.script("process", "p", 'mv "$1"/* "$2"/; exit 3')
        env.processed.mkdir()
        (env.processed / "a.mkv").write_text("old")
        env.start()
        env.tick()
        env.drop("a.mkv", "new")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})
        self.assertIn(f"{job.name}/a.mkv", env.files(env.unprocessed))

    def test_a_file_the_processor_made(self):
        env = Env(self)
        env.script("process", "p", 'rm "$1"/*; echo made > "$2/poster.jpg"')
        env.script("postprocess", "show", 'cat "$3"')
        env.postprocess("clash; @show")
        env.processed.mkdir()
        (env.processed / "poster.jpg").write_text("another")
        env.start()
        env.tick()
        env.drop("a.mkv")
        job = env.process()
        self.assertEqual(env.files(env.processed), {"poster.jpg": "another", "poster (1).jpg": "made\n"})
        self.assertEqual(env.files(env.unprocessed), {})
        self.assertIn("extra\t-\tposter (1).jpg", env.log(job))

    # -- after it ------------------------------------------------------------------------------

    def test_the_steps_after_it_see_it_placed(self):
        env = Env(self, process="copy")
        env.script("postprocess", "show", 'cat "$3"')
        env.postprocess("clash; @show")
        env.processed.mkdir()
        (env.processed / "a.mkv").write_text("old")
        env.start()
        env.tick()
        env.drop("a.mkv", "new")
        self.assertIn("processed\ta.mkv\ta (1).mkv", env.log(env.process()))

    def test_a_revert_isn_t_undone_by_running_the_steps_again(self):
        env, job = self.clashing("clash", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.ask(env, "revert", job)
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})
        self.assertEqual(env.files(env.unprocessed)[f"{job.name}/a.mkv"], "new")
        self.ask(env, "post", job)
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})

    def test_a_job_from_before_you_used_it(self):
        env, job = self.clashing("none", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})
        env.manager.shutdown()
        env.env["HOPPER_POSTPROCESS"] = "clash"
        env.start()
        env.tick()
        self.ask(env, "post", job)
        self.assertEqual(env.files(env.processed), {"a.mkv": "old", "a (1).mkv": "new"})
        self.ask(env, "post", job)                                           # and again: nothing left to do
        self.assertEqual(env.files(env.processed), {"a.mkv": "old", "a (1).mkv": "new"})

    # -- a processor that changes files --------------------------------------------------------

    def tagging(self, postprocess, taken, dropped):
        """As clashing, with a processor that tags each file."""
        env = Env(self, postprocess=postprocess)
        env.script("process", "p", TAG)
        env.processed.mkdir()
        for rel, content in taken.items():
            (env.processed / rel).write_text(content)
        env.start()
        env.tick()
        for rel, content in dropped.items():
            env.drop(rel, content)
        return env, env.process()

    def test_what_the_processor_made_is_placed(self):
        env, job = self.tagging("clash", {"a.mp3": "another song"}, {"a.mp3": "song", "b.mp3": "b"})
        self.assertEqual(env.files(env.processed), {"a.mp3": "another song", "a (1).mp3": "songTAG", "b.mp3": "bTAG"})
        self.assertEqual(env.files(env.unprocessed), {})
        self.assertFalse((env.unprocessed / job.name).exists())

    def test_one_no_rule_names_stays_both_ways(self):
        env, job = self.tagging("clash *.flac", {"a.mp3": "another song"}, {"a.mp3": "song"})
        self.assertEqual(self.left(env, job), {"a.mp3": "song", ".clash/a.mp3": "songTAG"})

    def test_one_without_a_free_name_stays_both_ways(self):
        env, job = self.tagging("clash {name}", {"a.mp3": "another song"}, {"a.mp3": "song"})
        self.assertEqual(self.left(env, job), {"a.mp3": "song", ".clash/a.mp3": "songTAG"})
        p = env.db.passes.taken(job.id)[0]                                   # it's followed by the one as it arrived
        self.assertEqual(p.copy, identity(env.unprocessed / p.current_path))

    def test_one_the_processor_changed_before_you_used_it(self):
        env, job = self.tagging("none", {"a.mp3": "another song"}, {"a.mp3": "song"})
        self.restart(env, "clash")
        self.ask(env, "post", job)
        self.assertEqual(env.files(env.processed), {"a.mp3": "another song", "a (1).mp3": "songTAG"})
        self.assertFalse((env.unprocessed / job.name).exists())

    def test_reverted_it_comes_back_as_it_arrived(self):
        env, job = self.tagging("clash", {"a.mp3": "another song"}, {"a.mp3": "song"})
        self.ask(env, "revert", job)
        self.assertEqual(env.files(env.processed), {"a.mp3": "another song"})
        self.assertEqual(env.files(env.unprocessed)[f"{job.name}/a.mp3"], "song")

    def test_after_delete_the_finished_file_is_the_one_there_is(self):
        env, _ = self.tagging("delete; clash", {"a.mp3": "another song"}, {"a.mp3": "song"})
        self.assertEqual(env.files(env.watch), {})
        self.assertEqual(env.files(env.processed), {"a.mp3": "another song", "a (1).mp3": "songTAG"})

    def test_rules_that_can_t_be_used_change_nothing(self):
        env, job = self.clashing("clash {nmae}", {"a.mkv": "old"}, {"a.mkv": "new"})
        self.assertEqual(env.files(env.processed), {"a.mkv": "old"})
        self.assertIn(f"{job.name}/a.mkv", env.files(env.unprocessed))
        self.assertIn("no field {nmae}", env.log(job))


if __name__ == "__main__":
    unittest.main()
