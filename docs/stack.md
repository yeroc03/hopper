# A stack as JSON

A stack is hoppers that belong together: one compose file, one web UI. This is
the form one program hands it to another in: hop, hopper-yard, or a script of
your own. It isn't how you'd usually write one (that's a `.hop` or a compose
file). A hopper can also be run from one: put it at `/config/config.json`
([a file instead of variables](parameters.md#a-file-instead-of-variables)).

This page is the JSON, field by field. [The spec](spec.md) is the ideas behind it,
and the same thing in Python.

- [Its shape](#its-shape)
- [The smallest one](#the-smallest-one), and [one written in full](#one-written-in-full)
- [The fields](#the-fields)
- [What's refused](#whats-refused)
- [How it's written](#how-its-written)
- [The folders between hoppers](#the-folders-between-hoppers), and [how they join](#how-they-join)

## Its shape

```
{
  "format": 1,               the version of this form
  "stack": "movies",         the stack's name
  "hoppers": [               an object for each hopper
    {
      "name"                 who it is
      "input"                the folder it watches
      "output"               where finished files go
      "unprocessed"          where the ones it couldn't place go
      "workspace"            its scratch folder (only when it's somewhere unusual)
      "preprocess"  {...}    how it takes work in: when files are ready, how many make a job
      "process"     {...}    the one processor it runs
      "postprocess" [...]    the steps after it, in order
      "environment" {...}    variables for the code it runs
      "docker"      {...}    for whoever starts its container
    }
  ]
}
```

Nothing in it says which hopper feeds which. That's worked out from the folders
([how they join](#how-they-join)).

## The smallest one

A hopper needs a name and a folder to watch. Everything else has a default:

```json
{
  "format": 1,
  "stack": "movies",
  "hoppers": [
    {"name": "take", "input": "/volume2/movies/_download"}
  ]
}
```

That's a hopper that places every file from `_download` in
`/volume2/movies/processed`, as it arrived.

## One written in full

A program writes every default in. These are two hoppers: `take` moves what
arrives in `_download` to `movies`, which names it with FileBot. The hoppers are in
the order of their names, not of the work.

```json
{
  "format": 1,
  "stack": "movies",
  "hoppers": [
    {
      "name": "movies",
      "input": "/volume2/movies/.hopperstack/movies/movies",
      "output": "/volume2/movies/sorted",
      "unprocessed": "/volume2/movies/_unsorted",
      "preprocess": {
        "quiet_seconds": 120,
        "stalled_seconds": 1800,
        "scan_seconds": 30,
        "max_files": 500,
        "staging": "reflink-or-copy",
        "first_scan": "now",
        "temp_patterns": ["*.!qB", "*.!ut", "*.crdownload", "*.part", "*.partial", ".syncthing.*.tmp", "~syncthing~*.tmp"],
        "hash": "lazy"
      },
      "process": {
        "kind": "git",
        "location": "http://gitea.home.lan/hopper-processor/filebot.git@v1.3",
        "arguments": ["TheMovieDB", "{ny} {vf}"],
        "timeout_seconds": 7200,
        "max_attempts": 2
      },
      "postprocess": [
        {
          "kind": "standard",
          "name": "delete",
          "arguments": [],
          "timeout_seconds": 300
        },
        {
          "kind": "git",
          "location": "http://gitea.home.lan/hopper-postprocessor/jellyfin.git@v2.0",
          "arguments": [],
          "timeout_seconds": 300
        }
      ],
      "environment": {
        "FILEBOT_LICENSE": "${FILEBOT_LICENSE}",
        "TZ": "America/New_York"
      },
      "docker": {
        "image": "hopper:0.13.0",
        "env_file": "stack.env"
      }
    },
    {
      "name": "take",
      "input": "/volume2/movies/_download",
      "output": "/volume2/movies/.hopperstack/movies/movies",
      "unprocessed": "/volume2/movies/_unprocessed",
      "preprocess": {
        "quiet_seconds": 120,
        "stalled_seconds": 1800,
        "scan_seconds": 30,
        "max_files": 500,
        "staging": "reflink-or-copy",
        "first_scan": "now",
        "temp_patterns": ["*.!qB", "*.!ut", "*.crdownload", "*.part", "*.partial", ".syncthing.*.tmp", "~syncthing~*.tmp"],
        "hash": "lazy"
      },
      "process": {
        "kind": "standard",
        "name": "move",
        "arguments": [],
        "timeout_seconds": 7200,
        "max_attempts": 2
      },
      "postprocess": [],
      "environment": {}
    }
  ]
}
```

## The fields

"Left out" is what a reader takes when the field isn't there. **Needed** means it's
an error. "Variable" is the setting it is in a hopper's environment, which
[parameters](parameters.md) explains at more length.

### The stack

| Field | Type | Left out | Is |
|---|---|---|---|
| `format` | number | **needed** | `1`. It goes up when this form changes, and a reader refuses any number but its own |
| `stack` | text | **needed** | the stack's name: lower-case letters, digits, `-` and `_`, starting with a letter or digit |
| `hoppers` | list of objects | **needed** | the hoppers, each with a name of its own. It can be empty |

A single hopper's file is the same three fields, with one hopper in the list.

### A hopper

| Field | Type | Left out | Variable | Is |
|---|---|---|---|---|
| `name` | text | **needed** | `HOPPER_NAME` | its name: as a stack's, at most 32 characters, and not `job`, `dry` or anything ending in `-dry` |
| `input` | path | **needed** | `HOPPER_INPUT` | the folder it watches. Always absolute |
| `output` | path | `processed` | `HOPPER_OUTPUT` | where finished files go |
| `unprocessed` | path | `_unprocessed` | `HOPPER_UNPROCESSED` | where what a job couldn't place goes, raw |
| `workspace` | path | `.hopper/<name>` | `HOPPER_WORKSPACE` | job folders while they run, and what a processor keeps between jobs |
| `preprocess` | object | hopper's defaults | | [how it takes work in](#preprocess) |
| `process` | object | `move` | `HOPPER_PROCESS` | [the processor it runs](#process-and-postprocess) |
| `postprocess` | list of objects | no steps | `HOPPER_POSTPROCESS` | [the steps after it](#process-and-postprocess), in the order they run |
| `environment` | object of text | none | each its own | [variables for what it runs](#environment) |
| `docker` | object of text | none | | [for whoever starts its container](#docker) |

A **path** written by hand can be relative: it's then beside the input, so with
`"input": "/volume2/movies/_download"`, `"output": "sorted"` is
`/volume2/movies/sorted`. A program writes it absolute. There are no variables in
one (`${MOVIES}/sorted`): the JSON has the values.

### `preprocess`

How it takes work in. All of it is optional.

| Field | Type | Left out | Variable | Is |
|---|---|---|---|---|
| `quiet_seconds` | number, 1 or more | `120` | `HOPPER_QUIET_SECONDS` | how long the input has to be still before a job starts |
| `stalled_seconds` | number, whole minutes | `1800` | `HOPPER_STALLED_MINUTES` | how long an unfinished file can go without growing before it stops holding up the rest |
| `scan_seconds` | number, 1 or more | `30` | `HOPPER_SCAN_SECONDS` | how often the input is looked at |
| `max_files` | number, 1 or more | `500` | `HOPPER_MAX_FILES` | the most files in a job (a release folder is never split) |
| `staging` | text | `"reflink-or-copy"` | `HOPPER_STAGING` | how a job gets its copies: `"reflink"` (or not at all), `"reflink-or-copy"`, `"copy"` |
| `first_scan` | text | `"now"` | `HOPPER_FIRST_SCAN` | what's there the very first time: `"now"`, it counts as seen; `"all"`, it's new |
| `temp_patterns` | list of text | `["*.!qB", "*.!ut", "*.crdownload", "*.part", "*.partial", ".syncthing.*.tmp", "~syncthing~*.tmp"]` | `HOPPER_TEMP_PATTERNS` | names of files still being written. A list here replaces hopper's own, and can't be empty |
| `hash` | text | `"lazy"` | `HOPPER_HASH` | when files are hashed: `"greedy"`, every one as it arrives; `"lazy"`, when hopper reads one in full anyway; `"none"` ([more](parameters.md#hashing)) |

### `process` and `postprocess`

`process` is one object: the processor. `postprocess` is a list of them: the
steps. Both say which code runs, what it's given, and its limits:

| Field | Type | Left out | Is |
|---|---|---|---|
| `kind` | text | **needed** | where the code is from: `"standard"`, `"git"` or `"path"` ([below](#the-three-kinds)) |
| `name` | text | **needed** for `standard` | which of hopper's own it is. The other kinds don't have one: they're called what their folder is |
| `location` | text | **needed** for `git` and `path` | where to find it. `standard` ones don't have one |
| `arguments` | list of text | `[]` | what it's given after hopper's own arguments, one item each. No quoting: `"{ny} {vf}"` is one argument with a space in it |
| `timeout_seconds` | number, 0 for no limit | `7200` in `process`, `300` in a step | how long it may run. In `process` it's whole minutes (`HOPPER_PROCESS_TIMEOUT_MINUTES`); in steps it's the same in every one (`HOPPER_POSTPROCESS_TIMEOUT_SECONDS`) |
| `max_attempts` | number, 1 or more | `2` | only in `process`: how many times a job may be started when restarts cut it off (`HOPPER_MAX_ATTEMPTS`) |

The two restrictions on `timeout_seconds` are hopper's settings', which can't say
more than that yet.

#### The three kinds

| `kind` | Is | Found by |
|---|---|---|
| `standard` | hopper's own | `name`. A processor: `move`. A step: `delete`, `cleanup`, `clash`, `notify` ([what they do](builtins.md)) |
| `git` | a repository, which hopper clones | `location`: its address, then `@` and a tag, branch or commit (without one, its default branch) |
| `path` | a folder on the NAS | `location`: its absolute path |

What runs is always the executable at the top of that folder: `process` for a
processor, `postprocess` for a step ([scripts](scripts.md)). One of each:

```json
"process": {"kind": "path", "location": "/volume1/docker/hopper/dev/filebot", "arguments": ["TheTVDB"]},
"postprocess": [
  {"kind": "standard", "name": "cleanup", "arguments": ["*.nfo", "*.txt"]},
  {"kind": "git", "location": "https://gitea.home.lan/hopper-postprocessor/print.git@v1.0"}
]
```

`move`'s other names can be read too, and come out as `move`: `copy`, `cp`, `mv` and
`rename` are the same thing, `all` is `move` with the arguments `["*"]`, and `none`,
which places nothing, is `move` with `[""]`.

### `environment`

Every variable the hopper is given that has no field of its own: what its
processor and steps read (`FILEBOT_LICENSE`, `APPRISE_URLS`), and `PUID`, `PGID` and
`TZ`. Values are always text, so a number is in quotes:

```json
"environment": {"PUID": "1026", "TZ": "America/New_York", "FILEBOT_LICENSE": "${FILEBOT_LICENSE}"}
```

**Write a secret as a reference, `${NAME}`, never its value.** This file gets passed
around, and saved in places a secret shouldn't be. Only one is checked: a
`HOPPER_GIT_TOKEN` with its value in it is refused. hopper can't tell which of the
others are secrets, so that's up to whoever writes the file.

hopper's own settings have fields, so they're refused here. The exceptions are the
ones that say where things are inside the container, and they're here only when
they've been given: `HOPPER_DATA_DIR`, `HOPPER_LIBRARY_DIR`, `HOPPER_CONFIG_DIR` and
`HOPPER_GIT_TOKEN_FILE`.

### `docker`

What a program that starts the container needs to know. hopper itself never
looks at it. All of it is optional.

| Field | Is |
|---|---|
| `image` | the image: `hopper:0.13.0` |
| `data` | the folder on the NAS that hoppers' data folders are in: `/volume1/docker/hopper`, where this one's is `<stack>/<name>/data` |
| `env_file` | the file the references in `environment` are filled in from: `stack.env` |

## What's refused

A field that's misspelt, misplaced or of the wrong type is an error, never
ignored. The error starts with the hopper it's in. In a hopper called `movies`,
these say `movies: ` and then:

| In a hopper | The error |
|---|---|
| `"outptu": "sorted"` | `'outptu' isn't something it has (did you mean output?)` |
| `"preprocess": {"quiet_seconds": "300"}` | `preprocess: quiet_seconds is a whole number, not "300"` |
| `"preprocess": {"stalled_seconds": 90}` | `preprocess: stalled_seconds has to be whole minutes for now (90 isn't a multiple of 60)` |
| `"process": {"timeout_seconds": 600}` | `process: kind is needed: standard, git or path` |
| `"process": {"kind": "git", "name": "filebot"}` | `process: a git one has a location, no name: it's called what its folder is` |
| `"process": {"kind": "git", "location": "/volume1/filebot"}` | `process: /volume1/filebot isn't a repository's address, and its kind is git` |
| `"environment": {"PUID": 1026}` | `environment: PUID is text, in quotes, not 1026` |
| `"environment": {"HOPPER_MAX_FILES": "25"}` | `environment: HOPPER_MAX_FILES belongs in preprocess, as max_files` |

What a reader can't see is whether any of it exists: a folder that isn't there, a
repository that can't be reached. That's for `hopper check`, in the container.

## How it's written

**Each hopper is all there.** Its folders are absolute, its defaults written in,
its variables filled in (except secrets). What several hoppers share is repeated in
each, so one can be lifted out and stand alone.

**The same stack is the same text**, however it was written before, so two can be
compared, or hashed. `stack.digest` is a hopper's sha256, all but its `docker` part, and a
running hopper says its own (`hopper status --json`, `config`):
- hoppers in the order of their names;
- fields in the order above, and `environment`'s in alphabetical order;
- `temp_patterns` sorted, since their order means nothing. The steps and every list
  of arguments stay as they are, since theirs does;
- times in seconds;
- `workspace` and `docker` only when there's something to say.

What isn't in it: comments, how the board draws it, and the names a `.hop` gives
things. Those belong to the file it was written in.

## The folders between hoppers

A hopper that feeds another fills the folder the other watches. Nobody needs to
name that folder, so there's one rule for it, in `hopper.spec.folders`:

```
/volume2/movies/.hopperstack/<stack>/<the hopper it feeds>
```

in the share the chain works in. A hopper watches
one folder and has a name of its own in its stack, so there's exactly one of these
for each hopper fed, however many fill it.

A **splitter**, `move` with rules, fills several. Its output is
`.hopperstack/<stack>` itself, and each rule puts files in the folder of the
hopper they're for. In a stack called `books`, with hoppers `pdfs` and `epubs`:

```json
"output": "/volume2/books/.hopperstack/books",
"process": {
  "kind": "standard",
  "name": "move",
  "arguments": ["*.pdf", "pdfs/{parent}/{name}", "*.epub", "epubs/{parent}/{name}"]
}
```

The rest of a hopper fed from one of these goes beside `.hopperstack`, not inside
it: its workspace is `/volume2/movies/.hopper/movies`, and an output of `sorted`
is `/volume2/movies/sorted`.

## How they join

Which hopper feeds which is worked out from their folders alone, by
[`hopper.spec.graph`](spec.md#graph):

- one's output is another's input;
- one's input is a folder inside another's output. For `move`, only if a rule can
  put a file there; any other processor might use any folder;
- one watches the folder another sets files aside in.

The web UI's lanes and hopper-yard's board are both drawn from it.
