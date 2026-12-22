"""The group (lanes, trails, problems) and the web UI's server."""
import ast
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unittest
from pathlib import Path
import urllib.request

from helpers import REPO, Env, temp_root

from hopper import fsops, inbox
from hopper.db import SCHEMA_VERSION
from hopper_stack import cli as web_cli
from hopper_stack import group, server


def series(test):
    """encode -> tv, as in test_hoppers_in_series, with both data folders in one group."""
    encode = Env(test, name="encode", process="copy", postprocess="delete")
    chain = encode.share / ".hopper" / "encoded"
    encode.env["HOPPER_OUTPUT"] = str(chain)
    tv = Env(test, name="tv", process="move {name}", postprocess="delete")
    tv.env.update({"HOPPER_INPUT": str(chain), "HOPPER_OUTPUT": str(encode.share / "sorted"),
                   "HOPPER_UNPROCESSED": str(encode.unprocessed),
                   "HOPPER_WORKSPACE": str(encode.share / ".hopper" / "tv")})
    chain.mkdir(parents=True)
    root = temp_root()
    test.addCleanup(fsops.remove_tree, root)
    for env in (encode, tv):
        (root / env.name).mkdir()
        env.env["HOPPER_DATA_DIR"] = str(root / env.name / "data")
        env.data = root / env.name / "data"
        env.start()
        env.tick()
    encode.drop("Show/S01/e1.mkv", "e1")
    deadline = time.monotonic() + 20
    while not (encode.share / "sorted" / "e1.mkv").exists() or tv.db.jobs.active():
        test.assertLess(time.monotonic(), deadline, encode.history_text() + tv.history_text())
        for env in (encode, tv):
            env.tick()
            env.advance(20)
        time.sleep(0.02)
    return root, encode, tv


def odd(env):
    """A processor that places what's called keep, and says why it left the rest."""
    env.script("process", "process", r'''cd "$1"
for f in $(find . -type f | sed 's|^\./||'); do
  case $f in *keep*) mkdir -p "$2/$(dirname "$f")"; mv "$f" "$2/$f";;
             *) printf '%s\tno match (%s)\n' "$f" "$HOPPER_JOB" >>../.reasons;; esac
done''')


class GroupTests(unittest.TestCase):
    def test_a_fallback_has_a_reason_from_each(self):
        """tv sets aside what it can't match, anime tries it, and neither could."""
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        tv, anime = Env(self, name="tv", unprocessed="_retry"), Env(self, name="anime", postprocess="delete")
        anime.watch = tv.share / "_retry"
        anime.watch.mkdir()
        anime.env.update({"HOPPER_INPUT": str(anime.watch), "HOPPER_UNPROCESSED": "_unsorted"})
        for env in (tv, anime):
            env.env["HOPPER_DATA_DIR"] = str(root / env.name / "data")
            env.data = root / env.name / "data"
            odd(env)
            env.start()
            env.tick()
        tv.drop("Show/e1.mkv", "one")
        job = tv.process()
        anime.process()
        tv.advance(400)
        tv.tick()                                                   # tv notices it has gone
        g = group.load(root)
        steps = group.follow(g, "tv", job.name, "Show/e1.mkv")
        self.assertEqual([(s["hopper"], s["outcome"], s["why"]) for s in steps],
                         [("tv", "cleared", "processor: no match (tv-0001)"),
                          ("anime", "unprocessed", "processor: no match (anime-0001)")])
        back = group.follow(g, "anime", steps[1]["job"], steps[1]["path"])
        self.assertEqual([s["hopper"] for s in back], ["tv", "anime"])


    def test_lanes_and_trails_from_the_folders_alone(self):
        root, encode, tv = series(self)
        g = group.load(root)
        self.assertEqual(sorted(g.members), ["encode", "tv"])
        self.assertEqual(g.problems, [])
        lanes = group.lanes(g)
        self.assertEqual(len(lanes), 1)                          # one pipeline
        depth = {n["id"]: n["depth"] for n in lanes[0]["nodes"]}
        self.assertEqual(depth["hopper:encode"], 1)
        self.assertEqual(depth["hopper:tv"], 3)
        roles = {n.get("label"): n["role"] for n in lanes[0]["nodes"] if n["type"] == "folder"}
        self.assertEqual(sorted(roles.values()), ["handoff", "library", "source"])
        self.assertEqual(lanes[0]["name"], roles and [k for k, v in roles.items()
                                                      if v == "library"][0])

        tv_job = tv.db.jobs.recent(kind="job", limit=1)[0]
        with g.get("tv").open() as h:
            from hopper import view
            data = view.job(h, tv_job.name)
        t = group.trail(g, g.get("tv"), data)
        came = t["files"]["Show/S01/e1.mkv"]["from"]
        self.assertEqual([(c["hopper"], c["job"]) for c in came], [("encode", "encode-0001")])
        with g.get("encode").open() as h:
            up = view.job(h, "encode-0001")
        went = group.trail(g, g.get("encode"), up)["files"]["Show/S01/e1.mkv"]["to"]
        self.assertEqual([(w["hopper"], w["job"], w["outcome"]) for w in went],
                         [("tv", tv_job.name, "processed")])

        steps = group.follow(g, "tv", tv_job.name, "Show/S01/e1.mkv")
        self.assertEqual([(s["hopper"], s["job"]) for s in steps],
                         [("encode", "encode-0001"), ("tv", tv_job.name)])
        self.assertEqual(steps[-1]["final_path"], "e1.mkv")
        self.assertEqual(group.follow(g, "encode", "encode-0001", "Show/S01/e1.mkv"), steps)

        events = group.activity(g, limit=200)["events"]
        self.assertEqual({e["hopper"] for e in events}, {"encode", "tv"})

    def test_parallel_hoppers_are_lanes_side_by_side(self):
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        for name in ("movies", "tv"):
            env = Env(self, name=name, process="copy")
            env.env["HOPPER_DATA_DIR"] = str(root / name / "data")
            env.start()
        g = group.load(root)
        self.assertEqual([lane["hoppers"] for lane in group.lanes(g)], [["movies"], ["tv"]])

    def test_a_splitter_feeds_the_hoppers_its_rules_name_and_no_other(self):
        """The folders between a stack's hoppers sit side by side in .hopperstack/<stack>, which
        is the splitter's output: take's is inside it too, and split never fills it."""
        g = hoppers_of(self, {
            "split": ("_download", ".hopperstack/media", "move *.pdf pdfs/{parent}/{name} *.jpg pics/{name}", None),
            "pdfs": (".hopperstack/media/pdfs", "books", "move", None),
            "pics": (".hopperstack/media/pics", "photos", "move", None),
            "take": ("_new", ".hopperstack/media/audio", "move", None),
            "audio": (".hopperstack/media/audio", "music", "move", None)})
        self.assertEqual([lane["hoppers"] for lane in group.lanes(g)], [["take", "audio"], ["split", "pdfs", "pics"]])
        self.assertEqual([d.name for d, _q in group.downstream(g, g.get("split"))], ["pdfs", "pics"])
        self.assertEqual([(u.name, q) for u, q in group.upstream(g, g.get("pics"))], [("split", "pics")])
        self.assertEqual(g.problems, [])

    def test_a_hopper_fed_by_what_another_sets_aside_is_in_its_lane(self):
        g = hoppers_of(self, {"tv": ("_download", "sorted", "move", ".hopperstack/tv/anime"),
                              "anime": (".hopperstack/tv/anime", "sorted", "move", "_unsorted")})
        lane, = group.lanes(g)
        self.assertEqual(lane["hoppers"], ["tv", "anime"])
        aside = [e for e in lane["edges"] if e["kind"] == "aside"]
        self.assertEqual([(e["from"], e["to"].rsplit("/", 1)[1]) for e in aside], [("hopper:tv", "anime")])
        pipe = next(n for n in lane["nodes"] if n["id"] == aside[0]["to"])
        self.assertEqual((pipe["role"], pipe["hidden"]), ("handoff", True))

    def test_problems_two_names_a_circle_an_old_database(self):
        root = temp_root()
        self.addCleanup(fsops.remove_tree, root)
        a, b = Env(self, name="a", process="copy"), Env(self, name="b", process="copy")
        b.env["HOPPER_INPUT"] = str(a.processed)                       # a feeds b ...
        b.env["HOPPER_OUTPUT"] = str(a.watch)                          # ... and b feeds a
        b.env["HOPPER_UNPROCESSED"] = str(a.unprocessed)
        twin = Env(self, name="a", process="copy")
        for env, folder in ((a, "a"), (b, "b"), (twin, "z-a")):
            env.env["HOPPER_DATA_DIR"] = str(root / folder / "data")
            env.start()
        a.db.kv.set("schema_version", "3")                             # a's says what it did in 0.12
        a.db.kv.set("config", json.dumps({"version": "0.12.1", "config": {
            "name": "a", "input_dir": str(a.watch), "output_dir": str(a.processed),
            "unprocessed_dir": str(a.unprocessed), "process": "copy", "postprocess": []}}))
        g = group.load(root)
        kinds = sorted(p["kind"] for p in g.problems)
        self.assertEqual(kinds, ["circle", "duplicate", "old"])
        circle = next(p for p in g.problems if p["kind"] == "circle")
        self.assertEqual(circle["hoppers"], ["a", "b"])
        self.assertEqual(sorted(g.members), ["a", "b"])                # the twin is left out
        lanes = group.lanes(g)                                         # still drawn
        self.assertEqual(len(lanes), 1)
        old = group.board(g)["hoppers"]["a"]                           # but nothing else of it is read
        self.assertTrue(old["older"])
        self.assertIn("restart it", old["error"])
        with self.assertRaises(group.OlderError):
            g.get("a").open()


    def test_a_hopper_newer_than_the_ui_is_drawn_and_not_read(self):
        root, encode, tv = series(self)
        tv.db.kv.set("schema_version", str(SCHEMA_VERSION + 1))
        g = group.load(root)
        self.assertEqual([p["kind"] for p in g.problems], ["new"])
        self.assertTrue(g.get("tv").newer)
        self.assertEqual(group.lanes(g)[0]["hoppers"], ["encode", "tv"])    # still drawn
        b = group.board(g)
        self.assertTrue(b["hoppers"]["tv"]["newer"])
        self.assertNotIn("status", b["hoppers"]["tv"])
        self.assertEqual({e["hopper"] for e in b["recent"]}, {"encode"})
        with self.assertRaises(group.NewerError):
            g.get("tv").open()
        job = view_job(encode, "encode-0001")
        self.assertEqual(group.trail(g, g.get("encode"), job)["files"]["Show/S01/e1.mkv"]["to"],
                         [])                                                 # not followed


def hoppers_of(test, given):
    """A group of hoppers in one share, started: name -> (input, output, process, unprocessed)."""
    root = temp_root()
    test.addCleanup(fsops.remove_tree, root)
    share = temp_root()
    test.addCleanup(fsops.remove_tree, share)
    for name, (watched, output, process, unprocessed) in given.items():
        (share / watched).mkdir(parents=True, exist_ok=True)
        env = Env(test, name=name, process=process)
        env.env.update({"HOPPER_INPUT": str(share / watched), "HOPPER_OUTPUT": output,
                        "HOPPER_DATA_DIR": str(root / name / "data")})
        if unprocessed:
            env.env["HOPPER_UNPROCESSED"] = unprocessed
        env.start()
    return group.load(root)


def view_job(env, name):
    from hopper import view
    with view.Hopper(env.data) as h:
        return view.job(h, name)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.root, self.encode, self.tv = series(self)
        self.app = server.App(self.root, wait_seconds=0)

    def get(self, path):
        r = self.app.handle("GET", path, {})
        return r.status, json.loads(r.body) if r.type == "application/json" else r.body

    def post(self, path, body, headers=None):
        r = self.app.handle("POST", path, headers if headers is not None else {"x-hopper": "web"},
                            json.dumps(body).encode() if not isinstance(body, bytes) else body)
        return r.status, json.loads(r.body)

    def test_reading(self):
        status, board = self.get("/api/board")
        self.assertEqual(status, 200)
        self.assertEqual(sorted(board["hoppers"]), ["encode", "tv"])
        self.assertEqual(board["lanes"][0]["hoppers"], ["encode", "tv"])
        self.assertFalse(board["read_only"])
        self.assertTrue(board["recent"])
        status, h = self.get("/api/hoppers/tv")
        self.assertEqual((status, h["upstream"], h["downstream"]), (200, ["encode"], []))
        status, j = self.get("/api/hoppers/tv/jobs/tv-0001")
        self.assertEqual(status, 200)
        self.assertEqual(j["trail"]["files"]["Show/S01/e1.mkv"]["from"][0]["job"], "encode-0001")
        status, j = self.get("/api/hoppers/tv/jobs/1/log?tail=5")
        self.assertEqual(status, 200)
        status, f = self.get("/api/hoppers/tv/follow?job=tv-0001&path=Show%2FS01%2Fe1.mkv")
        self.assertEqual([s["hopper"] for s in f["steps"]], ["encode", "tv"])
        self.assertEqual(self.get("/api/activity?hopper=tv")[0], 200)
        self.assertEqual(self.get("/api/hoppers/tv/jobs?kind=dry")[1]["jobs"], [])
        self.assertEqual(self.get("/api/hoppers/tv/history?limit=2")[0], 200)

    def joined(self, name, **kw):
        """Another hopper in this group (a stream of its own)."""
        env = Env(self, name=name, **kw)
        (self.root / name).mkdir()
        env.env["HOPPER_DATA_DIR"] = str(self.root / name / "data")
        env.data = self.root / name / "data"
        env.start()
        env.tick()
        return env

    def test_the_title_is_the_group_s_folder(self):
        status, s = self.get("/api/summary")
        self.assertEqual((status, s["title"]), (200, f"hopper ({self.root.name})"))
        self.assertEqual(s["hoppers"], ["encode", "tv"])
        self.assertEqual(s["unprocessed"], {"files": 0, "hoppers": 0})
        self.assertEqual(self.get("/api/board")[1]["title"], s["title"])
        self.assertEqual(server.App(Path("/hoppers")).title, "hopper")   # the image's default
        self.assertEqual(server.App(Path("/volume1/docker/hopper/media")).title, "hopper (media)")

    def test_a_link_to_the_group_s_stack_in_hopper_yard(self):
        self.assertIsNone(self.get("/api/summary")[1]["yard"])           # no YARD_URL: no link
        media = server.App(Path("/volume1/docker/hopper/media"), yard="http://yard.home.lan/")
        self.assertEqual(media.yard, "http://yard.home.lan/#media")      # the stack is the group's folder
        self.assertEqual(server.App(Path("/hoppers"), yard="https://yard.lan").yard, "https://yard.lan/")
        for wrong in ("javascript:alert(1)", "yard.home.lan", "ftp://yard", " "):
            self.assertIsNone(server.App(self.root, yard=wrong).yard, wrong)

    def test_unprocessed_lists_every_waiting_file_with_its_path(self):
        music = self.joined("music", process="none", postprocess="none")
        music.drop("Album/01.flac", "1")
        music.drop("Album/02.flac", "2")
        job = music.process()
        status, s = self.get("/api/summary")
        self.assertEqual(s["unprocessed"], {"files": 2, "hoppers": 1})
        status, u = self.get("/api/unprocessed")
        self.assertEqual([h["name"] for h in u["hoppers"]], ["encode", "music", "tv"])
        mine = next(h for h in u["hoppers"] if h["name"] == "music")
        self.assertEqual(mine["leftovers"], {"files": 2, "jobs": 1})
        self.assertEqual([j["name"] for j in mine["jobs"]], [job.name])
        files = mine["jobs"][0]["files"]
        self.assertEqual([f["path"] for f in files], ["Album/01.flac", "Album/02.flac"])
        self.assertEqual(files[0]["location"],
                         str(music.unprocessed / "music-0001" / "Album/01.flac"))
        self.assertTrue(Path(files[0]["location"]).is_file())
        status, only = self.get("/api/unprocessed?hopper=music")
        self.assertEqual([h["name"] for h in only["hoppers"]], ["music"])
        self.assertEqual(self.get("/api/unprocessed?hopper=nobody")[0], 404)

    def test_health_reads_no_database(self):
        status, h = self.get("/api/health")
        self.assertEqual((status, h["ok"], h["schema"]), (200, True, SCHEMA_VERSION))
        missing = server.App(self.root / "nope", wait_seconds=0)
        r = missing.handle("GET", "/api/health", {})
        self.assertEqual(r.status, 503)
        self.assertIn("isn't a folder", json.loads(r.body)["error"])

    def test_a_newer_hopper_is_answered_409_with_the_reason(self):
        self.tv.db.kv.set("schema_version", str(SCHEMA_VERSION + 1))
        status, body = self.get("/api/hoppers/tv")
        self.assertEqual(status, 409)
        self.assertIn("update the web UI", body["error"])
        status, body = self.post("/api/hoppers/tv/requests", {"action": "pause"})
        self.assertEqual(status, 409)
        self.assertFalse(list((self.tv.data / "requests").glob("*.json")))   # nothing asked
        self.assertEqual(self.get("/api/hoppers/encode")[0], 200)            # the rest reads
        self.assertEqual(self.get("/api/board")[0], 200)

    def test_not_found(self):
        self.assertEqual(self.get("/api/hoppers/nope")[0], 404)
        self.assertEqual(self.get("/api/hoppers/tv/jobs/tv-0099")[0], 404)
        self.assertEqual(self.get("/api/nothing")[0], 404)
        self.assertEqual(self.get("/api/hoppers/tv/follow")[0], 400)
        self.assertEqual(self.app.handle("POST", "/api/board", {}).status, 405)

    def test_the_page_and_nothing_else(self):
        r = self.app.handle("GET", "/", {})
        self.assertEqual((r.status, r.type), (200, "text/html; charset=utf-8"))
        self.assertIn(b"app.js", r.body)
        r = self.app.handle("GET", "/fonts/barlow-latin-400-normal.woff2", {})
        self.assertEqual((r.status, r.type), (200, "font/woff2"))
        for bad in ("/../hopper.db", "/fonts/../app.js", "/.hidden.js", "/server.py",
                    "/%2e%2e/schema.sql", "/static/app.js"):
            self.assertEqual(self.app.handle("GET", bad, {}).status, 404, bad)

    def test_asking(self):
        folder = self.tv.data / "requests"
        status, answer = self.post("/api/hoppers/tv/requests", {"action": "revert", "job": "1",
                                                                "check": True})
        self.assertEqual(status, 202)                     # no manager ticking: pending
        rid = answer["id"]
        request = json.loads((folder / f"{rid}.json").read_text())
        self.assertEqual((request["action"], request["by"], request["v"]),
                         ("revert", "web", inbox.VERSION))
        self.assertEqual(self.get(f"/api/hoppers/tv/requests/{rid}")[0], 202)
        self.tv.tick()
        status, answer = self.get(f"/api/hoppers/tv/requests/{rid}")
        self.assertEqual(status, 200)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["plan"][0]["library"], "e1.mkv")
        self.assertEqual(self.get("/api/hoppers/tv/requests/../../x")[0], 404)

    def test_asking_is_guarded(self):
        self.assertEqual(self.post("/api/hoppers/tv/requests", {"action": "pause"}, {})[0], 403)
        self.assertEqual(self.post("/api/hoppers/tv/requests", b"{nope")[0], 400)
        self.assertEqual(self.post("/api/hoppers/tv/requests", [1])[0], 400)
        status, answer = self.post("/api/hoppers/tv/requests", {"action": "explode"})
        self.assertEqual(status, 400)
        self.assertIn("unknown action", answer["error"])
        status, _ = self.post("/api/hoppers/tv/requests", {"action": "pause", "by": "someone",
                                                           "id": "../../x", "v": 99})
        self.assertEqual(status, 202)                     # by, id and v are the server's own
        ro = server.App(self.root, read_only=True, wait_seconds=0)
        self.assertEqual(ro.handle("POST", "/api/hoppers/tv/requests", {"x-hopper": "web"},
                                   b'{"action": "pause"}').status, 403)
        self.assertTrue(json.loads(ro.handle("GET", "/api/board", {}).body)["read_only"])

    def test_over_http(self):
        srv, app = server.make_server(self.root, "127.0.0.1", 0)
        app.wait_seconds = 0                              # no manager here to answer
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        port = srv.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/board", timeout=5) as r:
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            self.assertEqual(sorted(json.loads(r.read())["hoppers"]), ["encode", "tv"])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            self.assertEqual(r.headers["X-Frame-Options"], "DENY")
            policy = r.headers["Content-Security-Policy"]
            self.assertIn("script-src 'self';", policy)
            self.assertIn("frame-ancestors 'none'", policy)
        self.assertEqual(web_cli.main(["--health", "--port", str(port)]), 0)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/hoppers/tv/requests",
                                     data=b'{"action": "pause"}', method="POST",
                                     headers={"X-Hopper": "web", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 202)


class CommandTests(unittest.TestCase):
    """hopper-web, the web UI image's command."""

    def test_hopper_yard_s_address_from_yard_url(self):
        saved = os.environ.get("YARD_URL")
        os.environ["YARD_URL"] = "http://yard.home.lan"
        try:
            self.assertEqual(web_cli.build_parser().parse_args([]).yard, "http://yard.home.lan")
            self.assertEqual(web_cli.build_parser().parse_args(["--yard", "http://x"]).yard, "http://x")
        finally:
            os.environ.pop("YARD_URL")
            if saved is not None:
                os.environ["YARD_URL"] = saved

    def test_health_says_so_when_nothing_answers(self):
        import socket
        with socket.socket() as s:                        # a port nothing listens on
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(web_cli.main(["--health", "--port", str(port)]), 1)
        self.assertIn("isn't answering", err.getvalue())

    @unittest.skipUnless(os.getuid() == 0, "needs root")
    def test_it_won_t_serve_as_root_without_puid(self):
        saved = os.environ.pop("PUID", None)
        self.addCleanup(lambda: saved is None or os.environ.__setitem__("PUID", saved))
        self.assertIn("won't serve as root", web_cli.become_user())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(web_cli.main(["--root", "/nonexistent"]), 2)
        self.assertIn("PUID", err.getvalue())


class BoundaryTests(unittest.TestCase):
    def test_the_web_ui_reads_through_view_and_asks_through_inbox(self):
        """Rule 4: the web UI (and the group it reads) never opens the database for writing,
        nor touches files, Docker or the manager's parts. Of hopper it uses only these: its
        spec, view, inbox, and user, with which its command only becomes PUID:PGID before it
        serves."""
        for path in sorted((REPO / "hopper_stack").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    used = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    used = [f"{node.module}.{alias.name}" if node.module == "hopper" else node.module
                            for alias in node.names]
                else:
                    continue
                for name in used:
                    if name.split(".")[0] == "hopper":
                        self.assertTrue(name.startswith("hopper.spec") or name.split(".")[:2] in (
                            ["hopper", "view"], ["hopper", "inbox"], ["hopper", "user"]), f"{path.name}: {name}")
        uses = set(re.findall(r"\buser\.(\w+)", (REPO / "hopper_stack" / "cli.py").read_text()))
        self.assertEqual(uses, {"wanted", "become", "UserError"})

    def test_the_hopper_command_has_one_shape(self):
        from hopper import cli
        self.assertNotIn("web", cli.build_parser()._subparsers._group_actions[0].choices)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_s_scripts_parse(self):
        for name in ("shapes.js", "app.js"):
            script = REPO / "hopper_stack" / "static" / name
            result = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, f"{name}: {result.stderr}")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_board_draws_what_each_hopper_is_doing(self):
        """shapes.js under node: a lane of two hoppers, one settling and one running, drawn
        both ways: the loops on the right shapes, the bands where their steps act."""
        def folder(path, depth, role):
            return {"id": "folder:" + path, "type": "folder", "path": path, "label": path,
                    "hidden": False, "depth": depth, "role": role}
        lane = {"id": "lane:filter", "name": "tv/sorted",
                "nodes": [folder("/volume2/tv/_download", 0, "source"),
                          {"id": "hopper:filter", "type": "hopper", "name": "filter", "depth": 1},
                          folder("/volume2/tv/pass", 2, "handoff"),
                          {"id": "hopper:tv", "type": "hopper", "name": "tv", "depth": 3},
                          folder("/volume2/tv/sorted", 4, "library")],
                "edges": [{"from": "folder:/volume2/tv/_download", "to": "hopper:filter", "kind": "in"},
                          {"from": "hopper:filter", "to": "folder:/volume2/tv/pass", "kind": "out"},
                          {"from": "folder:/volume2/tv/pass", "to": "hopper:tv", "kind": "in"},
                          {"from": "hopper:tv", "to": "folder:/volume2/tv/sorted", "kind": "out"}]}
        up = {"up": True}
        hoppers = {
            "filter": {"name": "filter", "heartbeat": up, "status": "settling", "waiting": 5,
                       "process": {"label": "move *.mkv", "name": "move", "kind": "hopper"},
                       "postprocess": [],
                       "folders": {"input": "/volume2/tv/_download", "output": "/volume2/tv/pass",
                                   "unprocessed": "/volume2/tv/_unprocessed"},
                       "leftovers": {"files": 0}, "active_job": None, "last_job": None},
            "tv": {"name": "tv", "heartbeat": up, "status": "running", "waiting": 0,
                   "process": {"label": "filebot TheTVDB", "name": "filebot", "kind": "git"},
                   "postprocess": [{"name": "delete"}, {"name": "cleanup"}, {"name": "notify"}],
                   "folders": {"input": "/volume2/tv/pass", "output": "/volume2/tv/sorted",
                               "unprocessed": "/volume2/tv/_unsorted"},
                   "leftovers": {"files": 2},
                   "active_job": {"name": "tv-0021", "state": "staging"},
                   "last_job": {"name": "tv-0020", "counts": {"processed": 3}, "finished_at": "x"}}}
        rows = {node["id"]: 0 for node in lane["nodes"]}
        script = (REPO / "hopper_stack" / "static" / "shapes.js").read_text()
        program = script + f"""
            const lane = {json.dumps(lane)}, hoppers = {json.dumps(hoppers)}, rows = {json.dumps(rows)};
            console.log(JSON.stringify([Board.lane(lane, hoppers, rows),
                                        Board.lane(lane, hoppers, rows, {{vertical: true}})]));"""
        result = subprocess.run(["node", "-e", program], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        across, down = json.loads(result.stdout)
        for svg in (across, down):
            self.assertIn('class="b-fluid arrive"', svg)        # filter settles: _download fills
            self.assertEqual(svg.count("b-fluid"), 2)            # tv stages: the hand-off drains
            self.assertIn(">filebot</text>", svg)                # tv's sleeve, by its repository
            self.assertIn('fill="#3a8a4f"', svg)                 # green: it doesn't consume
            self.assertNotIn(">move</text>", svg)                # hopper's own move: a bare shaft
            self.assertEqual(svg.count('fill="#c53030"'), 2)     # delete's ring and cleanup's
            self.assertIn('fill="#f4f6f8"', svg)                 # notify, white
            self.assertIn("tv/_unsorted", svg)                   # the unprocessed folders, drawn
            self.assertIn("2 left", svg)
            self.assertIn("+3 · tv-0020", svg)
            self.assertIn('href="#/unprocessed?hopper=tv"', svg)
        self.assertIn("ebb-h", across)
        self.assertIn("ebb-v", down)
        self.assertIn('matrix(0 1 1 0 0 0)', down)
        hoppers["tv"]["process"]["consumes"] = True            # its inputs become something new
        result = subprocess.run(["node", "-e", script + f"""
            console.log(Board.lane({json.dumps(lane)}, {json.dumps(hoppers)}, {json.dumps(rows)}));"""],
                                capture_output=True, text=True)
        self.assertEqual(result.stdout.count('fill="#c53030"'), 3)   # the sleeve red too
        self.assertNotIn('fill="#3a8a4f"', result.stdout)


if __name__ == "__main__":
    unittest.main()
