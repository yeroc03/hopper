"""docs/stack.md and docs/spec.md, held to the code they describe: every field is
there with its default, every example runs, every name in them exists."""
import doctest
import importlib
import inspect
import json
import re
import unittest
from dataclasses import fields

import helpers

from hopper.spec import contract, design, folders, graph, move, old_graph, resolved, settings

DOCS = helpers.REPO / "docs"
MODULES = sorted(path.stem for path in (helpers.REPO / "hopper" / "spec").glob("*.py") if path.stem != "__init__")


def section(page, heading):
    """What's under a heading, up to the next one at its level or above."""
    text = (DOCS / page).read_text()
    found = re.search(rf"^(#+) {re.escape(heading)}\n", text, re.MULTILINE)
    if not found:
        raise AssertionError(f"docs/{page} has no heading {heading!r}")
    rest = re.sub(r"^```.*?^```$", lambda block: block[0].replace("\n#", "\n\0"), text[found.end():],
                  flags=re.MULTILINE | re.DOTALL)              # a # in an example isn't a heading
    return re.split(rf"^#{{1,{len(found[1])}}} ", rest, maxsplit=1, flags=re.MULTILINE)[0].replace("\0", "#")


def rows(page, heading):
    """The table right under a heading, not a smaller heading's: {the first cell's `word`: its cells}."""
    lines = re.split(r"^#+ ", section(page, heading), maxsplit=1, flags=re.MULTILINE)[0].splitlines()
    found = {}
    for line, following in zip(lines, [*lines[1:], ""]):
        if line.startswith("| `") and not following.startswith("|---"):
            cells = [cell.strip() for cell in line.strip("| ").split(" | ")]
            found[cells[0].strip("`")] = cells
    return found


def blocks(page, language):
    return re.findall(rf"^```{language}\n(.*?)^```$", (DOCS / page).read_text(), re.MULTILINE | re.DOTALL)


class StackPageTests(unittest.TestCase):
    """docs/stack.md: the JSON, field by field."""

    def test_every_field_has_its_row_in_order(self):
        limits = [setting.key for setting in settings.of(settings.PROCESS)]
        for heading, known in (("The stack", design.KEYS), ("A hopper", resolved.HOPPER_KEYS),
                               ("`docker`", resolved.DOCKER_KEYS),
                               ("`process` and `postprocess`", ("kind", "name", "location", "arguments", *limits))):
            self.assertEqual(list(rows("stack.md", heading)), list(known), heading)

    def test_every_setting_has_its_default_and_its_variable(self):
        for place, heading in ((settings.PREPROCESS, "`preprocess`"), (settings.PROCESS, "`process` and `postprocess`"),
                               (settings.POSTPROCESS, "`process` and `postprocess`")):
            table = rows("stack.md", heading)
            for setting in settings.of(place):
                row = " | ".join(table[setting.key])
                value = setting.default * (setting.seconds or 1) if isinstance(setting.default, int) else setting.default
                shown = json.dumps(sorted(value) if isinstance(value, tuple) else value)
                self.assertIn(f"`{shown}`", row, setting.variable)
                self.assertIn(f"`{setting.variable}`", row)
        self.assertEqual(list(rows("stack.md", "`preprocess`")), [s.key for s in settings.of(settings.PREPROCESS)])

    def test_every_choice_is_named(self):
        table = rows("stack.md", "`preprocess`")
        for key, choices in (("staging", settings.STAGING_MODES), ("first_scan", settings.FIRST_SCANS),
                             ("hash", settings.HASHES)):
            for choice in choices:
                self.assertIn(f'`"{choice}"`', " | ".join(table[key]))
        kinds = rows("stack.md", "The three kinds")
        self.assertEqual(list(kinds), [contract.STANDARD, contract.GIT, contract.PATH])
        for name in (contract.MOVE, *contract.BUILT_IN_STEPS, *contract.LIBRARY_STEPS):
            self.assertIn(f"`{name}`", " | ".join(kinds[contract.STANDARD]))

    def test_the_examples_are_stacks(self):
        whole = [block for block in blocks("stack.md", "json") if '"format"' in block]
        self.assertGreaterEqual(len(whole), 2)
        designed = [block for block in whole if '"variables"' in block]
        self.assertEqual([design.write(design.read(block)) for block in designed], designed)
        whole = [block for block in whole if block not in designed]
        for block in whole:
            resolved.read(block)
        full = [block for block in whole if '"preprocess"' in block]
        self.assertEqual([resolved.write(resolved.read(block)) for block in full], full)      # exactly as it's written

    def test_the_pieces_fit_in_a_hopper(self):
        pieces = [block for block in blocks("stack.md", "json") if '"format"' not in block]
        self.assertTrue(pieces)
        for piece in pieces:
            item = '{"name": "a", "input": "/v/in", %s}' % piece
            resolved.write(resolved.read('{"format": 1, "stack": "s", "hoppers": [%s]}' % item))

    def test_what_s_refused_is(self):
        table = section("stack.md", "What's refused")
        wrong = re.findall(r"^\| `(\".*?)` \| `(.*?)` \|$", table, re.MULTILINE)
        self.assertGreaterEqual(len(wrong), 6)
        for piece, why in wrong:
            variables, read = ('"variables": {"BOOKS": "/volume2/books"}, ', design.read) if "${" in piece else ("", resolved.read)
            item = '{"name": "movies", "input": "/v/in", %s}' % piece
            with self.assertRaises(contract.ContractError, msg=piece) as refused:
                read('{"format": 1, "stack": "s", %s"hoppers": [%s]}' % (variables, item))
            self.assertEqual(str(refused.exception), f"movies: {why}")


class SpecPageTests(unittest.TestCase):
    """docs/spec.md: the library."""

    def test_the_sessions_run(self):
        text = "\n".join(blocks("spec.md", "python"))
        test = doctest.DocTestParser().get_doctest(text, {}, "docs/spec.md", "docs/spec.md", 0)
        self.assertGreater(len(test.examples), 10)
        said = []
        result = doctest.DocTestRunner(verbose=False).run(test, out=said.append)
        self.assertEqual(result.failed, 0, "".join(said))

    def test_every_module_has_a_section(self):
        for name in MODULES:
            section("spec.md", f"`{name}`")

    def test_every_structure_has_its_fields(self):
        for kind in (contract.Hopper, contract.Command, contract.Source, resolved.Resolved, design.Design, settings.Setting):
            self.assertEqual(list(rows("spec.md", f"`{kind.__name__}`")), [f.name for f in fields(kind)], kind.__name__)
        for module, kinds in ((folders, (folders.Folders,)), (move, (move.Rule,)),
                              (old_graph, (old_graph.Node, old_graph.Edge, old_graph.Folder, old_graph.Lane))):
            text = section("spec.md", f"`{module.__name__.split('.')[-1]}`")
            for kind in kinds:
                self.assertIn(f"`{kind.__name__}`", text)
                for one in fields(kind):
                    self.assertIn(f"`{one.name}`", text, f"{kind.__name__}.{one.name}")

    def test_everything_a_graph_can_be_asked_is_there(self):
        text = section("spec.md", "`graph`")
        for name, made in vars(graph).items():
            if inspect.isfunction(made) and made.__module__ == graph.__name__ and not name.startswith("_"):
                self.assertIn(f"`graph.{name}(", text)

    def test_a_graph_s_file_is_what_its_design_gives(self):
        text = section("spec.md", "A graph's file")
        made, shown = re.findall(r"^```json\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)
        self.assertEqual(graph.write(graph.to_graph(design.read(made))), shown)

    def test_every_name_in_it_exists(self):
        named = re.findall(rf"`({'|'.join(MODULES)})\.(\w+)", (DOCS / "spec.md").read_text())
        self.assertGreater(len(named), 15)
        for module, name in named:
            if name not in ("py", "md"):
                self.assertTrue(hasattr(importlib.import_module(f"hopper.spec.{module}"), name), f"{module}.{name}")


class DesignTests(unittest.TestCase):
    def test_every_table_is_in_the_design(self):
        schema = (helpers.REPO / "hopper" / "schema.sql").read_text()
        self.assertEqual(sorted(rows("design.md", "What the database keeps")),
                         sorted(re.findall(r"^CREATE TABLE (\w+)", schema, re.MULTILINE)))


class LinkTests(unittest.TestCase):
    def test_links_between_the_docs_lead_somewhere(self):
        def anchors(path):
            headings = re.findall(r"^#+ (.*)$", path.read_text(), re.MULTILINE)
            made = {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}
            return made | set(re.findall(r'<a id="([^"]+)">', path.read_text()))
        for page in (helpers.REPO / "README.md", *sorted(DOCS.glob("*.md"))):
            for target in re.findall(r"\]\((?!https?:)([^)\s]+)\)", page.read_text()):
                file, _, anchor = target.partition("#")
                path = page.parent / file if file else page
                self.assertTrue(path.exists(), f"{page.name}: {target}")
                if anchor:
                    self.assertIn(anchor, anchors(path), f"{page.name}: {target}")


if __name__ == "__main__":
    unittest.main()
