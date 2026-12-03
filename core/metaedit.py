"""
Assign one key of a YAML document **textually**, leaving every other byte alone.

This exists because `meta.yaml` cannot be round-tripped. 748 of the 1374 problem metas under
`source/naboj` carry comments, and several of them carry the *argument* for what they say --
why `28/central-lamp` ignores `answer-literal`, which of two constants a solution quotes. A
`yaml.safe_load` / `yaml.dump` cycle deletes all of it, silently, and reflows the rest; doing
that to 1374 files to set one list per file is not a trade worth making. ruamel would keep the
comments and still normalise quoting and flow style across the corpus.

So the edit is a line edit, and the safety net is a parse: `assign` rewrites one line, then
loads the document before and after and refuses unless the **only** difference is at the path it
was asked to change. A line editor that silently shifted something else would be worse than a
round-trip, because nothing would say so.

It is deliberately narrow, and says no rather than guessing:

- **One or two levels deep.** `('tags',)` and `('authors', 'idea')` are the shapes the editor
  needs; nothing in a problem meta puts a queryable scalar deeper than that.
- **Single-line values only.** A key whose value continues onto the next line -- a block scalar,
  a block sequence -- is refused by name. Every `tags:` and `authors.idea:` in the corpus is a
  single-line flow list (1374 and 1215 of them), so this costs nothing today and cannot corrupt
  an `eq:` entry tomorrow.
- **Flow style out, because flow style is what is in.** All 1374 `tags:` are written
  `['a', 'b']` and all 1215 `idea:` likewise, so emitting a block sequence would make every
  edited file differ from its neighbours in a way nobody asked for.
- **The file's own quote character**, read off the line being replaced and falling back to the
  document's own majority. phys writes `['Kvík']` and chem writes `["?"]` at four spaces; a
  writer with a house style would make every chem file it touched mixed. The test for this is
  that assigning each key the value it already holds leaves all **1374** metas byte-identical,
  which is the one measurement that says the line editor finds the right key in every real file.
"""
import yaml


class MetaEditError(Exception):
    """A refusal: the document is not a shape this editor will touch."""


#: How a value is written back. Everything is quoted or bare by type, never by guesswork -- a
#: name is a single-quoted scalar whatever it contains, so `O'Brien` and `Kvík` need no special
#: case between them and nothing can come back as a bool or a number.
def render_value(value, style: str = "'") -> str:
    if isinstance(value, bool):             # before int: bool is an int
        raise MetaEditError('a boolean is not a value this editor writes')
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return quote(value, style)
    if isinstance(value, list):
        if not all(isinstance(item, str) for item in value):
            raise MetaEditError('a list may hold strings only')
        return '[' + ', '.join(quote(item, style) for item in value) + ']'
    raise MetaEditError(f'cannot write a {type(value).__name__}')


def quote(text: str, style: str = "'") -> str:
    """
    A quoted YAML scalar in the style asked for.

    The two styles escape differently and both have to be right: a single-quoted scalar is
    literal and doubles its own quote, a double-quoted one takes C escapes, so a backslash in
    one is a backslash and in the other is the start of something.
    """
    if '\n' in text:
        raise MetaEditError('a newline cannot go in a single-line value')
    if style == '"':
        return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'
    return "'" + text.replace("'", "''") + "'"


def quote_style(old_value: str, *contexts: str) -> str:
    """
    Which quote character to write: the old value's own, else its neighbours', else the file's.

    Read off the value first because that is the narrowest evidence there is -- the key being
    replaced is written the way its author wrote it. An **empty list carries no evidence at
    all**, which is the common case here, since filling in an unrecorded author is most of what
    this editor is for; so the caller passes the fallbacks widest-last and the first that has an
    opinion wins.

    The neighbourhood matters, and `29/drenched` is why it is there. Giving its empty
    `solution:` a name wrote `["Mirko"]` beside its own `idea: ['Kvík']`, because the document's
    majority is fifteen double-quoted `derived:` expressions against nine single-quoted
    scalars -- a majority made of a different *kind* of scalar entirely. The sibling keys under
    one parent are written by one hand in one style, and they are the evidence that answers the
    question actually being asked.
    """
    if (quoted := [c for c in old_value if c in '\'"']):
        return quoted[0]
    for context in contexts:
        single, double = (votes(context, "'"), votes(context, '"'))
        if single != double:
            return '"' if double > single else "'"
    return "'"


#: Where a quoted scalar can begin: after a key, and inside a flow list. Both are needed --
#: counting only `: "` against `: '` sees no evidence at all in `idea: ['Kvík']`, which is the
#: exact shape of every sibling the author columns have.
OPENERS = (': ', '[', ', ', ',')


def votes(text: str, quote: str) -> int:
    return sum(text.count(opener + quote) for opener in OPENERS)


def neighbourhood(lines: list[str], indent: int, start: int, stop: int, skip: int) -> str:
    """The sibling keys of the one being written: same block, same depth, not itself."""
    return ''.join(line for i, line in enumerate(lines[start:stop], start)
                   if i != skip and not is_blank(line) and indent_of(line) == indent)


def indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(' '))


def is_blank(line: str) -> bool:
    return not line.strip() or line.lstrip().startswith('#')


def find_key(lines: list[str], key: str, indent: int, start: int, stop: int) -> int | None:
    """
    The index of `key`'s line within `[start, stop)`, at exactly `indent` spaces, or None.

    Indentation is the whole of the scoping: a key is a child of the block above it only by
    being deeper than it, so a search bounded by the parent's extent and pinned to one depth
    cannot stray into a grandchild or into the next sibling block.
    """
    want = ' ' * indent + key + ':'
    for i in range(start, stop):
        line = lines[i]
        if is_blank(line) or indent_of(line) != indent:
            continue
        # A space after the colon or nothing at all: YAML needs one to read the key as a key, so
        # `tags:[a]` is a key *called* `tags:[a]` and is none of our business.
        if line.rstrip() == want or line.startswith(want + ' '):
            return i
    return None


def split_comment(tail: str) -> tuple[str, str]:
    """
    A line's value and its trailing comment, told apart by quote state rather than by `find`.

    `['a # b']` has no comment in it, and a `#` is only a comment where it opens a token -- so
    the scan tracks the two quote styles and wants whitespace before the hash. Getting this
    wrong would truncate a value into a comment and then write it back as one.
    """
    quote_char = None
    for i, char in enumerate(tail):
        if quote_char:
            if char == quote_char:
                quote_char = None
        elif char in '\'"':
            quote_char = char
        elif char == '#' and (i == 0 or tail[i - 1] in ' \t'):
            return tail[:i], tail[i:]
    return tail, ''


def block_extent(lines: list[str], head: int) -> int:
    """Where the block opened at `head` ends: the first later line no deeper than it."""
    indent = indent_of(lines[head])
    for i in range(head + 1, len(lines)):
        if not is_blank(lines[i]) and indent_of(lines[i]) <= indent:
            return i
    return len(lines)


def value_is_single_line(lines: list[str], index: int) -> bool:
    """
    Whether `index`'s value is entirely on its own line.

    `key: [a]` is; `key:` followed by deeper lines is not, and neither is a `|` block scalar.
    The test is the text after the colon: empty means the value is below.
    """
    after = lines[index].split(':', 1)[1].strip()
    if not after or after.startswith('#'):
        return False
    return after not in ('|', '>') and not after.startswith(('|', '>'))


def assign(text: str, path: tuple[str, ...], value, *, after: tuple[str, ...] = ()) -> str:
    """
    Return `text` with `path` set to `value` -- or removed, when `value` is None.

    `after` is where a *new* top-level key goes: the last of those keys that the document
    actually has, else the top. A nested key goes under its parent, after the parent's last
    child, which for `authors:` keeps the three roles in the order the schema declares them.
    """
    if not 1 <= len(path) <= 2:
        raise MetaEditError('a path is one or two keys deep')
    lines = text.splitlines(keepends=True)
    before = load(text, 'the document does not parse as YAML to begin with')

    if len(path) == 1:
        edited = assign_at(lines, path[0], value, indent=0, start=0, stop=len(lines), after=after)
    else:
        parent, child = path
        head = find_key(lines, parent, 0, 0, len(lines))
        if head is None:
            if value is None:
                return text
            raise MetaEditError(f'no `{parent}:` block to put `{child}:` in')
        if value_is_single_line(lines, head):
            raise MetaEditError(f'`{parent}:` holds a value on its own line, not a block')
        stop = block_extent(lines, head)
        edited = assign_at(lines, child, value, indent=child_indent(lines, head, stop),
                           start=head + 1, stop=stop, after=())

    result = ''.join(edited)
    verify(before, load(result, 'the edit produced YAML that does not parse'), path, value)
    return result


def child_indent(lines: list[str], head: int, stop: int) -> int:
    """The indent the parent's children are written at -- theirs if it has any, else two more."""
    for i in range(head + 1, stop):
        if not is_blank(lines[i]):
            return indent_of(lines[i])
    return indent_of(lines[head]) + 2


def assign_at(lines, key, value, *, indent, start, stop, after):
    """`assign`'s one mutation, as a new list of lines."""
    index = find_key(lines, key, indent, start, stop)
    if index is not None:
        if value is None:
            return lines[:index] + lines[index + 1:]
        if not value_is_single_line(lines, index):
            raise MetaEditError(f'`{key}:` continues onto the next line; refusing to rewrite it')
        head, _, tail = lines[index].partition(':')
        ending = '\n' if lines[index].endswith('\n') else ''
        # A comment on the key's own line is the author's note about *that key*, so it survives
        # the new value -- and so does the whitespace each side of the value, because an author
        # who lined a comment up against its neighbours meant to. Normalising those two gaps
        # would make re-assigning the value a key already holds a change, which is the one thing
        # this must never be: the proof that the line editor is sound is that such a pass leaves
        # all 1374 metas byte-identical.
        old, comment = split_comment(tail.rstrip('\n'))
        lead = old[:len(old) - len(old.lstrip())] or ' '
        gap = old[len(old.rstrip()):] if comment else ''
        style = quote_style(old, neighbourhood(lines, indent, start, stop, index), ''.join(lines))
        return (lines[:index]
                + [f'{head}:{lead}{render_value(value, style)}{gap}{comment}{ending}']
                + lines[index + 1:])

    if value is None:
        return lines
    at = insertion_point(lines, indent, start, stop, after)
    style = quote_style('', neighbourhood(lines, indent, start, stop, -1), ''.join(lines))
    return lines[:at] + [f'{" " * indent}{key}: {render_value(value, style)}\n'] + lines[at:]


def insertion_point(lines, indent, start, stop, after) -> int:
    """
    Where a key that is not there yet goes.

    After the last of `after` that exists, at the end of the enclosing block otherwise -- which
    for a nested key means after the parent's last child, so `authors:` keeps its roles
    together rather than gaining one below the next top-level key.
    """
    for key in reversed(after):
        if (index := find_key(lines, key, indent, start, stop)) is not None:
            return block_extent(lines, index)
    if indent:
        last = max((i for i in range(start, stop) if not is_blank(lines[i])), default=start - 1)
        return last + 1
    return start


def load(text: str, complaint: str):
    try:
        return yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise MetaEditError(f'{complaint}: {e}') from e


#: Absent, as distinct from present and `None`.
MISSING = object()


def verify(before, after, path, value) -> None:
    """
    Refuse unless `path` now holds `value` and nothing else moved.

    Both halves are the point, and for a while this had only the second. **Nothing else moved**
    is what makes a line edit safe to run over a thousand commented files. **This key now reads
    back as what was asked for** is what makes the *emitter* safe, and it was the half missing:
    `strip` takes the edited path out of both documents before comparing them, so the one value
    the call actually wrote was the one value nothing checked. A `quote()` that mangled a name --
    a backslash in a double-quoted file, say -- would have been written, parsed, passed by the
    schema as a string, and reported as a success.

    So the writer is its own round-trip test: everything it emits is read back by PyYAML and
    compared with what it was handed, on every call, including the thousand-file no-op sweep.
    """
    if not isinstance(after, dict):
        raise MetaEditError('the edit did not leave a mapping behind')
    stripped = (strip(before, path), strip(after, path))
    if stripped[0] != stripped[1]:
        raise MetaEditError(f'the edit moved something other than {".".join(path)}')
    written = at(after, path)
    expected = MISSING if value is None else value
    if written != expected:
        raise MetaEditError(
            f'{".".join(path)} was written as {written!r}, not {expected!r} -- '
            f'the value did not survive being quoted')


def at(data, path):
    """What `path` holds in a parsed document, or `MISSING`."""
    for key in path:
        if not isinstance(data, dict) or key not in data:
            return MISSING
        data = data[key]
    return data


def strip(data, path):
    """`data` without `path`, so that two documents can be compared on everything else."""
    if not isinstance(data, dict):
        return data
    out = dict(data)
    if len(path) == 1:
        out.pop(path[0], None)
    else:
        # An empty block loads as None and a filled one as a mapping, so giving the first child
        # of `authors:` to a bare `authors:` legitimately changes its type. Both read as "the
        # block, minus that child" here, which is what the comparison is asking about.
        parent = out.get(path[0]) or {}
        if isinstance(parent, dict):
            out[path[0]] = {k: v for k, v in parent.items() if k != path[1]}
    return out
