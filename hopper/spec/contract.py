"""contract: what a hopper is, the form hopper, hopper-yard and hop share.

A hopper is plain information, nothing about how it's run:

    name          names its jobs (movies-0017), its workspace, its data folder
    input         the folder it watches
    output        where finished files go             None: processed, beside the input
    unprocessed   where what it couldn't place goes   None: _unprocessed, beside the input
    workspace     scratch that lasts between jobs     None: .hopper/<name>, beside the input
    process       one processor, and its arguments
    postprocess   the steps, in order: each a postprocessor and its arguments
    settings      everything else it's given (HOPPER_MAX_FILES, FILEBOT_IDS ...)
    docker        what starts it: its image, the folder data folders are in, its env
                  file, whatever else its container needs. Not in its environment, so
                  read() and environment() leave it alone

None means "hopper's default", kept apart from a value: ``folders`` knows where
a hopper's folders are by default, ``settings`` what its settings are.

**Where code comes from.** A processor or a postprocessor is named by its
source, written as the first word of its command:

    move  (copy, cp, mv, rename)        hopper's own processor; all is move *, none is move ""
    delete, cleanup, clash              hopper's own postprocessors, built in
    notify                              hopper's own postprocessor, in its library
    https://gitea.lan/org/x.git@v1.0    a repository, at a tag, branch or commit
    file:///volume1/git/x.git@v1.0      a repository on the NAS (any address git clones)
    /volume1/hopper/dev/x               a folder

A bare word is always hopper's own, an address a repository, a path a folder.
How a source gets into the container is the back end's business, and putting
it in place is hopper's (``setup``). Either way the code is a folder, named
for what it does, with one executable at its top that hopper runs:
``process`` in a processor's, ``postprocess`` in a postprocessor's.

Nothing here touches the disk. ``read`` turns a hopper's environment (its
``HOPPER_*`` variables) into a Hopper; ``environment`` turns it back, and
each undoes the other.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# The variables that say what a hopper is. Everything else it's given is a setting.
NAME = "HOPPER_NAME"
INPUT = "HOPPER_INPUT"
OUTPUT = "HOPPER_OUTPUT"
UNPROCESSED = "HOPPER_UNPROCESSED"
WORKSPACE = "HOPPER_WORKSPACE"
PROCESS = "HOPPER_PROCESS"
POSTPROCESS = "HOPPER_POSTPROCESS"
SHAPE = (NAME, INPUT, OUTPUT, UNPROCESSED, WORKSPACE, PROCESS, POSTPROCESS)

# Where a source is.
STANDARD = "standard"                   # hopper's own, known by name alone: move, delete, notify ...
GIT = "git"                             # a repository
PATH = "path"                           # a folder the back end makes visible

MOVE = "move"
MOVE_NAMES = ("move", "copy", "cp", "mv", "rename")   # one processor, five ways to say it
ALL = "all"                             # process: move * (every file placed, as it arrived)
NONE = "none"                           # process: move "" (every file set aside); postprocess: no steps
# A whole command in one word, and the arguments it gives move.
WHOLE = {ALL: ("*",), NONE: ("",)}
BUILT_IN_STEPS = ("delete", "cleanup", "clash")     # hopper does these itself
LIBRARY_STEPS = ("notify",)            # in hopper's library (a test checks the folder)
# Once hopper's own, now postprocessors of their own (0.9.0): what to write instead.
MOVED_OUT = {"jellyfin": "${POSTPROCESSORS}/jellyfin.git@v2.0",
             "webhook": "${POSTPROCESSORS}/webhook.git@v2.0"}
ENTRY_POINT = "process"                 # a processor's executable
STEP_ENTRY_POINT = "postprocess"        # a postprocessor's


NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


class ContractError(Exception):
    """What's written can't be a hopper. The message says what to write instead."""


def name_problem(name: Optional[str]) -> Optional[str]:
    """What's wrong with a hopper's name, or None: its jobs, workspace, data folder and the
    folder that feeds it are all called after it."""
    if not name:
        return "a hopper's name is required"
    if not NAME_RE.fullmatch(name):
        return (f"{name!r} must be lower-case letters, digits, - or _ "
                "(at most 32, starting with a letter or digit)")
    if name in ("job", "dry") or name.endswith("-dry"):
        # Job names are <name>-0017 and dry runs <name>-dry-0003; these would read ambiguously.
        return f"{name!r} would make job names ambiguous (job, dry and names ending in -dry)"
    return None


@dataclass(frozen=True)
class Source:
    """Where a processor or a postprocessor comes from."""
    kind: str                           # STANDARD, GIT or PATH
    where: str                          # hopper's word; the repository's address; the path
    ref: Optional[str] = None           # a repository's tag, branch or commit (None: its default branch)

    @property
    def name(self) -> str:
        """What it's called: hopper's word, the repository's name without .git, or the
        folder's name."""
        if self.kind == STANDARD:
            return self.where
        last = re.split(r"[/:]", self.where.rstrip("/"))[-1]
        return last.removesuffix(".git") if self.kind == GIT else last

    def __str__(self) -> str:
        return f"{self.where}@{self.ref}" if self.ref else self.where


@dataclass(frozen=True)
class Command:
    """A processor or a postprocessor, and its arguments."""
    source: Source
    arguments: Tuple[str, ...] = ()
    written: str = ""                   # the first word as written (copy, all), if not the source's

    @property
    def name(self) -> str:
        return self.source.name

    @property
    def words(self) -> List[str]:
        """The command as it's written: its first word, then its arguments."""
        if self.written in WHOLE:
            return [self.written]
        return [self.written or str(self.source), *self.arguments]

    @property
    def label(self) -> str:
        """As it's written in the setting: https://…/filebot.git@v1 TheMovieDB."""
        return " ".join(quote(word) for word in self.words)

    @property
    def shown(self) -> str:
        """As a person reads it, the source by its name: filebot TheMovieDB."""
        return " ".join(quote(word) for word in [self.written or self.name, *self.words[1:]])


@dataclass(frozen=True)
class Hopper:
    """One hopper, as configured."""
    name: str
    input: str
    output: Optional[str] = None
    unprocessed: Optional[str] = None
    workspace: Optional[str] = None
    process: Optional[Command] = None
    postprocess: Tuple[Command, ...] = ()
    settings: Dict[str, str] = field(default_factory=dict)
    docker: Dict[str, Any] = field(default_factory=dict)    # for whoever starts it; hopper never reads it

    @property
    def deletes_input(self) -> bool:
        """Whether a step removes the job's originals from the input folder."""
        return any(step.source == Source(STANDARD, "delete") for step in self.postprocess)


# -- reading and writing ---------------------------------------------------------------------

def read(env: Mapping[str, str]) -> Hopper:
    """A hopper from its environment. Every variable that isn't one of the seven that
    say what it is (SHAPE) is a setting: pass only the ones that are the hopper's own."""
    def get(var: str) -> Optional[str]:
        value = (env.get(var) or "").strip()
        return value or None

    name, source_folder = get(NAME), get(INPUT)
    if name is None:
        raise ContractError(f"{NAME} is required: the hopper's name")
    if source_folder is None:
        raise ContractError(f"{INPUT} is required: the folder the hopper watches")
    process = get(PROCESS)
    return Hopper(
        name=name, input=source_folder,
        output=get(OUTPUT), unprocessed=get(UNPROCESSED), workspace=get(WORKSPACE),
        process=read_process(process) if process else None,
        postprocess=read_postprocess(get(POSTPROCESS) or ""),
        settings={k: v for k, v in env.items() if k not in SHAPE},
    )


def environment(hopper: Hopper) -> Dict[str, str]:
    """A hopper as its environment: what read() reads back."""
    env = {NAME: hopper.name, INPUT: hopper.input}
    for var, value in ((OUTPUT, hopper.output), (UNPROCESSED, hopper.unprocessed),
                       (WORKSPACE, hopper.workspace)):
        if value is not None:
            env[var] = value
    if hopper.process is not None:
        env[PROCESS] = hopper.process.label
    if hopper.postprocess:
        env[POSTPROCESS] = ";\n".join(step.label for step in hopper.postprocess)
    env.update(hopper.settings)
    return env


def source(word: str) -> Source:
    """Where a first word says code comes from: a path is a folder, an address
    (https://, ssh://, file://, git@host:) a repository, and a bare word hopper's own (whether
    it's one of hopper's processors or steps is for read_process and read_postprocess to say)."""
    if word.startswith("/"):
        return Source(PATH, word.rstrip("/") or "/")
    if "://" in word or word.startswith("git@"):
        address, ref = split_address(word)
        return Source(GIT, address, ref)
    if "/" in word:
        raise ContractError(f"{word}: a folder is an absolute path (/volume1/…), a repository "
                            "an address (https://…/x.git)")
    return Source(STANDARD, word)


def split_address(word: str) -> Tuple[str, Optional[str]]:
    """A repository's address and its ref: what follows the last @, if that @ comes after
    the address's last / and what follows it has no : (refs can't), so git@gitea:doug/m.git
    is an address without a ref. No ref means the default branch.

    'https://gitea.home.lan/doug/m.git@v1.3'  ->  ('https://gitea.home.lan/doug/m.git', 'v1.3')
    """
    at = word.rfind("@")
    if at > word.rfind("/") and ":" not in word[at + 1:]:
        address, ref = word[:at], word[at + 1:]
        if not ref:
            raise ContractError(f"{word} ends in @: name a tag, branch or commit after it, "
                                "or leave the @ out for the default branch")
        return address, ref
    return word, None


def read_process(text: str) -> Command:
    """HOPPER_PROCESS: one command, its new lines only spaces (a long list of move's
    rules can be laid out on lines)."""
    commands = split_commands(text.replace("\n", " "), PROCESS)
    if len(commands) != 1:
        raise ContractError(f"{PROCESS} is one processor and its arguments, not {text!r}")
    return process_command(commands[0])


def process_command(words: Sequence[str]) -> Command:
    """A processor's words, already split: its source, then its arguments."""
    first, *arguments = words
    if first in WHOLE:
        if arguments:
            places = "every file, as it arrived" if first == ALL else "nothing"
            raise ContractError(f"{PROCESS}: {first} places {places}, so it takes no arguments "
                                "(move takes them)")
        return Command(Source(STANDARD, MOVE), WHOLE[first], first)
    if first in MOVE_NAMES:
        return Command(Source(STANDARD, MOVE), tuple(arguments), "" if first == MOVE else first)
    found = source(first)
    if found.kind == STANDARD:
        raise ContractError(f"{PROCESS}: {first!r} isn't hopper's own processor (move): name "
                            "a repository (https://…/x.git@v1) or a folder (/path/to/it)")
    return Command(found, tuple(arguments))


def read_postprocess(text: str) -> Tuple[Command, ...]:
    """HOPPER_POSTPROCESS: the steps, separated by ; or new lines. Unset, or none, is no steps."""
    commands = split_commands(text, POSTPROCESS)
    if any(command[0] == NONE for command in commands):
        if commands != [[NONE]]:
            raise ContractError(f"{POSTPROCESS}: none means no steps, so it stands alone")
        return ()
    return step_commands(commands)


def step_commands(commands: Sequence[Sequence[str]]) -> Tuple[Command, ...]:
    """The steps' words, already split, in order."""
    found: List[Command] = []
    names: Dict[str, Source] = {}
    for first, *arguments in commands:
        step = Command(source(first), tuple(arguments))
        if step.source.kind == STANDARD:
            if first in MOVED_OUT:
                raise ContractError(f"{POSTPROCESS}: {first} isn't one of hopper's own steps any "
                                    f"more: it's a postprocessor of its own, {MOVED_OUT[first]}")
            if first not in BUILT_IN_STEPS + LIBRARY_STEPS:
                raise ContractError(f"{POSTPROCESS}: {first!r} isn't one of hopper's own steps ("
                                    + ", ".join(BUILT_IN_STEPS + LIBRARY_STEPS)
                                    + "): name a repository (https://…/x.git@v1) or a folder "
                                      "(/path/to/it)")
        elif step.name in BUILT_IN_STEPS + LIBRARY_STEPS:
            raise ContractError(f"{POSTPROCESS}: {first} is called {step.name}, which is one of "
                                "hopper's own steps: give it another name")
        if names.setdefault(step.name, step.source) != step.source:
            raise ContractError(f"{POSTPROCESS}: two steps are called {step.name} "
                                f"({names[step.name]} and {step.source}): each name is one step")
        found.append(step)
    return tuple(found)


def split_commands(raw: str, var: str = "a command") -> List[List[str]]:
    """Command lines, written as in a shell: words are separated by spaces and can be
    quoted; commands are separated by ; or new lines.

    'cleanup "*.nfo" "*.txt"; notify problems'  ->  [[cleanup, *.nfo, *.txt], [notify, problems]]
    """
    commands: List[List[str]] = []
    for line in raw.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=";")
        lexer.whitespace_split = True
        current: List[str] = []
        try:
            for token in lexer:
                if token and set(token) == {";"}:
                    if current:
                        commands.append(current)
                    current = []
                else:
                    current.append(token)
        except ValueError as exc:
            raise ContractError(f"{var}: {exc} in {line!r}") from None
        if current:
            commands.append(current)
    return commands


def quote(word: str) -> str:
    """A word as split_commands reads it back: quoted only when it has to be."""
    if word and not re.search(r"""[\s'"\\;#]""", word):
        return word
    return shlex.quote(word)
