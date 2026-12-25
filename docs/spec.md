# The spec

What a hopper is, and what a stack of them is, as data. hopper runs it,
hopper-yard draws and edits it, and hop compiles to it. All three go through one
library, `hopper/spec`, so each rule is written once and they can't come to
disagree.

This page is the ideas, and the library's structures in Python.
[A stack as JSON](stack.md) is the JSON, field by field.

- [What it describes](#what-it-describes)
- [One hopper, three ways](#one-hopper-three-ways)
- [The library](#the-library): [`contract`](#contract), [`settings`](#settings),
  [`folders`](#folders), [`rules`](#rules), [`move`](#move), [`graph`](#graph),
  [`old_graph`](#old_graph), [`resolved`](#resolved), [`design`](#design), [`manifest`](#manifest)
- [Using it](#using-it), and [changing it](#changing-it)

## What it describes

A **hopper** watches one folder, runs one processor over what arrives, and puts
the results in another folder. As data, it's:

| Part | Is |
|---|---|
| a name | what its jobs, workspace and data folder are called |
| four folders | the one it watches (input), where finished files go (output), where the rest go (unprocessed), and its scratch folder (workspace) |
| one processor | the code it runs over each job, and that code's arguments |
| steps | postprocessors, run in order after each job, each with its arguments |
| settings | hopper's own (how long to wait, how many files to take), and variables for the code it runs |

A **stack** is a name and its hoppers. That's all: nothing says how they're
connected. One hopper feeds another when the folder it fills is the one the other
watches, so the connections can always be worked out ([`graph`](#graph)), and never
disagree with what really happens.

How a hopper is started (its image, its data folder, its env file) isn't part of what
it is. It's carried along for whoever needs it, and hopper never reads it.

## One hopper, three ways

The same hopper can be written in three forms:

| Form | Used for |
|---|---|
| its environment, `HOPPER_*` variables | running it: what a container is given, and what a compose file holds |
| a `Hopper`, in Python | working on it inside a program |
| JSON | handing it from one program to another |

```
              contract.read                      resolved.write
environment  ───────────────▶  Hopper, Resolved  ───────────────▶  JSON
             ◀───────────────                    ◀───────────────
           contract.environment                  resolved.read
```

They say the same things in different words:

| | Environment | `Hopper` | JSON |
|---|---|---|---|
| something left out | not there | `None`, or not in `settings` | its default, written in |
| a folder beside the input | `sorted` | `sorted` | `/volume2/movies/sorted` |
| a time | text, in the unit its name says | the same text | a number, in seconds |
| a processor or a step | one line, quoted as in a shell | a `Command` | an object, its arguments a list |
| `copy`, `all`, `none` | as written | the word is kept, in `written` | `move`, and its arguments |

Here's one going through all three. From its environment:

```python
>>> from hopper.spec import contract, design, folders, graph, manifest, move, old_graph, resolved, settings
>>> movies = contract.read({
...     "HOPPER_NAME": "movies",
...     "HOPPER_INPUT": "/volume2/movies/_download",
...     "HOPPER_OUTPUT": "sorted",
...     "HOPPER_STALLED_MINUTES": "20",
...     "HOPPER_PROCESS": 'https://gitea.home.lan/hopper-processor/filebot.git@v1.3 TheMovieDB "{ny} {vf}"',
...     "HOPPER_POSTPROCESS": "cleanup *.nfo; notify",
...     "TZ": "America/New_York",
... })
```

In Python, with what was left out still left out:

```python
>>> movies.output, movies.unprocessed
('sorted', None)
>>> movies.process.name, movies.process.arguments
('filebot', ('TheMovieDB', '{ny} {vf}'))
>>> [step.label for step in movies.postprocess]
['cleanup *.nfo', 'notify']
>>> movies.settings
{'HOPPER_STALLED_MINUTES': '20', 'TZ': 'America/New_York'}
```

And as its part of the JSON, with everything written in:

```python
>>> item = resolved.item(movies)
>>> item["output"], item["unprocessed"]
('/volume2/movies/sorted', '/volume2/movies/_unprocessed')
>>> item["preprocess"]["stalled_seconds"], item["preprocess"]["quiet_seconds"]
(1200, 120)
>>> item["environment"]
{'TZ': 'America/New_York'}
```

## The library

Eight modules, each with one job. What can't be right raises
`contract.ContractError`, with a message that says what to write instead.

### `contract`

One hopper, read from its environment and written back.

| What | Gives |
|---|---|
| `contract.read(env)` | a `Hopper` from its variables. Pass only the ones that are the hopper's |
| `contract.environment(hopper)` | the variables again: what `read` would read back |
| `contract.read_process(text)`, `contract.read_postprocess(text)` | a `Command`, or a tuple of them, from the text of `HOPPER_PROCESS` or `HOPPER_POSTPROCESS` |
| `contract.name_problem(name)` | what's wrong with a hopper's name, or `None` |

#### `Hopper`

| Field | Type | Is |
|---|---|---|
| `name` | text | its name |
| `input` | text | the folder it watches |
| `output` | text or `None` | where finished files go. `None`: `processed`, beside the input |
| `unprocessed` | text or `None` | where what it couldn't place goes. `None`: `_unprocessed`, beside the input |
| `workspace` | text or `None` | its scratch folder. `None`: `.hopper/<name>`, beside the input |
| `process` | `Command` or `None` | its processor. `None`: `move`, every file placed as it arrived |
| `postprocess` | tuple of `Command` | its steps, in order |
| `settings` | dict of text | every other variable it's given, by name: hopper's settings (`HOPPER_MAX_FILES`) and the rest (`TZ`, `FILEBOT_LICENSE`), as the environment has them |
| `docker` | dict | `image`, `data`, `env_file`, and any key of its container's own: for whoever starts it. Not in its environment |

`None` means "hopper's default" and is kept apart from a value, so a program can tell
a setting somebody chose from one nobody did.

#### `Command`

A processor or a step: the code, and what it's given.

| Field | Type | Is |
|---|---|---|
| `source` | `Source` | where the code is from |
| `arguments` | tuple of text | what it's given, one item each |
| `written` | text | the first word as it was written, when that isn't the source's own: `copy`, `all`. Else empty |

It also has `name` (`filebot`), `label` (the whole command as a setting has it) and
`shown` (the same with the short name, for a person to read).

#### `Source`

| Field | Type | Is |
|---|---|---|
| `kind` | text | `standard` (hopper's own), `git` (a repository) or `path` (a folder) |
| `where` | text | hopper's word (`move`), the repository's address, or the folder's path |
| `ref` | text or `None` | a repository's tag, branch or commit. `None`: its default branch |

The kind is read from how the first word looks: a bare word, an address, or a path.

```python
>>> for first in ("notify", "https://gitea.home.lan/hopper-postprocessor/print.git@v1.0", "/volume1/scripts/print"):
...     found = contract.source(first)
...     print(found.kind, found.name, found.ref)
standard notify None
git print v1.0
path print None
```

### `settings`

hopper's own settings: one table, `settings.SETTINGS`, with a `Setting` for each.
hopper, the JSON and hop's `^base(--quiet 10m)` all come from it.

| What | Gives |
|---|---|
| `settings.read(given)` | the values these variables give, by field, each checked |
| `settings.problem(variable, value)` | what's wrong with one value, or `None` |
| `settings.of(place)` | the settings of one part of a hopper, in the JSON's order |
| `settings.DEFAULTS` | every default, by field |

#### `Setting`

| Field | Is |
|---|---|
| `variable` | its name in the environment: `HOPPER_STALLED_MINUTES` |
| `field` | its name in hopper's own code: `stalled_minutes` |
| `default` | its value when it isn't given: `30` |
| `read` | the function that turns its text into its value, or raises |
| `place` | the part of a hopper it belongs to: `preprocess`, `process`, `postprocess`, or `container` for where things are inside the container |
| `key` | its name in the JSON: `stalled_seconds` |
| `seconds` | how many seconds one of it is (`60`), when it's a time |
| `option` | its name in hop: `--stalled` |

```python
>>> [setting.key for setting in settings.of("process")]
['timeout_seconds', 'max_attempts']
>>> settings.read({"HOPPER_STALLED_MINUTES": "20"})
{'stalled_minutes': 20}
>>> settings.problem("HOPPER_STALLED_MINUTES", "soon")
"HOPPER_STALLED_MINUTES must be a whole number, not 'soon'"
```

### `folders`

Where a hopper's folders are. Paths are only text here: nothing looks them up.

| What | Gives |
|---|---|
| `folders.resolve(hopper)` | its four folders with every default filled in: a `Folders`, with `input`, `output`, `unprocessed` and `workspace` |
| `folders.base(input)` | the folder its relative ones are in |
| `folders.share(path)` | the share a path is in: `/volume2/movies` on a Synology, anywhere else its first folder, as a path can't say where a disk is mounted. `None` for one that begins with a variable |
| `folders.chain_folder(where, stack, taker)` | the folder between two hoppers, by the rule in [stack.md](stack.md#the-folders-between-hoppers). Without a taker, a splitter's output |
| `folders.chain(path)` | the other way: whose folder a path is, or `None` |

```python
>>> folders.resolve(movies).workspace
'/volume2/movies/.hopper/movies'
>>> between = folders.chain_folder("/volume2/movies", "media", "movies")
>>> between
'/volume2/movies/.hopperstack/media/movies'
>>> folders.chain(between)
('media', 'movies')
>>> folders.base(between)
'/volume2/movies'
```

### `rules`

Files chosen by globs, and the names a template gives them: the arguments of `move`, and
the globs of `delete` and `cleanup` ([what they mean](builtins.md#move-copy-rename)). Each
rule is a `Rule`: its `globs`, and the `destination` their files go to (`None`: not
written). Rules that can't be used raise `rules.RuleError`, which says why.

| What | Gives |
|---|---|
| `rules.split(tokens)` | the rules, in order, unchecked: they may still be being typed |
| `rules.parse(tokens, default)` | the rules, checked, each with its destination: `default` (`{parent}/{name}`) where none is written |
| `rules.match(path, glob)` | whether a glob names a file. `rules.matching(path, globs)`: the first that does |
| `rules.destination(template, path, mtime, started, number)` | where a template puts one file, as a path inside the output; `number` is what `{num}` or `{repeat}` is, 0 (nothing) unless you say |
| `rules.Numbered(template, path, mtime, started)` | for a template with one of those: the `folder` its numbered names are in, and `number_of(name)` |

```python
>>> from hopper.spec import rules
>>> [rule.destination for rule in rules.parse(["*.pdf", "books/{name}", "*.jpg"])]
['books/{name}', '{parent}/{name}']
>>> rules.matching("Album/CD1/a.JPG", ["*.mkv", "CD1/*.jpg"])
'CD1/*.jpg'
>>> rules.parse(["{parent}/{nmae}"])
Traceback (most recent call last):
hopper.spec.rules.RuleError: '{parent}/{nmae}': no field {nmae}; the fields are {parent} {name} {stem} {suffix} {date} {mtime} {choose} {num} {repeat}
```

### `move`

What the rules of hopper's own processor do, without running it.

| What | Gives |
|---|---|
| `move.rules(arguments)` | the arguments as rules (`rules.split`), each a `Rule`: its `globs` and its `destination` |
| `move.write(word, rules)` | the other way: the text of `HOPPER_PROCESS` |
| `move.branches(arguments)` | the folders at the top of the output that rules name outright |
| `move.reaches(arguments, folder)` | whether a rule can put a file in this folder. When a file's own name decides, it says yes |

```python
>>> split = contract.read_process("move *.pdf pdfs/{parent}/{name} *.epub epubs/{parent}/{name}")
>>> move.rules(split.arguments)[0]
Rule(globs=['*.pdf'], destination='pdfs/{parent}/{name}')
>>> move.branches(split.arguments)
['pdfs', 'epubs']
>>> move.reaches(split.arguments, "pdfs"), move.reaches(split.arguments, "comics")
(True, False)
```

### `graph`

A stack's hoppers and folders as a graph: to ask things of, to change, and to save. It's a
[networkx](https://networkx.org) `MultiDiGraph`, so everything networkx can do with a
graph can be done with it. It's the one module that needs networkx
(`pip install networkx`); hopper itself runs without.

Hoppers and folders are its nodes. A line always joins one of each:

```
folder ──▶ hopper                   the hopper watches it
hopper ──▶ folder   output          files go there
hopper ──▶ folder   unprocessed     and there the ones it couldn't place
```

```python
>>> rules = {"kind": "standard", "name": "move", "arguments": ["*.pdf", "pdfs/{name}", "*.epub", "epubs/{name}"]}
>>> designed = design.Design("media", (
...     {"name": "split", "input": "${M}/_download", "output": "${M}/.hopperstack/media", "process": rules},
...     {"name": "pdfs", "input": "${M}/.hopperstack/media/pdfs", "output": "${M}/sorted"},
...     {"name": "epubs", "input": "${M}/.hopperstack/media/epubs", "output": "${M}/sorted"},
... ), {"M": "/volume2/books"})
>>> found = graph.to_graph(designed)
>>> list(graph.feeds(found).edges())
[('split', 'pdfs'), ('split', 'epubs')]
>>> graph.filling(found, "/volume2/books/sorted")
['pdfs', 'epubs']
>>> graph.pipelines(found)
[['split', 'pdfs', 'epubs']]
>>> graph.to_design(found) == designed
True
```

| What | Gives |
|---|---|
| `graph.to_graph(design, values)` | the graph of a `Design`; `values` are an env file's |
| `graph.to_design(found)` | the `Design` a graph is: the same one, or as it was changed |
| `graph.write(found)` | the text of a [`.graph`](#a-graphs-file) |
| `graph.hopper_id(name)` | a hopper's node: `#pdfs`. A folder's is its path |
| `graph.hoppers(found)` | the hoppers' names |
| `graph.runs(found, name)` | what a hopper runs, as a `Command` |
| `graph.input_of(found, name)`, `graph.exit_of(found, name, exit)` | the folder a hopper watches, and the one that is its `output` or its `unprocessed` |
| `graph.watching(found, folder)`, `graph.filling(found, folder)`, `graph.setting_aside(found, folder)` | the hoppers that watch a folder, that put what they made in it, and that put there what they couldn't place |
| `graph.feeds(found)` | which hopper feeds which, as a networkx `DiGraph` of their names |
| `graph.circles(found)` | hoppers that feed each other in a ring, where a file could go round for ever |
| `graph.pipelines(found)` | the hoppers that have to do with one another, however far: a list of names for each set |

**A hopper's node** has its item from the `.stack` as `hopper`, without the three folders.
Those are its lines, so to change a hopper's output is to move a line.

**A folder's node** goes by its real path, with the variables filled in, so two ways of
writing one folder are one node. `written` is the path in the stack's words.

**A line** has:

| On a line | Is |
|---|---|
| `exit` | on a hopper's way out: `output` or `unprocessed` |
| `files` | on a splitter's line to a folder inside its output: the globs of the rules that put files there |
| `written` | how this hopper writes the folder, when it isn't how the node does (`sorted`, beside its input) |
| `default` | true when the hopper leaves this folder to hopper |

**A splitter's lines.** A hopper whose input is a folder inside another's output is fed by
that one. For `move` there has to be a rule that can put a file there. What another
processor does with its output can't be known, so it's taken to use any folder in it.

#### A graph's file

A `.graph` is for a person to look at, and for a program in another language that wants to
draw or follow a stack: every line is worked out in it, a splitter's too. This stack:

```json
{
  "format": 1,
  "stack": "books",
  "variables": {
    "BOOKS": "/volume2/books",
    "PROCESSORS": null
  },
  "hoppers": [
    {
      "name": "pdfs",
      "input": "${BOOKS}/.hopperstack/books/pdfs",
      "output": "${BOOKS}/sorted",
      "unprocessed": "${BOOKS}/_unsorted",
      "process": {
        "kind": "git",
        "location": "${PROCESSORS}/topdf.git@v1"
      }
    },
    {
      "name": "sort",
      "input": "${BOOKS}/_download",
      "output": "${BOOKS}/.hopperstack/books",
      "unprocessed": "${BOOKS}/_unsorted",
      "process": {
        "kind": "standard",
        "name": "move",
        "arguments": ["*.pdf", "pdfs/{name}", "*.epub", "epubs/{name}"]
      }
    }
  ]
}
```

is this `.graph`:

```json
{
  "directed": true,
  "multigraph": true,
  "graph": {
    "stack": "books",
    "variables": {"BOOKS": "/volume2/books", "PROCESSORS": null},
    "hoppers": [
      {"name": "pdfs", "process": {"kind": "git", "location": "${PROCESSORS}/topdf.git@v1"}},
      {"name": "sort", "process": {"kind": "standard", "name": "move", "arguments": ["*.pdf", "pdfs/{name}", "*.epub", "epubs/{name}"]}}
    ]
  },
  "nodes": [
    {"id": "#pdfs", "kind": "hopper"},
    {"id": "/volume2/books/.hopperstack/books/pdfs", "kind": "folder", "written": "${BOOKS}/.hopperstack/books/pdfs"},
    {"id": "/volume2/books/sorted", "kind": "folder", "written": "${BOOKS}/sorted"},
    {"id": "/volume2/books/_unsorted", "kind": "folder", "written": "${BOOKS}/_unsorted"},
    {"id": "#sort", "kind": "hopper"},
    {"id": "/volume2/books/_download", "kind": "folder", "written": "${BOOKS}/_download"},
    {"id": "/volume2/books/.hopperstack/books", "kind": "folder", "written": "${BOOKS}/.hopperstack/books"}
  ],
  "edges": [
    {"source": "#pdfs", "target": "/volume2/books/sorted", "exit": "output", "key": 0},
    {"source": "#pdfs", "target": "/volume2/books/_unsorted", "exit": "unprocessed", "key": 0},
    {"source": "/volume2/books/.hopperstack/books/pdfs", "target": "#pdfs", "key": 0},
    {"source": "#sort", "target": "/volume2/books/.hopperstack/books", "exit": "output", "key": 0},
    {"source": "#sort", "target": "/volume2/books/_unsorted", "exit": "unprocessed", "key": 0},
    {"source": "#sort", "target": "/volume2/books/.hopperstack/books/pdfs", "exit": "output", "files": ["*.pdf"], "key": 0},
    {"source": "/volume2/books/_download", "target": "#sort", "key": 0}
  ]
}
```

It's networkx's own form (`node_link_data`), with the hoppers in an array instead of
at their nodes. A folder goes by its real path, so it shows the values the env file gives for
folders, as a `.json` does. Everything else stays by name. Nothing reads one back: the
`.stack` says the same in fewer words.

### `old_graph`

What [`graph`](#graph) takes the place of. It stays while the web UI's lanes and hopper-yard's
board are drawn from it. Give `old_graph.Graph` a node for each hopper
(`old_graph.node(hopper)`), and ask it:

```python
>>> Hopper, box = contract.Hopper, folders.chain_folder("/volume2/books", "books")
>>> books = [
...     Hopper("split", "/volume2/books/_download", output=box, process=split),
...     Hopper("pdfs", box + "/pdfs", output="sorted"),
...     Hopper("epubs", box + "/epubs", output="sorted"),
... ]
>>> found = old_graph.Graph(old_graph.node(hopper) for hopper in books)
>>> [(edge.feeder, edge.taker) for edge in found.edges]
[('split', 'pdfs'), ('split', 'epubs')]
>>> [edge.feeder for edge in found.feeding("pdfs")]
['split']
>>> found.circles()
[]
>>> [lane.hoppers for lane in found.lanes()]
[['split', 'epubs', 'pdfs']]
```

| On a `Graph` | Gives |
|---|---|
| `edges` | every place one hopper feeds another |
| `folders` | every folder the stack uses, by path, and who does what with it |
| `fed_by(name)`, `feeding(name)` | the edges out of a hopper, and the ones into it |
| `circles()` | hoppers that feed each other in a ring, where a file could go round for ever |
| `lanes()` | the pipelines: hoppers joined however far, each set drawn on its own |

What it's made of:

- **`Node`**, a hopper as the graph sees it: `name`, `input`, `output`, `unprocessed`,
  every folder given, and `process`, what it runs.
- **`Edge`**: the `feeder`, the `taker`, and the `kind`: `output`, or `unprocessed` when
  the taker works on what the feeder set aside. `within` is the folder inside the
  feeder's output that the taker watches, empty when it's all of it.
- **`Folder`**: its `path`, the hoppers it's `watched_by`, `filled_by` and
  `set_aside_by`, the outputs it's `within`, and the watched folders it `holds`.
- **`Lane`**: its `hoppers` and `folders` in the order to draw them, the `depth` (column)
  of each, and the `lines` between them.

### `resolved`

A stack as [JSON](stack.md) with nothing left to fill in, both ways: what a `.json` file
holds, and what a hopper runs from.

| What | Gives |
|---|---|
| `resolved.write(stack)` | the JSON, the same text every time for the same stack |
| `resolved.read(text)` | a `Resolved` from JSON, checked field by field |
| `resolved.item(hopper)`, `resolved.hopper(item)` | one hopper as it is in the JSON's list, as a dict, and back |
| `resolved.digest(item)` | its sha256, all but the `docker` part: the same for two programs that mean the same hopper |
| `resolved.line(item)` | an item on one line, as a hopper's database keeps it |

#### `Resolved`

| Field | Type | Is |
|---|---|---|
| `name` | text | the stack's name |
| `hoppers` | tuple of `Hopper` | its hoppers |

```python
>>> text = resolved.write(resolved.Resolved("books", tuple(books)))
>>> back = resolved.read(text)
>>> back.name, [hopper.name for hopper in back.hoppers]
('books', ['epubs', 'pdfs', 'split'])
>>> resolved.write(back) == text
True
>>> resolved.read('{"format": 1, "stack": "books", "hoppers": [{"name": "pdfs"}]}')
Traceback (most recent call last):
    ...
hopper.spec.contract.ContractError: pdfs: input is needed
```

### `design`

A stack as somebody [designed it](stack.md#a-stack-as-its-designed): what a `.stack` file
holds. Here a hopper is its item, the very dict that's in the JSON, so it can say
`${BOOKS}`, leave a setting to hopper, or have no input yet.

| What | Gives |
|---|---|
| `design.read(text)` | a `Design` from a `.stack`'s text, or a `.json`'s, checked field by field |
| `design.write(stack)` | a `.stack`'s text, the same every time for the same stack |
| `design.resolve(stack, values)` | the `Resolved` it is with these values, an env file's: nothing left to fill in, and hoppers that can run |

#### `Design`

| Field | Type | Is |
|---|---|---|
| `name` | text | the stack's name |
| `hoppers` | tuple of dicts | its hoppers, each as it is in the JSON |
| `variables` | dict | each variable's name, and its default (`None`: the env file has to give it) |
| `unattached_folders` | tuple of text | folders no hopper uses yet |

```python
>>> epubs = {"name": "epubs", "input": "${BOOKS}/_download", "output": "sorted"}
>>> made = design.Design("books", (epubs,), {"BOOKS": "/volume2/books"})
>>> design.read(design.write(made)) == made
True
>>> [hopper.input for hopper in design.resolve(made, {}).hoppers]
['/volume2/books/_download']
>>> [hopper.input for hopper in design.resolve(made, {"BOOKS": "/volume3/b"}).hoppers]
['/volume3/b/_download']
```

### `manifest`

What a processor or a postprocessor says about itself, in the `hopper.toml` at the top
of its folder: what it's for, its arguments and options, whether it needs Docker. Every
part is optional. `manifest.read(text)` gives what it could use and a list of what's
wrong with the rest, and never refuses a file.

```python
>>> said, problems = manifest.read('about = "Renames movies"\ncolour = "red"')
>>> said["about"], problems
('Renames movies', ["hopper.toml has 'colour', which means nothing here"])
```

The fields are in the module's own docstring, with an example.

## Using it

The library needs only Python (3.13, as hopper does), and nothing else of hopper's: it
never touches the disk or Docker. hopper-yard has hopper's repository as a git
submodule and imports it from there:

```
git submodule add ../hopper.git external/hopper
PYTHONPATH=external/hopper python3 -c "from hopper.spec import resolved"
```

A program in another language needs only the JSON: [stack.md](stack.md) says all of it.

## Changing it

- **A new setting** is a row in `settings.SETTINGS`, and its place in the JSON comes with
  it (as `hash` did). Then it goes in [parameters](parameters.md) and [stack](stack.md).
- **A change to the JSON's form** raises `resolved.FORMAT`, when a file written before would be
  read wrongly. A reader refuses a format it wasn't written for, so an old program says so
  instead of guessing. A new optional field doesn't raise it: old files still mean what they
  did, and an old reader names the field it doesn't know.
- **These two pages are tested** (`tests/test_docs.py`): every field and default is
  checked against the code, and every example is run. A change to the spec that isn't
  written down here fails.
