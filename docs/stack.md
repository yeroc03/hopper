# A stack as JSON

A stack is hoppers that belong together: one compose file, one web UI. This is
the form one program hands it to another in: hop, hopper-yard, or a script of
your own. It isn't how you write one (that's a `.hop` or a compose file), and a
hopper doesn't read it yet: a container still gets its settings as `HOPPER_*`
variables.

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
        "temp_patterns": ["*.!qB", "*.!ut", "*.crdownload", "*.part", "*.partial", ".syncthing.*.tmp", "~syncthing~*.tmp"]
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
        "image": "hopper:0.12.0",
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
        "temp_patterns": ["*.!qB", "*.!ut", "*.crdownload", "*.part", "*.partial", ".syncthing.*.tmp", "~syncthing~*.tmp"]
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

**Each hopper is all there.** Its folders are absolute, its defaults written in,
its variables filled in. What several hoppers share is repeated in each, so one
can be lifted out and stand alone. A single hopper's file is the same thing with
one hopper in it.

**The same stack is the same text**, however it was written before: hoppers by
name, fields in the order above, lists whose order means nothing sorted. So two
can be compared, or hashed.

| Field | |
|---|---|
| `format` | 1. A program that reads a lower number than a file has refuses it |
| `stack` | the stack's name: lower-case letters, digits, `-` and `_` |
| `name`, `input`, `output`, `unprocessed` | as `HOPPER_NAME` and the rest ([parameters](parameters.md)) |
| `workspace` | only when it isn't where hopper would put it |
| `preprocess` | taking work in. `stalled_seconds` is `HOPPER_STALLED_MINUTES`; the others are the settings of their names |
| `process` | the processor, and its limits: `timeout_seconds` is `HOPPER_PROCESS_TIMEOUT_MINUTES` |
| `postprocess` | the steps, in order. `timeout_seconds` is `HOPPER_POSTPROCESS_TIMEOUT_SECONDS`, in each |
| `environment` | every other variable the hopper is given, its own settings aside. A secret is a reference (`${TOKEN}`), never its value |
| `docker` | for whoever starts the container: its `image`, its `data` folder, its `env_file`. hopper doesn't use it |

A processor or a step is one of three kinds:

| `kind` | Is | Found by |
|---|---|---|
| `standard` | hopper's own | `name`: `move`; `delete`, `cleanup`, `notify` |
| `git` | a repository | `location`: its address, `@` a tag, branch or commit |
| `path` | a folder | `location`: its absolute path |

## Reading one

`hopper.spec.stack` reads and writes it:

```python
from hopper.spec import stack

found = stack.read(text)            # Stack(name, hoppers), or ContractError saying where
text = stack.write(found)
```

Written by hand, a hopper needs only its `name` and `input`; what's left out is
hopper's default. A field that's misspelt, misplaced or of the wrong type is an
error, never ignored.

For now, two things have to fit hopper's settings: `stalled_seconds` and
`process`'s `timeout_seconds` are whole minutes, and every step's
`timeout_seconds` is the same.

## The folders between hoppers

A hopper that feeds another fills the folder the other watches. Nobody needs to
name that folder, so there's one rule for it, in `hopper.spec.folders`:

```
/volume2/movies/.hopperstack/<stack>/<the hopper it feeds>
```

beside the other folders of the hopper that starts the chain. A hopper watches
one folder and has a name of its own in its stack, so there's exactly one of these
for each hopper fed, however many fill it.

A **splitter**, `move` with rules, fills several. Its output is
`.hopperstack/<stack>` itself, and each rule puts files in the folder of the
hopper they're for:

```yaml
HOPPER_OUTPUT: /volume2/books/.hopperstack/books
HOPPER_PROCESS: >-
  move
  *.pdf  pdfs/{parent}/{name}
  *.epub epubs/{parent}/{name}
```

The rest of a hopper fed from one of these goes beside `.hopperstack`, not inside
it: its workspace is `/volume2/movies/.hopper/movies`, and `HOPPER_OUTPUT: sorted`
is `/volume2/movies/sorted`.

## How they join

`hopper.spec.graph` works out which hopper feeds which, from their folders alone:

- one's output is another's input;
- one's input is a folder inside another's output. For `move`, only if a rule can
  put a file there; any other processor might use any folder;
- one watches the folder another sets files aside in.

The web UI's lanes and hopper-yard's board are both drawn from it.
