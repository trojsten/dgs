r"""
The source-only checks: every sweep that had to be written by hand while auditing volumes 19 to 29,
made permanent and made correct.

Each is a function over a scope's `Sources` yielding `Finding`s. No writing, no subprocesses -- the
whole point of this layer is that it costs a fifth of a second over the entire repository, so the
overview page can recompute everything on every request.

One check reads outside `source/`: `build-orphan` lists directories under `build/` and `render/`,
because what is left there after a rename is not a question the sources can answer. It opens no
file and keeps the cost, and a tree that has never been built reports nothing.

Several checks carry a comment naming a false positive they must *not* produce. Those are not
hypothetical: each one was produced by the first version of that sweep and cost real time. They are
tested in `core/tests/test_audit.py`.

`core` importing `modules` is backwards, so the two naboj-specific checks import their vocabulary
lazily and declare `modules=('naboj',)`; nothing here needs `modules` to be importable otherwise.
"""
import pathlib
import re
from collections import Counter, defaultdict

from core.audit import stale
from core.audit.model import Finding, check
from core.builder import words

# --- shared patterns --------------------------------------------------------

#: A display block: `$$` or `$${` opening a line, body, `$$` or `}$$`, optionally then a label.
#:
#: **Two shapes used to fall outside it, and both of them hid every block- and inline-level check
#: on the file they were in.** A delimiter indented by four is this repository's own documented
#: idiom for an equation inside a list item -- `(§ eq.x|disp('.')|indent(4) §)`, which
#: `28/tetristor` writes six times -- and `^\$\$` did not match it, while `RE_DELIMITER_INDENTED`
#: bails out at *one to three* spaces, so four fell between the two and the whole block read as
#: prose. And `RE_BLOCK` required a newline after the opening `$$`, so a display written on one
#: line, `$$L - \sqrt{…} = ….$$`, was prose too; `pool/star-grenade` and `20/rappel` are made of
#: those. Closing the pair cost `siunitx-in-prose` 71 findings it had invented out of maths and
#: revealed rather more that had been hidden -- see `errors/sweep-2026-11.md` for the table.
#:
#: `indent` is captured because `block-indent` needs it: `disp` re-indents by four *relative to
#: its own delimiter*, so a display inside a list item is correct at eight.
RE_BLOCK = re.compile(
    r'^(?P<indent>[ \t]*)\$\$(?P<open>\{?)[ \t]*(?P<break>\n)?'
    r'(?P<body>.*?)(?:^[ \t]*)?(?P<close>\}?)\$\$[ \t]*(?P<tail>[^\n]*)',
    re.DOTALL | re.MULTILINE)

#: `\left` and `\right` only when a delimiter follows. Two traps in one line: `\rightarrow`
#: contains `\right`, and `\right` is a control word, so TeX skips whitespace -- including a
#: newline -- before its delimiter. Matching `\\right(?=[)\]}])` reports both as errors.
RE_LEFT = re.compile(r'\\left\s*(?=[([{|.\\])')
RE_RIGHT = re.compile(r'\\right\s*(?=[)\]}|.\\])')

#: A label definition and a crossref. Both `[@x]` and `[-@x]` are references.
RE_LABEL = re.compile(r'\{#(?P<kind>eq|fig|tbl|sec):(?P<name>[^}\s]+)')
RE_REF = re.compile(r'@(?P<kind>eq|fig|tbl|sec):(?P<name>[\w:.\-]+)')

#: A Jinja tag. Stripped before comparing numbers: a tag is by definition the same everywhere.
RE_TAG = re.compile(r'\(§.*?§\)')

#: siunitx macros carrying a magnitude, and how many brace groups each takes -- the last of which
#: is the unit, where there is one. Getting the arity wrong is not harmless: reading
#: `\qtyrange{0}{30}{\celsius}` as if it were `\qty` makes `30` look like a unit written as text.
SI_ARITY = {
    'num': (1, None), 'ang': (1, None), 'numlist': (1, None), 'numrange': (2, None),
    'qty': (2, 1), 'qtylist': (2, 1), 'qtyrange': (3, 2),
    'qtyproduct': (2, 1), 'numproduct': (1, None),
    # a unit on its own has no value at all, so `values` is empty and only `literal-unit` looks
    'unit': (1, 0), 'si': (1, 0),
    # siunitx v2 spellings. `seminar/FKS` is written in them almost throughout -- 2912 `\SI` and
    # 198 `\si` against 4167 `\qty` in the whole tree -- so leaving them out made every siunitx
    # check blind to that module, which is how `38/2/2/07`'s `\SI{1}{au}` stopped its round
    # compiling without the audit saying a word.
    'SI': (2, 1), 'SIlist': (2, 1), 'SIrange': (3, 2),
}

#: The option group is not optional to allow: the first version of this omitted it, so every
#: `\qty[per-mode=symbol]{200}{...}` was invisible and the cross-language comparison reported
#: disagreements that were not disagreements.
RE_SI_HEAD = re.compile(r'\\(?P<macro>qtyproduct|qtyrange|qtylist|numproduct|numrange|numlist'
                        r'|qty|num|ang|unit|SIrange|SIlist|SI|si)'
                        r'(?P<opts>\[[^\]]*\])?(?=\{)')
RE_NUMBER = re.compile(r'-?\d+(?:\.\d+)?(?:e[-+]?\d+)?')


class SICall:
    """One siunitx call, with its arguments separated by arity rather than by position."""
    __slots__ = ('args', 'macro', 'opts', 'start', 'text')

    def __init__(self, macro, opts, args, start, text):
        self.macro, self.opts, self.args, self.start, self.text = macro, opts, args, start, text

    @property
    def unit(self):
        _, unit_at = SI_ARITY[self.macro]
        return self.args[unit_at] if unit_at is not None and unit_at < len(self.args) else None

    @property
    def values(self):
        _, unit_at = SI_ARITY[self.macro]
        return [a for i, a in enumerate(self.args) if i != unit_at]

    @property
    def magnitudes(self):
        return [n for value in self.values for n in RE_NUMBER.findall(value)]


def _brace_group(text, i):
    r"""
    The `{...}` at or after `i`, tolerating nesting. (end, contents) or None.

    Whitespace before the brace is skipped, because TeX skips it: `\qty{10} {\centi\metre}` and
    `\qty{0.3}` with its unit on the next line are both single calls, and a parser that insists on
    an adjacent brace reads them as having no unit -- which made two Russian statements look as
    though they were missing a number.
    """
    while i < len(text) and text[i] in ' \t\n':
        i += 1
    if i >= len(text) or text[i] != '{':
        return None
    depth, j = 0, i
    while j < len(text):
        if text[j] == '{':
            depth += 1
        elif text[j] == '}':
            depth -= 1
            if depth == 0:
                return j + 1, text[i + 1:j]
        j += 1
    return None


def si_calls(text):
    """Every siunitx call in the text, parsed with the right number of arguments."""
    for head in RE_SI_HEAD.finditer(text):
        arity, _ = SI_ARITY[head['macro']]
        args, i = [], head.end()
        for _ in range(arity):
            group = _brace_group(text, i)
            if group is None:
                break
            i, contents = group
            args.append(contents)
        if len(args) == arity:
            yield SICall(head['macro'], head['opts'] or '', args, head.start(), text)

#: `\text{...}` and friends inside a unit argument: text wrapped in a macro is still text, and
#: siunitx refuses it exactly as it refuses bare text. `chem/01/zaklínač` writes
#: `\qty{522}{\text{ľudí}}` and the Slovak solutions target would not compile because of it.
RE_TEXT_WRAPPER = re.compile(r'\\(?:text|textrm|mathrm|mathit|mbox)\{[^{}]*\}')


#: A macro name, and a brace group. Removing both from a unit argument leaves whatever siunitx
#: would have to read as literal text.
RE_MACRO = re.compile(r'\\[a-zA-Z]+')
RE_BRACES = re.compile(r'[{}]')


def literal_unit(argument):
    r"""
    Whether a unit argument is text rather than units.

    `core/latex/siunitx.tex` sets `forbid-literal-units = true`, so any of these is a hard error
    unless the call passes `forbid-literal-units=false`.

    Three shapes, and the third is why this is not just "does it contain a backslash":

        km                      bare text
        \text{ľudí}              text wrapped in a macro -- still text
        rok\tothe{-1}            text *mixed with* a real macro

    A genuine unit argument is macros all the way down, so strip the macro names and the braces and
    see whether any letters are left. `chem/01` had one of each of the last two, and both of them
    kept its solutions from compiling.
    """
    if RE_TEXT_WRAPPER.search(argument):
        return True
    remainder = RE_BRACES.sub('', RE_MACRO.sub('', argument))
    return any(c.isalpha() for c in remainder)

#: `\\` is a row break. Followed by letters it is a row break plus the letters, set in maths
#: italic -- `\\QQText{és}` typesets "QQText".
RE_DOUBLE_MACRO = re.compile(r'(?<!\\)\\\\([A-Za-z]{2,})')

#: A markdown figure with an attribute block.
RE_FIGURE = re.compile(r'!\[[^\]]*\]\((?P<file>[^)]+)\)')

MATH_MACROS_WITH_TEXT = re.compile(r'\\(?:text|QQText|QText|operatorname)\{[^{}]*\}')


def strip_maths_whitespace(s):
    """
    Whitespace removed everywhere except inside `\\text{}`-like macros, where it is real text.

    TeX ignores whitespace in maths mode entirely, so `\\frac{1}{2^nk}` and `\\frac{1}{2^n k}` are
    the same equation and a body spread over twelve lines is the same as one on two.
    """
    out, last = [], 0
    for m in MATH_MACROS_WITH_TEXT.finditer(s):
        out.append(re.sub(r'\s+', '', s[last:m.start()]))
        out.append(m[0])
        last = m.end()
    out.append(re.sub(r'\s+', '', s[last:]))
    return ''.join(out)


def ignored(unit, check_id):
    """
    Whether a problem opts out of a check, via `audit: {ignore: [...]}` in its meta.

    Needed because some findings are the point of the problem: `23/grammar-nazi` is deliberately
    misspelled, and `23/bats`, `27/escalator` and `28/john-doe` have invented units.
    """
    if not unit.meta:
        return False
    spec = unit.meta.get('audit') or {}
    return check_id in (spec.get('ignore') or [])


def blocks_of(text):
    """Display blocks, or nothing at all if the file's delimiters cannot be trusted."""
    if RE_DELIMITER_INDENTED.search(text):
        return []
    return list(RE_BLOCK.finditer(text))


#: A delimiter indented by one to three spaces. Pandoc accepts it, but every tool that anchors on
#: `^$$` then pairs one block's *closing* delimiter with the next block's opener and treats the
#: prose between them as maths. Found in `21/split-capacitor/hu` and `27/pendula/hu`, where it had
#: silently kept the latter unhoistable; a first attempt at re-indenting turned two Hungarian
#: paragraphs into a verbatim block because of it.
#:
#: `RE_BLOCK` tolerates the indentation now and pairs such a file correctly, so this is no longer
#: about *this* audit. It stays an error, and `blocks_of` still refuses the file, because the
#: line-oriented `$${` rewrite in `convertor.py:pre_regexes` is downstream and does anchor -- and
#: because a file whose delimiters are a space out wants fixing rather than auditing around. One
#: file in the repository has it, `pool/star-grenade/answer.md`, and `pool` is its own project.
RE_DELIMITER_INDENTED = re.compile(r'^[ ]{1,3}\}?\$\$', re.MULTILINE)


def line_of(text, offset):
    return text.count('\n', 0, offset) + 1


# --- metadata ---------------------------------------------------------------

@check('meta-missing', 'error', 'No meta.yaml at all')
def meta_missing(sources):
    for unit in sources.unit_list:
        # A unit with no directory at all is `listed-missing`'s business; saying it has no
        # meta.yaml would be true and misleading in the same breath.
        if unit.exists and unit.meta_raw is None:
            yield Finding('meta-missing', 'error', 'the problem has no meta.yaml', unit.path)


@check('meta-empty', 'error', 'meta.yaml is empty')
def meta_empty(sources):
    for unit in sources.unit_list:
        if unit.meta_raw is not None and not unit.meta_raw.strip():
            yield Finding('meta-empty', 'error', 'meta.yaml is a zero-byte file', unit.path)


@check('meta-unparseable', 'error', 'meta.yaml does not parse')
def meta_unparseable(sources):
    for unit in sources.unit_list:
        if unit.meta_error:
            yield Finding('meta-unparseable', 'error', unit.meta_error, unit.path, 'meta.yaml')


@check('scope-meta-unparseable', 'error', "the scope's own meta.yaml does not parse")
def scope_meta_unparseable(sources):
    """
    The volume's meta, as against a problem's -- and the one whose loss is *silent*.

    A unit's broken meta is reported by `meta-unparseable` above and shows up everywhere: no
    values, no tags, no authors. The scope's does the opposite. `problems:` in it is the running
    order, so losing it empties `rank`, which makes every `Unit.order` `None`, which makes
    `unit-unlisted` return early ("nothing to be unlisted against"), `listed-missing` report
    nothing and the page fall back to alphabetical without saying it has. The volume then reads
    **clean** -- the one answer an auditor must never give for a file the build would refuse.

    An *absent* scope meta is not this and is not reported: seminar and scholar scopes have
    none, and a volume that has not got one yet is a different thing from one whose meta is
    broken. `read_scope` tells the two apart and only fills `scope_meta_error` for the second.
    """
    if sources.scope_meta_error:
        yield Finding('scope-meta-unparseable', 'error', sources.scope_meta_error,
                      None, 'meta.yaml')


@check('meta-invalid', 'error', 'meta.yaml fails its schema', modules=('naboj',))
def meta_invalid(sources):
    # Lazily, because `core` importing `modules` is backwards and only this check needs it.
    from modules.naboj.builder.renderer import NabojStandaloneContext
    for unit in sources.unit_list:
        if unit.meta is None:
            continue                        # already reported by one of the three above
        try:
            NabojStandaloneContext._schema.validate(unit.meta | {'id': unit.name})
        except Exception as e:
            yield Finding('meta-invalid', 'error', str(e).splitlines()[-1][:160],
                          unit.path, 'meta.yaml')


#: What the repo writes when nobody is recorded. Not a name, so not an author.
UNRECORDED = {'?', ''}


def recorded_names(authors, role):
    """The real names in one role, with the explicit-unknown marker filtered out."""
    return [str(n) for n in (authors.get(role) or []) if str(n).strip() not in UNRECORDED]


@check('authors-empty', 'warning', 'Nobody recorded as an author', modules=('naboj',))
def authors_empty(sources):
    for unit in sources.unit_list:
        if not unit.meta:
            continue
        authors = unit.meta.get('authors')
        if isinstance(authors, dict) and not any(recorded_names(authors, role) for role
                                                 in ('idea', 'problem', 'solution')):
            yield Finding('authors-empty', 'warning', 'nobody is recorded in any of the three '
                                                     'roles', unit.path)


@check('author-placeholder', 'warning', 'A placeholder where a name belongs',
       modules=('naboj',))
def author_placeholder(sources):
    for unit in sources.unit_list:
        if not unit.meta:
            continue
        authors = unit.meta.get('authors')
        if not isinstance(authors, dict):
            continue
        for role, names in authors.items():
            for name in (names if isinstance(names, list) else [names]):
                # `?` is the repo's explicit-unknown marker, counted by `authors-empty`;
                # these would each be typeset as somebody's name
                if str(name).strip().lower() in ('unknown', '-', 'n/a', 'tbd', 'todo'):
                    yield Finding('author-placeholder', 'warning',
                                  f"authors.{role} holds {name!r}, which would be typeset as a "
                                  f"person's name", unit.path)


#: The two tags a sweep can apply without reading the problem: both say where a given *is*
#: rather than what the problem is about, and both were applied mechanically, to every problem
#: whose statement prints a figure. So neither is evidence that anybody has tagged this problem,
#: and `tags-empty` goes on asking. Every other tag in the vocabulary -- `creative` and `troll`
#: as much as `kinematics` -- was chosen by a person looking at the problem, and counts.
MECHANICAL_TAGS = frozenset({'from-picture', 'from-graph'})


@check('tags-empty', 'warning', 'No tags', modules=('naboj',))
def tags_empty(sources):
    for unit in sources.unit_list:
        if not unit.meta:
            continue
        tags = unit.meta.get('tags') or []
        if not tags:
            yield Finding('tags-empty', 'warning', 'the problem is untagged', unit.path)
        elif set(tags) <= MECHANICAL_TAGS:
            yield Finding('tags-empty', 'warning',
                          'the only tags say where the problem\'s data is, not what it is about',
                          unit.path)


@check('tag-unknown', 'warning', 'A tag outside the vocabulary', modules=('naboj',))
def tag_unknown(sources):
    from modules.naboj.builder.renderer import VALID_TAGS
    # **Chemistry is reported per problem like everything else.** There used to be a branch here
    # that collapsed a whole chemistry scope into one scope-level finding, on the stated grounds
    # that "`VALID_TAGS` is physics" and every chemistry tag would therefore be reported. That
    # premise was removed when the vocabulary gained its chemistry half -- `inorganic`,
    # `organic`, `physical-chemistry`, `biochemistry`, `stoichiometry`, `molar-mass`,
    # `concentration`, `acid-base`, `redox` -- and the branch stayed. It was dormant only
    # because no chemistry problem carries a tag yet; the first one to be tagged would have
    # suppressed every per-problem finding for the competition and printed something false.
    #
    # A `core` check matching a Náboj competition by string prefix was the other half of why it
    # was wrong, and that goes with it.
    for unit in sources.unit_list:
        for tag in (unit.meta or {}).get('tags') or []:
            if tag not in VALID_TAGS:
                yield Finding('tag-unknown', 'warning', f"{tag!r} is not in VALID_TAGS", unit.path)


# --- paragraphs around display maths ----------------------------------------

#: A display reference on a line of its own: `(§ eq.foo|disp('.') §)`, `|dispd`, `|align(',')`.
#: Anchored at column 0, like `RE_BLOCK`. An indented display sits inside a list item, where the
#: next bullet is the break and the paragraph rule does not apply -- `28/tetristor` writes six of
#: them that way. No source indents a *reference* today; matching one would invent a finding.
RE_DISPLAY_REF = re.compile(
    r"^\(§\s*eq\.\w+\s*\|\s*(?:"
    r"(?:disp|align)(?:\((?P<arg>[^)]*)\)|(?P<suf>[dcsqe]))?"
    #: `arr` always takes a column spec, so its punctuation is the *second* argument, if any.
    r"|arr(?P<asuf>[dcsqe])?\((?P<aarg>[^)]*)\)"
    r")\s*§\)[ \t]*$", re.MULTILINE)

#: `|dispd` and friends bind their punctuation in the name.
_PUNCT_SUFFIX = {'d': '.', 'c': ',', 's': ';', 'q': '?', 'e': '!'}


def reference_punctuation(m) -> str:
    """
    The terminal punctuation a display reference asks for, from either spelling.

    Read off one match of `RE_DISPLAY_REF` or `RE_DISPLAY_TAIL`, which share these groups. The
    `arr` family is why this is a function rather than a group: `arr` always takes a column
    spec, so its punctuation is the *second* argument where every other filter's is the first,
    and a second copy of that rule is a second thing to get wrong.
    """
    if m.group('asuf') or m.group('suf'):
        return _PUNCT_SUFFIX[m.group('asuf') or m.group('suf')]
    if m.group('aarg') is not None:
        args = [a.strip().strip('\'"') for a in m.group('aarg').split(',')]
        return args[1] if len(args) > 1 else ''
    return (m.group('arg') or '').strip().strip('\'"')

SENTENCE_ENDERS = frozenset('.?!')

#: Markdown wants a blank line before each of these however the sentence is going, so a break
#: after a comma is correct here and must not be reported.
RE_NEEDS_OWN_PARAGRAPH = re.compile(
    r'^[ \t]*(?:[-*+][ \t]|\d+[.)][ \t]|!\[|#|\$\$|\(§\s*(?:eq|pictures)\.)')


#: A line that is nothing but `\end{…}`. `display_blocks` steps over these to find the stop.
RE_ENVIRONMENT_CLOSE = re.compile(r'^[ \t]*\\end\{[A-Za-z*]+\}[ \t]*$')


def display_blocks(text):
    """
    Every display block, as (index of its last line, terminal punctuation, indented?).

    `indented` is what keeps the paragraph rule off a block inside a list item, where the next
    bullet is the break. It used to come for free from `RE_BLOCK` being blind to an indented
    delimiter; now that the regex sees one, the exemption has to be stated.

    Both spellings: a literal `$$ … $$`, whose punctuation is the last character of its body,
    and a `(§ eq.x|disp('.') §)` reference, whose punctuation is in the filter.

    A body that closes an environment of its own -- `\\end{array}`, which is where a literal
    array puts its last line -- hides the stop one line further up, because in an array the
    terminal punctuation has to sit *inside* the final cell: after `\\end{array}` it would float
    at the array's vertical centre, beside the middle row. So closing lines are stepped over.
    """
    text.splitlines()
    for m in blocks_of(text):
        body = [l for l in m.group('body').splitlines() if l.strip()]
        while body and RE_ENVIRONMENT_CLOSE.match(body[-1]):
            body.pop()
        last = body[-1].rstrip() if body else ''
        punct = last[-1] if last and last[-1] in ',.;?!' else ''
        yield line_of(text, m.end()) - 1, punct, bool(m['indent'])
    # a *reference* is anchored at column 0 by `RE_DISPLAY_REF`, so it is never the indented case
    for m in RE_DISPLAY_REF.finditer(text):
        # `arr('rclcl')` or `arr('rclcl', '.')` -- the columns come first, never the stop.
        yield line_of(text, m.start()) - 1, reference_punctuation(m), False


@check('display-paragraph', 'warning',
       'A display block agrees with its punctuation about ending the paragraph')
def display_paragraph(sources):
    """
    A display equation ending in a full stop ends the sentence, so a paragraph starts after it and
    a blank line follows. One ending in a comma, a semicolon or nothing does not, so the prose
    continues on the next line with no blank between.

    Which half is wrong is not for a check to decide: `(§ eq.x|disp('.') §)` followed straight
    away by a lowercase `kde` may be a missing blank line or a full stop that wanted to be a
    comma. The message says what it sees and leaves the choice to whoever knows the sentence.

    End of file exempts the rule -- nothing can follow -- as does a next line Markdown would
    demand a blank before anyway: a list item, a figure, a heading or another display, and so
    does a block indented inside a list item, where the next bullet is the break.
    """
    for unit in sources.unit_list:
        # A mirrored translation is one set of bytes reached by two names; reporting the same line
        # once per language would have volume 27's 81 links doubling most of its findings.
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if place in seen:
                continue
            seen.add(place)
            lines = text.splitlines()
            for end, punct, indented in display_blocks(text):
                if indented:
                    continue                                    # inside a list item
                if end + 1 >= len(lines) or not any(l.strip() for l in lines[end + 1:]):
                    continue                                    # nothing follows
                blank = not lines[end + 1].strip()
                ends_sentence = punct in SENTENCE_ENDERS
                if ends_sentence == blank:
                    continue                                    # agrees
                following = next(l for l in lines[end + 1:] if l.strip())
                if not ends_sentence and RE_NEEDS_OWN_PARAGRAPH.match(following):
                    continue                                    # Markdown needs the break
                if ends_sentence:
                    message = (f"ends with `{punct}` but no paragraph break follows; "
                               f"either the blank line is missing or the `{punct}` wanted to be a comma")
                else:
                    shown = f"`{punct}`" if punct else "no punctuation"
                    message = (f"ends with {shown} but a paragraph break follows; "
                               f"either the blank line is spurious or the sentence wanted a full stop")
                yield Finding('display-paragraph', 'warning', message,
                              unit.path, unit.label(lang, name), end + 1)


#: The same reference as `RE_DISPLAY_REF`, but keeping whatever follows it instead of insisting
#: there is nothing. The two cannot be one pattern: `display-paragraph` asks a question about the
#: *next* line and so has to know it is looking at a display standing alone, which is exactly
#: what this one is looking for the absence of. That is also why these sites were invisible --
#: a trailing stop took the block out of the other check's sight entirely.
RE_DISPLAY_TAIL = re.compile(
    r"^[ \t]*\(§\s*eq\.\w+\s*\|\s*(?:"
    r"(?:disp|align)(?:\((?P<arg>[^)]*)\)|(?P<suf>[dcsqe]))?"
    r"|arr(?P<asuf>[dcsqe])?\((?P<aarg>[^)]*)\)"
    r")\s*§\)(?P<tail>.*)$", re.MULTILINE)

#: Punctuation and nothing else.
RE_ONLY_PUNCTUATION = re.compile(r'^[.,;:!?]+$')


@check('display-trailing-text', 'error',
       'A display reference has nothing after it that contradicts its own punctuation')
def display_trailing_text(sources):
    """
    `(§ eq.x|disp('.') §)` expands to a whole `$$ … $$ {#eq:…}` block, and the filter ends its
    output with a newline -- so whatever is written after the closing `§)` begins the line below
    the label. That is the fact the whole check turns on, and it was measured rather than
    assumed, because it makes two shapes that look alike behave completely differently:

    - **A stop, and nothing else.** `(§ eq.h1|disp('.') §).` puts a lone `.` on the line after
      the label, inside the same paragraph as the display, and the page prints a dot floating
      under the equation. `disp('.')` has already set that stop *inside* the block, so it is a
      duplicate as well as a stray one. Seven sites, all in a single language of their problem,
      which is the shape of a translator punctuating the sentence by hand because that is what
      prose looks like everywhere else in the file. A `|disp` with no argument followed by a
      comma is the same finding and the opposite fix -- the mark belongs *in* the filter -- so
      the message names whichever applies.
    - **Prose, after a display that has already ended the sentence.** `(§ eq.alpha|dispd §)
      sein.` sets `α = 30°.` and then the word `sein.` below it: a full stop in the middle of a
      sentence, and a second one at its real end. German's separable verbs are where this shows
      up -- `29/curveball` and `29/drenched/de` both park the particle after the display -- and
      the fix is to drop the filter's argument, not to move the word.

    **Prose after a display that did not end the sentence is correct and is not reported.**
    `22/hop` writes `(§ eq.vxvvxgd|disp(',') §) amelynek két megoldása van.` and renders a comma,
    a line break and the clause, which is exactly a sentence carrying on round a display;
    `pool/bouncy-l` chains three displays and two connectives on one line and renders all five
    correctly. The first version of this check reported those three as "text lands on the label
    line, not in a paragraph", which is false -- the renders are byte-identical whichever way
    the source is written, and that is the only thing that settles it.

    One tail is exempt outright: a `]`, which closes a construct the display is *inside* rather
    than being left over after it. `28/a12-speed` puts a display in an inline footnote in five
    languages, and the bracket is the footnote's own.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if place in seen:
                continue
            seen.add(place)
            for m in RE_DISPLAY_TAIL.finditer(text):
                tail = m.group('tail').strip()
                if not tail or tail.startswith(']'):
                    continue
                written = reference_punctuation(m)
                if RE_ONLY_PUNCTUATION.match(tail):
                    message = (f"`{tail}` after the display prints as a stray mark under the "
                               + (f"equation; the block already ends with `{written}`"
                                  if written and written in ',.;?!'
                                  else "equation; the punctuation belongs inside the filter, "
                                       f"as `disp('{tail[0]}')`"))
                elif written in SENTENCE_ENDERS:
                    message = (f"the display ends the sentence with `{written}` and then "
                               f"{tail[:30]!r} carries it on; the stop belongs after those "
                               f"words, so the filter should take none")
                else:
                    continue                    # a sentence carrying on round a display
                yield Finding('display-trailing-text', 'error', message,
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


# --- translated words -------------------------------------------------------

#: `(§ i18n.andw §)`, `(§ i18n.words['and'] §)` and `(§ words.air §)` -- the three spellings a
#: source can ask for a translated word by.
RE_I18N_WORD = re.compile(r"\(§\s*i18n\.(?:words\[[\'\"](?P<sub>\w+)[\'\"]\]|(?P<attr>\w+))")
RE_UNIT_WORD = re.compile(r"\(§\s*words\.(?P<term>\w+)")

#: Mirrors `core.builder.renderer.JINJA_KEYWORDS`: those words are reached with a `w` suffix
#: because `i18n.and` will not parse. Everything else is spelled as written.
_KEYWORD_SUFFIXED = frozenset({
    'and', 'or', 'not', 'if', 'else', 'elif', 'in', 'is', 'for', 'true', 'false', 'none',
})

#: Keys of the locale itself, which `i18n.<name>` reaches before any word lookup happens.
_LOCALE_KEYS = frozenset({'id', 'full', 'native', 'locale', 'quotes', 'cref', 'words', 'rtl',
                          'siunitx'})


def _i18n_words(lang):
    """The `words:` a language defines, or None if there is no such locale file."""
    from core import i18n as core_i18n
    locale = core_i18n.languages.get(lang)
    if locale is None:
        return None
    return (locale.as_dict().get('words') or {})


@check('word-missing', 'error', 'A translated word the language does not define')
def word_missing(sources):
    """
    A word a source asks for and its language has not got.

    The renderer boxes the word in red and carries on to the end of the render, so the booklet
    still builds with every hole marked -- and then fails, so nobody ships it. That box alone was
    never the safety net: volume 19 printed `Missing file …onion…!` on page 42 in every language
    for years while `make` stayed green, and the output already carries some 1500 such boxes, so
    one more does not stand out.

    This check is the half that does not need a render. It reads the sources, so it finds the gap
    before a build is attempted and in every language at once, which is what an editor wants; the
    render's own failure is what stops a gap reaching a PDF.

    A problem's own words live in `<lang>/words.yaml` and the recurring ones in
    `core/i18n/<lang>.yaml`, so the two halves below name different files to fix. A words file
    that exists and does not parse is reported too, and separately: unreadable and absent look
    identical from the render -- every term boxed -- and want opposite fixes.
    """
    for unit in sources.unit_list:
        for lang, problem in sorted(unit.word_errors.items()):
            yield Finding('word-missing', 'error',
                          f"`{lang}/{words.WORDS_FILE}` could not be read: {problem}",
                          unit.path, f"{lang}/{words.WORDS_FILE}", None)
        for lang, name, text in unit.files():
            if not lang:
                continue                    # shared file: no one language to resolve against
            defined = _i18n_words(lang)
            if defined is None:
                continue                    # not a language we carry a locale for
            for m in RE_I18N_WORD.finditer(text):
                term = m.group('sub') or m.group('attr')
                if m.group('attr') and term in _LOCALE_KEYS:
                    continue                # `i18n.full` is locale data, not a word
                if m.group('attr') and term.endswith('w') and term[:-1] in _KEYWORD_SUFFIXED:
                    term = term[:-1]
                if term not in defined:
                    yield Finding('word-missing', 'error',
                                  f"`{term}` has no {lang} translation in core/i18n/{lang}.yaml",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))
            for m in RE_UNIT_WORD.finditer(text):
                term = m.group('term')
                if term not in unit.words.get(lang, {}):
                    yield Finding('word-missing', 'error',
                                  f"`{term}` is not in {lang}/{words.WORDS_FILE}",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('words-in-meta', 'error', 'A `words:` block left in a meta')
def words_in_meta(sources):
    """
    A meta still carrying the `words:` key, which now lives in `<lang>/words.yaml`.

    The schema already refuses it -- `StandaloneContext._schema` does not list the key, and it is
    strict -- so this never reaches a render. It is here because the schema's message names the
    key and not the cure, and because `meta-invalid` reports the whole meta as broken when the
    only thing wrong with it is a block in the wrong file.

    The term list comes along in the message, since the fix is mechanical: one line per term in
    each language's file, and the language key drops out because the directory carries it.
    """
    for unit in sources.unit_list:
        block = (unit.meta or {}).get('words')
        if not isinstance(block, dict) or not block:
            continue
        terms = ', '.join(f"`{term}`" for term in sorted(block))
        yield Finding('words-in-meta', 'error',
                      f"{terms} belong in `<lang>/{words.WORDS_FILE}`, one flat `term: text` "
                      f"per language, not in `words:` here",
                      unit.path, 'meta.yaml',
                      line_of(unit.meta_raw or '', (unit.meta_raw or '').find('\nwords:') + 1))


#: The elements, so that a chemical formula can be told from a camelCase word. `m_NaCl` and
#: `n_KMnO4` are symbol-and-formula and must stay spelled that way; `mNaCl` is the same name with
#: the underscore missing, and is the thing this check is for.
ELEMENTS = frozenset("""
H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr
Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm
Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No
Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og""".split())

#: Quantities whose own name carries a capital in the middle. Not symbols with an index -- these
#: are how the quantity is written, in every textbook and on every page of `chem`.
STANDARD_NAMES = frozenset({'pH', 'pOH', 'pKa', 'pKs'})

#: One element and its count, used to read a formula segment left to right.
RE_FORMULA_TOKEN = re.compile(r'[A-Z][a-z]?\d*')

#: Leibniz notation: `dB`, `dT2`, the `d` of a differential followed by the symbol it differentiates.
RE_DIFFERENTIAL = re.compile(r'^d[A-Z][a-z]?\d*$')

#: A lowercase letter running straight into a capital -- `tempAir`, `mPerson` -- and the one shape
#: that has no lowercase to run into one: a single-letter symbol followed by a capitalised word,
#: `KApprox`. A digit before a capital is *not* a hump: `M2O` and `2I` are notation.
#:
#: **Nor is a capital that ends the segment**, which is why the hump needs a character after it.
#: A key is a variable name, so a short index rides on its symbol rather than being separated
#: from it -- `v0`, `Tv`, `tA`, `deltaT`, the same way `v_0` is set as a subscript -- and the
#: underscore is kept for an index that is a *word*: `m_person`, `T_air`, `centroid_x`. The two
#: are told apart by where the capital falls: `deltaT` ends on its index and `tempAir` does not.
RE_HUMP = re.compile(r'[a-z][A-Z](?=.)')
RE_CAP_HEAD = re.compile(r'^[A-Z](?=[A-Z][a-z]{2})')


def is_formula(segment):
    """`NaCl`, `KMnO4`, `CaOH2`, `H2O` -- two or more element symbols with optional counts."""
    if not segment or not segment[0].isupper():
        return False
    tokens, i = [], 0
    while i < len(segment):
        m = RE_FORMULA_TOKEN.match(segment, i)
        if not m:
            return False
        tokens.append(m.group())
        i = m.end()
    return len(tokens) >= 2 and all(t.rstrip('0123456789') in ELEMENTS for t in tokens)


def is_camel_case(name):
    """
    Whether a content key is camelCase rather than this repository's `symbol_subscript`.

    Each underscore-separated segment is judged on its own, because the cure for `mNaCl` is
    `m_NaCl` -- the formula is not the defect, the missing underscore is.
    """
    for segment in name.split('_'):
        if segment in STANDARD_NAMES or RE_DIFFERENTIAL.match(segment) or is_formula(segment):
            continue
        if RE_HUMP.search(segment) or RE_CAP_HEAD.match(segment):
            return True
    return False


#: The mappings whose keys an author types and then writes again at every call site.
NAMED_MAPPINGS = ('values', 'derived', 'eq', 'blocks', 'pictures')


@check('camelcase-key', 'warning', 'A camelCase key in a meta')
def camelcase_key(sources):
    r"""
    `values:`, `derived:`, `eq:`, `blocks:` and `pictures:` are named in `symbol_subscript`, never
    in camelCase: `m_person`, not `mPerson`; `T_air`, not `tempAir`; `belt_solution`, not
    `beltSolution`. A key is also a label -- `eq:` and `pictures:` keys become `{#eq:<pid>:<key>}`
    and `{#fig:<pid>:<key>}` -- so the spelling is read by whoever writes a crossref too.

    Four shapes look like this and are not, and each is quiet by name rather than by accident:

    - **a chemical formula after its symbol.** `m_NaCl`, `n_KMnO4`, `V_H2O`, `M_CaOH2`. The capital
      is the element's, and lowercasing it would spell a different substance. Only a segment that
      reads as two or more element symbols is exempt, so `mNaCl` -- the same name with the
      underscore missing -- is still reported, and the fix is the underscore.
    - **a quantity whose name carries the capital**: `pH`, `pOH`, `pKa`, `pKs`.
    - **a differential**: `dB_dt` is dB/dt and `d_W_dF` is two of them.
    - **a symbol carrying a short index**, which is the whole of `RE_HUMP`'s trailing `(?=.)`:
      `v0`, `Tv`, `tA`, `pV`, `deltaT`, `etaJ`. A key is a variable name and an index of one
      character rides on its symbol, the way the subscript does on the page. An index that is a
      *word* keeps the underscore -- `m_person`, `T_air`, `centroid_x` -- and the capital's
      position is what tells them apart: `deltaT` ends on its index, `tempAir` carries on past it.

    A digit before a capital is not a hump at all -- `M_M2O` is an unknown metal's oxide and
    `rel_2I` a coefficient -- so neither reaches the test.
    """
    for unit in sources.unit_list:
        meta, raw = unit.meta or {}, unit.meta_raw or ''
        for mapping in NAMED_MAPPINGS:
            block = meta.get(mapping)
            if not isinstance(block, dict):
                continue
            for key in block:
                if not isinstance(key, str) or not is_camel_case(key):
                    continue
                offset = raw.find(f'\n  {key}:')
                yield Finding('camelcase-key', 'warning',
                              f"`{mapping}.{key}` is camelCase; this repository names a key "
                              f"`symbol_subscript`",
                              unit.path, 'meta.yaml',
                              line_of(raw, offset + 1) if offset >= 0 else None)


# --- maths ------------------------------------------------------------------

#: What a flattened booklet leaves behind. The decode of `NN.pdf` recovers characters but loses
#: two-dimensional structure, so a radical's vinculum, a vector's arrow and an implication arrow
#: each arrive as their own token with nothing under them. Every one of these still typesets --
#: `\sqrt{}` sets a lone radical sign and `\vec{}` an accent over nothing -- so the build stays
#: green and the page is quietly wrong, which is exactly the failure this repository fears.
RE_DECODE_DAMAGE = re.compile(
    r'\\(?:sqrt|vec|overrightarrow|dfrac|frac)\{\}'      # a group the radicand fell out of
    r'|(?<!\w)-\\rightarrow(?!\w)'                     # the arrow of a vector, on its own
    r'|\\errorMessage'                                  # the drafter's own unread-formula marker
)


@check('decode-damage', 'error', 'A fragment the booklet decode left behind')
def decode_damage(sources):
    """
    Every one of these typesets, which is the point of checking for them: an empty `\\sqrt{}` is a
    radical sign over nothing and `-\\rightarrow` is a minus followed by an arrow, so `make` stays
    green and no overfull box is reported. They are found by reading the page, and once found they
    should never come back.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if (place, name) in seen:
                continue
            seen.add((place, name))
            for m in RE_DECODE_DAMAGE.finditer(text):
                yield Finding('decode-damage', 'error',
                              f'`{m.group(0)}` is a fragment of the line above or below it; read '
                              f'the booklet page and put it back where it belongs',
                              unit.path, place, line_of(text, m.start()))


@check('delimiter-indented', 'error', 'A display delimiter is indented')
def delimiter_indented(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_DELIMITER_INDENTED.finditer(text):
                yield Finding('delimiter-indented', 'error',
                              'pandoc accepts it, but it mis-pairs every delimiter after it for '
                              'anything anchored on `^$$`, so the prose between two blocks reads '
                              'as maths',
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('dollar-unpaired', 'error', 'Inline $ delimiters do not pair up')
def dollar_unpaired(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            stripped = re.sub(r'\\\$|\$\$', '', text)
            if stripped.count('$') % 2:
                # point at the offending line, which is the one with an odd count
                for i, line in enumerate(text.splitlines(), 1):
                    if re.sub(r'\\\$|\$\$', '', line).count('$') % 2:
                        yield Finding('dollar-unpaired', 'error',
                                      'from here on, maths and text are swapped',
                                      unit.path, unit.label(lang, name), i)
                        break


@check('left-right-unbalanced', 'error', r'\left without \right')
def left_right_unbalanced(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            left, right = len(RE_LEFT.findall(text)), len(RE_RIGHT.findall(text))
            if left != right:
                yield Finding('left-right-unbalanced', 'error',
                              f"{left} \\left against {right} \\right; xelatex stops with "
                              f"'Missing \\right. inserted'",
                              unit.path, unit.label(lang, name))


@check('block-indent', 'warning', 'A display block is not indented by four')
def block_indent(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in blocks_of(text):
                lines = [l for l in m['body'].split('\n') if l.strip()]
                if not lines:
                    continue
                # A display written on one line -- `$$L - \sqrt{…} = ….$$` -- has no body line
                # to indent, so the question does not apply to it. It cannot be hoisted
                # byte-neutrally either, but saying `indented by 0` about a block with no body
                # of its own is an answer to a question nobody asked: 55 of the 57 this check
                # found when `RE_BLOCK` learnt to see them were this shape, `20/flea` and
                # `20/rappel` above all. `break` is the newline after the opening `$$`, which is
                # what tells the two apart -- a block whose body happens to be a single line of
                # maths still has one, and is still measured.
                if m['break'] is None:
                    continue
                least = min(len(l) - len(l.lstrip(' ')) for l in lines)
                # `disp` indents by four from wherever its own tag sits, so a display inside a
                # list item is right at eight -- four for the list, four for `disp`. Measured
                # against a literal four this reported every one of them.
                want = len(m['indent'].expandtabs(4)) + 4
                if least != want:
                    yield Finding('block-indent', 'warning',
                                  f"indented by {least} where its delimiter asks for {want}; "
                                  f"`MathObject.disp` re-indents by exactly four from its own "
                                  f"tag, so this block cannot be hoisted byte-neutrally",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('aligned-shorthand', 'warning', r'$${ … }$$ where \begin{aligned} is meant')
def aligned_shorthand(sources):
    r"""
    The `$${ … }$$` shorthand, which is on its way out.

    It is a custom extension: no Markdown reader knows it, and it only works because
    `Convertor.pre_regexes` rewrites the two delimiters into `\begin{aligned}` and `\end{aligned}`
    with a pair of per-line regexes on the way to pandoc. Two more lines of local dialect for a
    form that `\begin{aligned}` says in standard LaTeX, and the rewrite is line-oriented, so it is
    fragile in exactly the ways a line-oriented rewrite always is.

    **The fix is to hoist it, not to rewrite it in place.** The block moves into `eq:` and the
    source calls `(§ eq.<key>|align('.') §)`; `MathObject` writes the longhand, which is exactly
    what the rewrite was producing. Writing `\begin{aligned}` into the source by hand trades one
    local dialect for a block that is still a per-language copy -- the duplication this repository
    spends most of its effort removing. A block that stays in the source stays as `$${ … }$$`.

    So a finding is a file to hoist, not a file that fails, and the rewrite regexes stay until the
    last of them is gone.

    **Only a block that already carries a `{#eq:…}` label can go**, because the key becomes the
    label: hoisting an unlabelled one would *give* a solution's display a number it did not have,
    which renumbers everything after it. Those wait on `solution-unlabelled`, which is the check
    that asks whether they should have been numbered in the first place.

    This check used to say the opposite -- it reported `\begin{aligned}` and asked for `$${`.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in blocks_of(text):
                if m['open']:
                    label = RE_LABEL.search(m['tail'] or '')
                    key = label['name'].split(':', 1)[-1] if label else None
                    how = (f"hoist it into `eq:` as `{key}` and call `(§ eq.{key}|align('.') §)`"
                           if key and RE_EQ_KEY.match(key)
                           else 'it carries no `{#eq:…}` label, so hoisting it would give it a '
                                'number; label it first, or leave it')
                    yield Finding('aligned-shorthand', 'warning',
                                  f'the `$${{ … }}$$` shorthand is deprecated -- {how}',
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('double-backslash-macro', 'error', r'\\ immediately followed by a macro name')
def double_backslash_macro(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_DOUBLE_MACRO.finditer(text):
                yield Finding('double-backslash-macro', 'error',
                              f"`\\\\{m[1]}` is a row break followed by the letters {m[1]!r}, set "
                              f"in maths italic",
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


# --- labels and references --------------------------------------------------

@check('label-schema', 'warning', 'A label outside <kind>:<problem>:<label>',
       modules=('naboj',))
def label_schema(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_LABEL.finditer(text):
                label = m['name']
                if label == unit.name or label.startswith(f'{unit.name}:'):
                    continue
                yield Finding('label-schema', 'warning',
                              f"`{m['kind']}:{label}` does not name this problem; an `eq:` key is "
                              f"taken from the label, so the equation cannot be hoisted",
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('reference-dangling', 'error', 'A crossref resolving to nothing',
       modules=('naboj',))
def reference_dangling(sources):
    # A hoisted equation defines its label in `meta.yaml`, not in any source, so the label set has
    # to include the `eq:` keys -- otherwise every hoisted equation looks like a broken reference.
    labels = set()
    for unit in sources.unit_list:
        for _, _, text in unit.files():
            labels |= {f"{m['kind']}:{m['name']}" for m in RE_LABEL.finditer(text)}
        for key in ((unit.meta or {}).get('eq') or {}):
            labels.add(f'eq:{unit.name}:{key}')
        # And a declared figure, for exactly the same reason: `(§ pictures.cog §)` emits
        # `{#fig:<pid>:cog}` at render time and the source holds no label at all, so without this
        # every `[-@fig:…]` pointing at a converted figure reads as broken. Three did.
        for key in ((unit.meta or {}).get('pictures') or {}):
            labels.add(f'fig:{unit.name}:{key}')
        # The templates emit \label{sec:<problem>:problem} and :solution for every problem, so a
        # section reference to any problem in the scope resolves at build time.
        labels |= {f'sec:{unit.name}:problem', f'sec:{unit.name}:solution'}
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_REF.finditer(text):
                ref = f"{m['kind']}:{m['name']}"
                if ref not in labels:
                    yield Finding('reference-dangling', 'error',
                                  f"`@{ref}` matches no label anywhere in the volume",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))


# --- translations -----------------------------------------------------------

def defines_a_unit(call) -> bool:
    r"""
    Whether this call is a unit being *defined* rather than a quantity being given.

    `\qty[forbid-literal-units=false]{1}{glg}` says "one glg is ...", introducing a unit the
    problem invents. There is no version of the problem where that 1 is a 2, so it is not a
    parameter and extracting it into `values:` would name nothing.

    Narrow on purpose: a magnitude of exactly 1, and the option that marks the unit as invented.
    A real `\qty{1}{\metre}` is still a number the statement gives.
    """
    return 'forbid-literal-units=false' in call.opts and call.magnitudes == ['1']


def magnitudes(text):
    """
    The bare magnitudes in a text, Jinja tags removed. A tag is the same in every language.

    Definitions of invented units do not count -- see `defines_a_unit`. `28/john-doe` introduces
    three units that way and `23/bats` and `27/escalator` two apiece, and counting those held
    their `values` verdict below `ok` over numbers nobody should extract.
    """
    counter = Counter()
    for call in si_calls(RE_TAG.sub('', text)):
        if defines_a_unit(call):
            continue
        # `parse-numbers=false` says the argument is not a number, and the extractor should take
        # it at its word: `20/gases` writes the amount of gas as
        # `\qty[parse-numbers=false]{n_0}{\mole}`, and reading the subscript off it made the two
        # languages that spell the same symbol as bare maths look as though they had lost a zero.
        # Spaces allowed around the `=`: keyval ignores them and 50 sites in the tree write it
        # that way.
        if re.search(r'parse-numbers\s*=\s*false', call.opts):
            continue
        counter.update(call.magnitudes)
    return counter


#: The answer files that hold the answer itself. `answer-extra.md` is prose commentary and lives per
#: language, so a number in it is not necessarily the answer.
ANSWER_FILES = ('answer.md', 'answer-also.md', 'answer-interval.md')


@check('answer-literal', 'warning', 'An answer typed as a number rather than computed',
       modules=('naboj',))
def answer_literal(sources):
    """
    The answer file holds a number that nothing computes.

    An answer is by definition the result of the problem, so it should come from `values:` or
    `derived:` and be printed through a tag. Typed out, it is a second copy of a number the solution
    also states, and the two can drift: `24/diesel` printed `\\qty{950}{...}` in its answer while the
    line above derived it from two densities, so changing a density would have left the answer at 950.

    `value_status` cannot see this -- it reads the statement, to ask whether the numbers the problem
    *gives* are named. This asks whether the number it *produces* is computed.
    """
    for unit in sources.unit_list:
        for name in ANSWER_FILES:
            text = unit.shared.get(name)
            if text is None or not text.strip():
                continue
            if RE_TAG.search(text):
                continue                      # already reads a value
            found = magnitudes(text)
            if found:
                numbers = ', '.join(str(n) for n in sorted(found)[:4])
                yield Finding('answer-literal', 'warning',
                              f"{name} is the literal {numbers}; a computed answer belongs in "
                              f"`derived:` as `result` and prints as `(§ result §)`",
                              unit.path, name)


@check('unit-unlisted', 'error',
       'A problem directory the volume meta does not name', modules=('naboj',))
def unit_unlisted(sources):
    """
    A problem the volume's `problems:` list omits. `ContextVolume` iterates that list, so the
    directory is read by nothing and reaches no PDF -- the problem simply is not in the competition.
    Adding it is not mechanical: it changes what a past round contained and renumbers what follows,
    so this reports and stops there.
    """
    if not sources.listed_order:
        return                      # nothing to be unlisted against
    for unit in sources.unlisted:
        yield Finding('unit-unlisted', 'error',
                      f"not in {sources.scope}/meta.yaml's `problems:`, so it is never built",
                      unit.path)


@check('listed-missing', 'error',
       'The volume meta names a problem that has no directory', modules=('naboj',))
def listed_missing(sources):
    """
    The other direction: the list names a problem that is not there.

    `\\protectedInput` puts a red `Missing file ...!` box in the page, which is exactly right --
    a hole in a booklet should be impossible to miss, not a silent gap. The check earns its keep
    upstream of that: it names the stale entry from the sources, so nobody has to compile a volume
    and read 46 pages to find out. Volume 19 carried `onion` for years after the directory became
    `onion-capacity`.
    """
    for name in sources.missing_from_disk:
        yield Finding('listed-missing', 'error',
                      f"`{name}` is listed in {sources.scope}/meta.yaml but no such directory "
                      f"exists; the page will carry a `Missing file` box in its place")


def _competition_units(module_root, competition):
    """
    Every problem directory of one competition, as `{id: [path, …]}`.

    **The one check that has to look past its own scope**, because a duplicate id is by
    construction in another volume and a scope cannot see one. `core/audit/stale.py` already
    reads outside what it was handed, for the same reason and at the same cost -- a directory
    listing, no file opened. Scoped to the competition and not to the module, because `phys`,
    `chem` and `test` are separate namespaces and `schnitzel` legitimately names a physics
    problem and a chemistry one.

    Dotted directories are skipped at every level, which is what keeps `chem/.pool` out of this
    while it was still dotted and keeps any future scaffolding out of it too.
    """
    found = {}
    for path in (module_root / competition).glob('*/problems/*'):
        relative = path.relative_to(module_root)
        if not path.is_dir() or any(part.startswith('.') for part in relative.parts):
            continue
        found.setdefault(path.name, []).append(relative.as_posix())
    return found


@check('unit-id-duplicate', 'warning',
       'An id that names more than one problem in the competition', modules=('naboj',))
def unit_id_duplicate(sources):
    """
    Two problems with the same directory name, in two volumes of one competition.

    **Nothing is broken today, which is why this is a warning and not an error.** Both problems
    build, each booklet prints its own, and the labels they define -- `{#eq:<pid>:<key>}` and
    `{#fig:<pid>:<key>}` -- are per document, so even those do not collide. What a duplicate
    costs is the ability to *refer* to a problem by a short name, and that is what a document
    which is not a volume has to do: a selection names the problems it contains, and
    `takeoff` is not an answer to which one.

    Five exist. Two are genuine clashes -- `phys/takeoff` in volumes 18 and 27, `chem/spektrofoto`
    in 01 and 03 -- where the older of the pair is the one to rename, since nothing in the corpus
    references either id and a rename is the directory plus one line in the volume's `problems:`.

    The other three are a different thing wearing the same hat, which is why they get their own
    message: `starlight` and `sinking` sit in both `phys/pool` and volume 29, `czechoslovak` in
    both the pool and volume 25. Those are **stale copies left behind when the problem was
    picked** -- the volume copy has languages the pool copy lacks and the texts have drifted
    apart -- and the fix is to remove the pool copy, not to rename anything. A problem picked
    into a volume leaves no copy behind; reuse is by reference.
    """
    competition = pathlib.PurePath(sources.scope).parts[0]
    everywhere = _competition_units(sources.module_root, competition)
    for unit in sources.unit_list:
        name = pathlib.PurePath(unit.path).name
        others = [p for p in everywhere.get(name, []) if p != unit.path]
        if not others:
            continue
        pooled = [p for p in others if 'pool' in pathlib.PurePath(p).parts]
        set_elsewhere = [p for p in others if 'pool' not in pathlib.PurePath(p).parts]
        if sources.is_pool and set_elsewhere:
            # Read from the pool's own page, where the advice is the opposite one: this copy is
            # the stale half, and the one that has shipped stays.
            yield Finding('unit-id-duplicate', 'warning',
                          f"`{name}` has been set as {', '.join(set_elsewhere)}; this pooled copy "
                          f"was left behind when it was picked -- check the two are the same "
                          f"problem and remove this one",
                          unit.path)
        elif pooled and not sources.is_pool:
            yield Finding('unit-id-duplicate', 'warning',
                          f"`{name}` is also {', '.join(pooled)}; a problem picked into a volume "
                          f"leaves no copy in the pool -- check the two are the same problem and "
                          f"remove the pooled one",
                          unit.path)
        else:
            yield Finding('unit-id-duplicate', 'warning',
                          f"`{name}` also names {', '.join(others)}; an id must name one problem "
                          f"across the whole competition, or nothing outside a volume can refer "
                          f"to it -- rename the older of the two",
                          unit.path)


@check('build-orphan', 'warning',
       'A built directory whose source has been renamed or deleted')
def build_orphan(sources):
    r"""
    The third direction, and the only one that is not a question about the sources.

    `listed-missing` reports the meta naming a problem that is not there; this reports what is
    left *under* `build/` and `render/` when the directory goes. No build system can clean up
    after itself here -- a target whose prerequisite has vanished has no rule left to remove it --
    so a rename leaves both mirrors behind for ever.

    Usually that is only clutter. It is a wrong page when the meta still names the unit, because
    `\protectedInput` finds the stale `.tex` and includes it: the booklet goes on printing the
    deleted problem instead of the red `Missing file` box it is owed. Volume 19's `onion` was
    that shape. So this is a warning and `listed-missing` is the error -- together they say both
    halves of what happened.

    **It reads directories outside `source/`**, which no other check here does. The cost is the
    same (a listing, no file opened, nothing written) and the answer degrades the right way: a
    tree that has never been built simply has nothing to report, as `macro-undefined` does
    without its sweep.
    """
    for orphan in stale.orphans(sources):
        # The tail differs because the consequence does. A stale unit is pulled in by
        # `\protectedInput` and prints the problem that was deleted; a stale language is a whole
        # booklet that still builds for a translation nobody has any more.
        consequence = (f"if {sources.scope}/meta.yaml still names it, the booklet is printing "
                       f"this copy" if orphan.kind == 'unit' else
                       "the language documents are pattern rules, so this is enough to build a "
                       "whole booklet from")
        yield Finding('build-orphan', 'warning',
                      f"`{orphan}` has no source directory left -- {orphan.files} "
                      f"file{'' if orphan.files == 1 else 's'} from a rename or a deletion. "
                      f"`dgs-build prune` removes it; {consequence}")


@check('translation-set', 'warning',
       'A problem with different languages from its neighbours', modules=('naboj',))
def translation_set(sources):
    # **Quiet in a pool**, and the only check that has to be. It asks whether a problem has the
    # same languages as its neighbours, which is a question about a volume: everything in one
    # booklet is translated into the same set, and a problem that is not is a gap somebody has
    # to fill before it ships. A pool is the opposite by construction -- problems sit there at
    # whatever stage their author left them, and a Slovak-only draft beside a six-language one
    # is what a reservoir looks like, not a defect. It was 31 of the pool's 182 findings.
    if sources.is_pool:
        return
    sets = {u.path: frozenset(u.languages) for u in sources.unit_list if u.languages}
    if len(sets) < 2:
        return
    norm = Counter(sets.values()).most_common(1)[0][0]
    for path, langs in sorted(sets.items()):
        if langs != norm:
            missing = sorted(norm - langs)
            extra = sorted(langs - norm)
            parts = []
            if missing:
                parts.append(f"missing {' '.join(missing)}")
            if extra:
                parts.append(f"has {' '.join(extra)} that others do not")
            yield Finding('translation-set', 'warning', '; '.join(parts), path)


@check('presence', 'warning', 'A file some languages have and others do not',
       modules=('naboj',))
def presence(sources):
    for unit in sources.unit_list:
        if len(unit.languages) < 2:
            continue
        names = {n for files in unit.translated.values() for n in files}
        for name in sorted(names):
            have = [l for l in unit.languages if name in unit.translated[l]]
            if len(have) != len(unit.languages):
                yield Finding('presence', 'warning',
                              f"{name} in {' '.join(have)} but not "
                              f"{' '.join(l for l in unit.languages if l not in have)}",
                              unit.path)


@check('magnitude-disagreement', 'warning', 'Translations disagree on a number',
       modules=('naboj',))
def magnitude_disagreement(sources):
    for unit in sources.unit_list:
        per_lang = {}
        for lang in unit.languages:
            text = unit.translated[lang].get('problem.md')
            if text is not None:
                per_lang[lang] = magnitudes(text)
        if len(per_lang) < 2 or len({tuple(sorted(c.items())) for c in per_lang.values()}) == 1:
            continue
        every = set().union(*(set(c) for c in per_lang.values()))
        for number in sorted(every):
            have = sorted(l for l, c in per_lang.items() if c.get(number))
            if len(have) == len(per_lang):
                continue
            lacking = [l for l in sorted(per_lang) if l not in have]
            yield Finding('magnitude-disagreement', 'warning',
                          f"{number} appears in {' '.join(have)} but not in "
                          f"{' '.join(lacking)}", unit.path)


@check('hardcoded-value', 'warning',
       'A number spelled out where another language uses a tag', modules=('naboj',))
def hardcoded_value(sources):
    """
    The master takes a quantity from `values:` and a translation writes the number out. That is how
    a translation comes to disagree with its master about a parameter, which is the whole reason
    `values:` exists.
    """
    for unit in sources.unit_list:
        if not (unit.meta or {}).get('values'):
            continue
        tagged, literal = [], []
        for lang in unit.languages:
            text = unit.translated[lang].get('problem.md')
            if text is None:
                continue
            (tagged if RE_TAG.search(text) else literal).append(lang)
        if tagged and literal and magnitudes(''.join(
                unit.translated[l].get('problem.md', '') for l in literal)):
            yield Finding('hardcoded-value', 'warning',
                          f"{' '.join(tagged)} read the quantities from `values:`; "
                          f"{' '.join(literal)} spell numbers out instead", unit.path)


# --- siunitx ----------------------------------------------------------------

@check('literal-unit', 'error', 'A unit written as text')
def literal_unit_check(sources):
    """
    `core/latex/siunitx.tex` sets `forbid-literal-units = true`, so text where a unit macro belongs
    is a hard error -- "Package siunitx Error: Literal units disabled." -- not merely unidiomatic.
    An invented unit is fine if the call says so; there is no `allow-literal-units` in siunitx v3.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for call in si_calls(text):
                arg = call.unit
                if not arg or '§' in arg or not literal_unit(arg):
                    continue
                if 'forbid-literal-units=false' in call.opts:
                    continue
                yield Finding('literal-unit', 'error',
                              f"`{arg}` is text where a unit macro belongs; pass "
                              f"`forbid-literal-units=false` if it is deliberate",
                              unit.path, unit.label(lang, name), line_of(text, call.start))


@check('symbolic-number', 'error', 'A symbolic value without parse-numbers=false')
def symbolic_number(sources):
    """
    `\\qty` parses its first argument as a number. `\\qty{\\pi}{...}` fails with "Invalid number".
    Two things that look symbolic and are not: `\\qty{5730 \\pm 40}{...}` is an uncertainty, which
    `separate-uncertainty` handles, and `\\qty{e13}{...}` is a bare exponent meaning 10^13 -- valid,
    and the spelling this repo prefers.
    """
    numeric = re.compile(r'^[-+0-9.,eE\s]*$')
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for call in si_calls(text):
                if 'parse-numbers' in call.opts:
                    continue
                for value in call.values:
                    # a list argument is semicolon-separated, and every item must be a number
                    # a list is semicolon-separated, and so is `\ang`'s degrees-minutes-seconds form
                    if call.macro.endswith('list') or call.macro == 'ang':
                        items = value.split(';')
                    elif call.macro.endswith('product'):
                        # `\qtyproduct{2.5 x 1.5 x 0.5}{...}` separates its factors with `x`
                        items = value.split('x')
                    else:
                        items = [value]
                    for item in items:
                        if '§' in item or numeric.match(item):
                            continue
                        # `\qty{5730 \pm 40}{...}` is an uncertainty, which `separate-uncertainty`
                        # handles, and `\ang{30;15;0}` is degrees-minutes-seconds
                        # `\qty{136.7 \pm 8.5e3}{...}`: either half may carry an exponent
                        if re.fullmatch(r'[-+0-9.eE\s]*\\pm[-+0-9.eE\s]*', item):
                            continue
                        yield Finding('symbolic-number', 'error',
                                      f"`{item}` is not a number; siunitx refuses without "
                                      f"`parse-numbers=false`",
                                      unit.path, unit.label(lang, name),
                                      line_of(text, call.start))


#: Hand-spelled scientific notation: `8 \cdot 10^{-21}`, `4\times 10^{7}`, and the bare `10^{5}`.
RE_HAND_SCI = re.compile(r'^\s*(?:\\num\{([-+0-9.]+)\}|([-+0-9.]+))?\s*'
                         r'(?:(?:\\cdot|\\times)\s*)?10\^\{?(-?\d+)\}?\s*$')
#: One factor of a product, `\num{}` or bare.
RE_NUM_FACTOR = re.compile(r'^\s*(?:\\num\{([-+0-9.]+)\}|([-+0-9.]+))\s*$')
#: A payload that is already a number, so the option does nothing at all.
RE_PLAIN_NUMBER = re.compile(r'\s*[-+]?[0-9.]*[0-9][0-9.]*(?:[eE][-+]?\d+)?\s*')


def siunitx_spelling(value):
    r"""
    The native siunitx spelling of a `parse-numbers=false` payload, or `None` if there is not one.

    Three shapes have one. Hand-spelled scientific notation is `e` notation -- `8 \cdot 10^{-21}`
    is `8e-21`, and a bare `10^{5}` is `e5`. A payload that is already a number never needed the
    option in the first place. And a product of numbers is `\qtyproduct`, which places the unit by
    its own option rather than by nesting `\num` inside `\qty` -- which siunitx cannot parse and
    which only compiles here because the option switched the parser off.

    Everything else genuinely needs it, and the list is long: an exact fraction, a surd, `\pi`,
    `10!`, `0.\overline{3}`, a mixed number. So does `4^2`, which is a power and not a power of
    ten -- `20/rappel` squares the 4 m its own statement gives, and `\qty{16}{\metre\squared}`
    would lose the 4.
    """
    if '§' in value:
        return None
    if RE_PLAIN_NUMBER.fullmatch(value):
        return value.strip()
    sci = RE_HAND_SCI.match(value)
    if sci:
        return f'{sci[1] or sci[2] or ""}e{int(sci[3])}'
    factors = [RE_NUM_FACTOR.match(f) for f in value.split(r'\times')]
    if len(factors) > 1 and all(factors):
        return r'\qtyproduct{' + ' x '.join(f[1] or f[2] for f in factors) + '}'
    return None


@check('number-unparsed', 'error', 'parse-numbers=false on a value siunitx can parse')
def number_unparsed(sources):
    r"""
    The inverse of `symbolic-number`, and the commoner mistake of the two, because switching the
    parser off always compiles. `\qty[parse-numbers=false]{8 \cdot 10^{-21}}{\joule}` typesets
    perfectly and is still wrong: siunitx never sees a number, so the decimal marker, the digit
    grouping and the exponent product are all the author's to get right by hand, per language.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for call in si_calls(text):
                if 'parse-numbers=false' not in call.opts:
                    continue
                # the option is per call, so a range with one symbolic endpoint keeps it for both:
                # `\qtyrange[parse-numbers=false]{0.\overline{3}}{0.5}{\metre}` is right as it is
                spellings = [siunitx_spelling(value) for value in call.values]
                if not all(spellings):
                    continue
                for value, spelling in zip(call.values, spellings):
                    yield Finding('number-unparsed', 'error',
                                  f'`{value}` is a number siunitx parses; write `{spelling}` and '
                                  f'drop `parse-numbers=false`',
                                  unit.path, unit.label(lang, name),
                                  line_of(text, call.start))


@check('angle-as-qty', 'warning', r'An angle written \qty{x}{\degree} rather than \ang{x}')
def angle_as_qty(sources):
    r"""
    `\ang` is siunitx's own command for an angle and is what the sources write by hand, so a
    computed one now prints that way too. This catches the literal that did not.

    Only a bare degree and only `\qty`: `\qty{30}{\degree\per\second}` is a rate rather than an
    angle, and siunitx has no `\anglist` or `\angrange`, so a collection keeps `\degree` as its
    unit and is right as it is.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for call in si_calls(text):
                if call.macro != 'qty' or call.unit != r'\degree':
                    continue
                yield Finding('angle-as-qty', 'warning',
                              f'`\\qty{{{call.values[0]}}}{{\\degree}}` is an angle; write '
                              f'`\\ang{{{call.values[0]}}}`',
                              unit.path, unit.label(lang, name), line_of(text, call.start))


# --- files ------------------------------------------------------------------

def declared_pictures(unit):
    """`pictures:` as {key: entry}, or empty. The figure counterpart of `declared_symbols`."""
    pictures = (unit.meta or {}).get('pictures')
    return pictures if isinstance(pictures, dict) else {}


@check('insert-picture', 'error', r'\insertPicture written by hand')
def insert_picture(sources):
    r"""
    `convertor.py` rewrites pandoc's `\includegraphics` into `\insertPicture` *after* the TeX
    exists, so writing it in a source skips pandoc entirely. The macro also takes one bracketed
    optional argument, so the common `\insertPicture{x.pdf}{40mm}` never applies the size.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in re.finditer(r'\\insertPicture', text):
                yield Finding('insert-picture', 'error',
                              'the TeX command belongs in the output, not the source; declare '
                              'the figure in `pictures:` and write `(§ pictures.name §)`',
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('figure-built-name', 'warning', 'A figure naming the built file, not the source')
def figure_built_name(sources):
    """Registered so the id is known; both cases are yielded by `figure_missing`."""
    return ()


@check('figure-missing', 'error', 'A figure whose file exists nowhere')
def figure_missing(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_FIGURE.finditer(text):
                target = m['file'].split()[0]
                if target.startswith(('http:', 'https:')):
                    continue
                if (unit.root / target).exists():
                    continue
                # `x.pdf` where the repository holds `x.svg` still resolves -- make converts
                # `source/**.svg` into `build/**.pdf` -- so that is a naming slip, not a hole.
                stems = {a.rsplit('.', 1)[0] for a in unit.assets}
                if target.rsplit('.', 1)[0] in stems:
                    yield Finding('figure-built-name', 'warning',
                                  f"{target} names the built file; the source holds "
                                  f"{target.rsplit('.', 1)[0]}.svg and that is what belongs here",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))
                else:
                    yield Finding('figure-missing', 'error',
                                  f"{target} exists nowhere in the problem; LaTeX falls back to "
                                  f"`example-image`",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))
        # A declared figure is the same question asked one level up. The render would refuse it
        # too, but the audit reads sources without building anything, and a missing drawing is
        # exactly the finding somebody wants before a build rather than after one.
        for key, entry in declared_pictures(unit).items():
            target = entry.get('file') if isinstance(entry, dict) else None
            if not isinstance(target, str) or (unit.root / target).exists():
                continue
            yield Finding('figure-missing', 'error',
                          f"`pictures.{key}` names {target}, which exists nowhere in the problem",
                          unit.path, 'meta.yaml')


#: `![](file.svg}` -- the target closed with a brace instead of a parenthesis. Pandoc does not read
#: this as an image at all, so the picture silently does not appear.
RE_FIGURE_MALFORMED = re.compile(r'!\[[^\]]*\]\([^)\n]*\}')


@check('figure-malformed', 'error', 'A figure whose target is not closed')
def figure_malformed(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in RE_FIGURE_MALFORMED.finditer(text):
                yield Finding('figure-malformed', 'error',
                              'the target is closed with `}` instead of `)`, so pandoc does not '
                              'read it as an image and the picture does not appear',
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('figure-unsized', 'warning', 'A figure with no attribute block')
def figure_unsized(sources):
    """
    pandoc >= 3.2 wraps an image carrying no attributes in `\\pandocbounded`, which does not exist
    in the fragments this pipeline emits -- `convertor.py` refuses outright rather than defining it.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            for m in re.finditer(r'!\[[^\]]*\]\([^)]+\)(?!\{)', text):
                yield Finding('figure-unsized', 'warning',
                              'give it a size, e.g. `{height=40mm}`, or the convertor refuses it',
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('asset-unused', 'info', 'A picture nothing references')
def asset_unused(sources):
    for unit in sources.unit_list:
        referenced = {entry['file'] for entry in declared_pictures(unit).values()
                      if isinstance(entry, dict) and isinstance(entry.get('file'), str)}
        for _, _, text in unit.files():
            referenced |= {m['file'].split()[0] for m in RE_FIGURE.finditer(text)}
        for asset in sorted(unit.assets):
            if asset.rsplit('/', 1)[-1].endswith(('.svg', '.png', '.jpg', '.pdf')) \
                    and asset not in referenced:
                yield Finding('asset-unused', 'info',
                              f"{asset} is referenced by no language", unit.path)


@check('picture-literal', 'warning', 'A figure written out although it is declared')
def picture_literal(sources):
    """
    A hand-typed include naming a file the problem's own `pictures:` already declares.

    The figure counterpart of `value-equation-literal`, and conditional on the declaration for the
    same reason: where there is a `pictures:` entry the include is a second spelling of it, and the
    two drift exactly as a per-language equation does -- 166 of the repository's 386 multilingual
    figures disagree about their size, 12 about whether they carry a label at all.

    Silent where nothing is declared. A problem nobody has converted is not a problem with a
    defect in it.
    """
    for unit in sources.unit_list:
        declared = {entry['file']: key for key, entry in declared_pictures(unit).items()
                    if isinstance(entry, dict) and isinstance(entry.get('file'), str)}
        if not declared:
            continue
        for lang, name, text in unit.files():
            for m in RE_FIGURE.finditer(text):
                key = declared.get(m['file'].split()[0])
                if key is None:
                    continue
                yield Finding('picture-literal', 'warning',
                              f"`pictures.{key}` declares this figure; write "
                              f"`(§ pictures.{key} §)` instead",
                              unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('symlink', 'info', 'A translation that is a symlink')
def symlink(sources):
    """
    Deliberate -- a translation nobody has written yet mirrors its master rather than keeping a
    stale copy -- and recorded because writing through one hits the same real file twice. 88 files
    were shredded that way once.
    """
    for unit in sources.unit_list:
        for link in sorted(unit.links):
            yield Finding('symlink', 'info', f"{link} is a symlink; resolve before writing",
                          unit.path, link)


def trailing_whitespace_is_meaningful(line: str, following: str) -> bool:
    """
    Whether the whitespace at the end of `line` is doing something.

    Two cases, and both were found the hard way -- by a sweep that stripped them and
    broke the page:

    - **Two or more spaces before a line with content** is a Markdown hard line break.
      `chem/02/hviezdoslavov-kubín` is a poem and needs them between its verses;
      `chem/04/zase-nmr` hangs NMR data under each list item; an FKS solution sets a
      three-line author byline inside one italic span. Before a *blank* line the same
      spaces are inert -- a break at the end of a paragraph does nothing -- so those are
      still reported.
    - **A space after an odd run of backslashes is escaped.** `\\ ` is this project's
      non-breaking space (CLAUDE.md: `v\\ istej`), and thirteen `answer.md` files end a
      line with one. Strip it and the bare `\\` left behind is a hard line break, which
      pushes the figure that follows onto its own line. An *even* run is escaped
      backslashes and the space after it is ordinary, so that is reported.
    """
    stripped = line.rstrip()
    if line == stripped or not stripped:
        return False                                    # nothing trailing, or a blank line
    ws = line[len(stripped):]
    if len(ws) >= 2 and ws == ' ' * len(ws) and following.strip():
        return True                                     # hard line break
    backslashes = len(stripped) - len(stripped.rstrip('\\'))
    return backslashes % 2 == 1 and ws.startswith(' ')  # escaped space


@check('encoding', 'warning', 'CRLF, tabs or trailing whitespace')
def encoding(sources):
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            problems = []
            if '\r' in text:
                problems.append('CRLF line endings')
            if '\t' in text:
                problems.append('tabs')
            lines = text.split('\n')
            if any(line != line.rstrip()
                   and not trailing_whitespace_is_meaningful(
                       line, lines[i + 1] if i + 1 < len(lines) else '')
                   for i, line in enumerate(lines)):
                problems.append('trailing whitespace')
            if problems:
                yield Finding('encoding', 'warning', ', '.join(problems),
                              unit.path, unit.label(lang, name))


# --- subscripts --------------------------------------------------------------

#: A braced subscript of two or more lowercase letters, not already wrapped. `E_{kin}` sets `kin` as
#: k times i times n, in italics, with the spacing of a product; it has to be `E_{\\text{kin}}`.
#: Lowercase only: capitals are labels, not words -- `T_{KJ}` is the time from K to J and `c_{Kx}` a
#: component of K, and wrapping either would be wrong.
RE_WORD_SUBSCRIPT = re.compile(r'_\{([a-z\u00e0-\u024f]{2,})\}')

#: A template tag holds Python identifiers, so `(§ t_up - t_down §)` is not a subscript at all.
RE_TEMPLATE_TAG = re.compile(r'\(§.*?§\)', re.DOTALL)


@check('subscript-unwrapped', 'warning', 'A word subscript that is not upright')
def subscript_unwrapped(sources):
    """
    Kvík's rule: a subscript that is a word is always `\\text{}` (`\\mathrm{}` would do, `\\text{}` is
    preferred). Left bare it is a product of italic variables, which is what it looks like.

    The `\\text{}`/`\\mathrm{}` preference is under review -- the coming rule is `\\mathrm{}` for a
    symbol and `\\text{}` for a word -- and this message will have to follow it. See CLAUDE.md;
    nothing here changes until the ancient archive has landed and the pass is done in one go.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if (place, name) in seen:
                continue
            seen.add((place, name))
            for m in RE_WORD_SUBSCRIPT.finditer(RE_TEMPLATE_TAG.sub(' ', text)):
                yield Finding('subscript-unwrapped', 'warning',
                              f"`_{{{m.group(1)}}}` is a word; write `_{{\\text{{{m.group(1)}}}}}`",
                              unit.path, place, line_of(text, m.start()))


#: The argument of a `\qty`, `\unit` and friends -- the slot that holds unit macros.
RE_UNIT_ARGUMENT = re.compile(
    r'\\(?:qty|unit|qtyrange|qtylist|qtyproduct|SI|si|SIrange|SIlist)'
    r'(?:\[[^\]]*\])?(?:\{[^{}]*\}){0,2}\{([^{}]*)\}')
RE_UNIT_MACRO = re.compile(r'\\([a-zA-Z]+)')


@check('unit-unknown', 'warning', 'A unit macro the repository does not define')
def unit_unknown(sources):
    r"""
    A unit written as something that is not one of ours -- `\qty{90}{\kg}`, `\SI{10}{\m}`.

    **Neither LaTeX nor the macro sweep catches these.** They compile, and the booklet prints the
    right thing, so nothing has ever complained: TeX finds `\kg` defined (siunitx guards the
    deprecated abbreviations) and `\m` is an OT1 text command, so `macro-undefined`'s `\ifcsname`
    says "defined" for both and moves on. A macro defined *as an error* is invisible to a check
    that only asks whether it exists.

    What breaks is everything that is not LaTeX. `core/filters/siunitx` expands units for the web
    against the set the repository actually declares, and a macro outside it cannot be expanded --
    it reaches the page as itself and MathJax shows it red. The same goes for `|txt` in a drawing.

    So the rule is the one CLAUDE.md already states for spelling: a unit is written the way pint
    and `siunitx.tex` spell it. `\kilo\gram`, not `\kg`; `\metre`, not `\m`.
    """
    from core.filters.siunitx import BUILTIN, OPERATORS, declared_units
    from core.i18n import languages

    known = set(declared_units()) | set(BUILTIN) | set(OPERATORS)
    for locale in languages.values():
        siunitx = locale.data.get('siunitx') or {}
        known |= set(siunitx.get('units') or {})
        for group in ('prefixes', 'binary_prefixes'):
            known |= {entry['name'] for entry in (siunitx.get(group) or {}).values()}

    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if (place, name) in seen:
                continue
            seen.add((place, name))
            for argument in RE_UNIT_ARGUMENT.finditer(text):
                for macro in RE_UNIT_MACRO.finditer(argument.group(1)):
                    if macro.group(1) in known:
                        continue
                    yield Finding('unit-unknown', 'warning',
                                  f"`\\{macro.group(1)}` is not a unit this repository defines; "
                                  f"it compiles but cannot be expanded for the web",
                                  unit.path, place, line_of(text, argument.start()))


# --- labelling ---------------------------------------------------------------

#: The file a solution lives in. Náboj's labelling rule is asymmetric, so the checks below have to
#: know which side of it a file is on.
SOLUTION_FILE = 'solution.md'

#: Inline maths, and only inline: a lone `$` not doubled, up to the next one on the same line.
#: Display blocks are masked out before this runs, so `$$` cannot be mistaken for two spans.
#: An inline span. It may be **wrapped across a source line**: `--wrap=preserve` keeps the
#: authored break, so there is every reason for an author to wrap one, and `[^$\n]` alone made
#: `$R =\n(§ R §)$` invisible -- which is how `siunitx-in-prose` came to report the maths inside
#: it as prose. A blank line still ends the span, because a paragraph break ends everything.
RE_INLINE = re.compile(r'(?<!\$)\$(?!\$)((?:[^$\n]|\\\$|\n(?![ \t]*\n))+)\$(?!\$)')

#: An inline span longer than this is "non-trivially long". The population says where the line
#: belongs: of 20532 spans in phys the median is 7 characters, the 99th percentile 71 and the
#: 99.5th 83, so 90 sits just past the tail and picks out 58 -- a number somebody can read through.
INLINE_LONG = 90


#: A binary relation: what makes a fragment a *statement* rather than an expression, and so the
#: thing that can be right in one language and wrong in another. Inequalities count -- `T_1 < T_H`
#: asserts as much as `a = b` does.
#:
#: Arrows are deliberately absent. `\to` is a limit in `\lim_{x \to 0}` as often as it is a
#: relation, and telling those apart needs more than a regex.
RE_RELATION = re.compile(
    r'(?<!\\)[=<>]'
    r'|\\(?:doteq|approx|equiv|propto|leq|geq|neq|simeq|cong|ll|gg)\b'
    r'|\\sim(?![a-z])'
)

#: siunitx options are key-value, so the `=` in `\qty[per-mode = symbol]{…}` is not a relation.
#: 22 fragments in phys are nothing but that. A fragment carrying options is unusual in its own
#: right, but it is unusual in a way this check has no opinion about.
RE_SI_OPTIONS = re.compile(r'\[[^\]]*\]')

#: A fragment that *is* a quantity, or has a literal one on the right of the relation. Both belong
#: in `values:`, not `eq:`: `(§ x §)` prints the value and `(§ x.eq §)` the `symbol = value` form,
#: choosing `=` or `\approx` by whether the printed figures are the whole truth.
RE_BARE_QUANTITY = re.compile(r'^\s*\\(?:qty|num|ang|qtyrange|numrange|numlist|qtylist)\b')
RE_QUANTITY_RHS = re.compile(r'=\s*\\(?:qty|num|ang)\b')

#: Shorter than this and the tag costs more than it saves: `$a = b$` is seven characters and
#: `(§ eq.ab|inl §)` is fifteen. Measured on the population -- at 12 the marginal cases are still
#: in (`b = -\frac{1}{2}`), at 15 they are not, and it makes the difference between 381 and 345
#: candidates in phys.
INLINE_HOISTABLE = 15


def hoistable_fragment(body: str) -> bool:
    """Whether an inline span is the kind of thing an `eq:` entry should hold."""
    return (len(body.strip()) >= INLINE_HOISTABLE
            and bool(RE_RELATION.search(RE_SI_OPTIONS.sub('', body)))
            and not RE_BARE_QUANTITY.match(body)
            and not RE_QUANTITY_RHS.search(body)
            and not MATH_MACROS_WITH_TEXT.search(body))


def without_blocks(text):
    """The text with every display block blanked, so inline maths can be found in what is left."""
    out, last = [], 0
    for m in blocks_of(text):
        out.append(text[last:m.start()])
        out.append('\n' * text.count('\n', m.start(), m.end()))
        last = m.end()
    out.append(text[last:])
    return ''.join(out)


@check('problem-labelled', 'warning', 'A labelled equation in a problem statement',
       modules=('naboj',))
def problem_labelled(sources):
    """
    Náboj labels display maths in solutions and nowhere else. A statement is read once, under time
    pressure, and an equation number in it is a reference nobody will follow -- and the number would
    appear in the booklet, competing with the problem's own number.
    """
    for unit in sources.unit_list:
        for lang, name, text in unit.files():
            if name == SOLUTION_FILE:
                continue
            for m in blocks_of(text):
                label = RE_LABEL.search(m['tail'] or '')
                if label:
                    yield Finding('problem-labelled', 'warning',
                                  f"`{label['name']}` labels a block outside a solution",
                                  unit.path, unit.label(lang, name), line_of(text, m.start()))


@check('solution-unlabelled', 'warning', 'An unlabelled equation in a solution',
       modules=('naboj',))
def solution_unlabelled(sources):
    """
    The other half of the same rule: in a solution every display block carries a label, whether or
    not anything refers to it. The label is what makes pandoc emit `equation` rather than `\\[ ... \\]`,
    so an unlabelled block is an unnumbered one sitting among numbered ones, and a solution reads
    better when they all count.

    Reported per real file: a mirrored translation is the same block, not a second one.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            if name != SOLUTION_FILE:
                continue
            place = unit.real_label(lang, name)
            if place in seen:
                continue
            seen.add(place)
            for m in blocks_of(text):
                if (m['tail'] or '').startswith(']'):
                    # a display block inside a footnote: `$$]` closes the note, and a label written
                    # after that sits outside it. `28/a12-speed` is the only one in the repository.
                    continue
                if not RE_LABEL.search(m['tail'] or ''):
                    first = m['body'].strip().split('\n')[0][:48]
                    yield Finding('solution-unlabelled', 'warning',
                                  f"no label on the block starting `{first}`",
                                  unit.path, place, line_of(text, m.start()))


@check('inline-long', 'info', 'Inline maths long enough to be worth hoisting')
def inline_long(sources):
    """
    A long inline span is as hard to read in the source as a display block and gains nothing from
    being inline. It can move into `eq:` and come back through `inl`, which is the one thing an
    `eq:` entry can be that carries no label -- inline maths is never numbered.

    Informational: whether a given span is better inline is the author's call, and the check only
    says where to look.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)
            if place in seen:
                continue
            seen.add(place)
            masked = without_blocks(text)
            for m in RE_INLINE.finditer(masked):
                if len(m.group(1)) > INLINE_LONG:
                    yield Finding('inline-long', 'info',
                                  f"{len(m.group(1))} characters of inline maths; `eq:` with "
                                  f"`|inl` would keep the source readable",
                                  unit.path, place, line_of(masked, m.start()))


# --- hoisting ---------------------------------------------------------------

#: An `eq:` key has to be a Python-ish identifier (`ValidIdentifier` in
#: `core/builder/context/context.py`), and it also has to survive Jinja's dot notation -- `eq.stone-x`
#: parses as `eq.stone - x`, so a hyphenated label cannot be referenced at all. Five of
#: `22/skateboard`'s labels are hyphenated, and suggesting a hoist that cannot be written is worse
#: than saying nothing.
RE_EQ_KEY = re.compile(r'^[A-Za-z_][A-Za-z_0-9]*$')


@check('hoistable-equation', 'info', 'A labelled equation written out more than once')
def hoistable_equation(sources):
    """
    The same labelled block in more than one file is that many copies of one equation, and that is
    how they drift apart. Whitespace and a trailing full stop do not count as a difference: TeX
    ignores maths-mode whitespace, and `MathObject` carries the punctuation in its format spec.

    A label that could not become an `eq:` key is not reported: the key becomes the label, so
    hoisting it would have to rename it, which changes the label in the built page.
    """
    for unit in sources.unit_list:
        blocks = defaultdict(lambda: defaultdict(list))
        for lang, name, text in unit.files():
            for m in blocks_of(text):
                label = RE_LABEL.search(m['tail'] or '')
                if not label or not label['name'].startswith(f'{unit.name}:'):
                    continue
                key = label['name'].split(':', 1)[1]
                body = strip_maths_whitespace(m['body']).rstrip('.,;:!?')
                # by real file: a mirrored translation is the same bytes, so counting it again
                # would report `27/brakemaster` as seven copies of what is written five times
                place = unit.real_label(lang, name)
                if place not in blocks[key][body]:
                    blocks[key][body].append(place)
        for key, variants in sorted(blocks.items()):
            places = {p for group in variants.values() for p in group}
            if len(places) < 2:
                continue
            if not RE_EQ_KEY.match(key):
                continue
            if len(variants) == 1:
                yield Finding('hoistable-equation', 'info',
                              f"`{key}` is identical in {len(places)} files; it could be one "
                              f"`eq:` entry", unit.path, ' '.join(places))
            else:
                yield Finding('hoistable-equation', 'info',
                              f"`{key}` appears in {len(places)} files in {len(variants)} "
                              f"variants, so it cannot be hoisted as it stands",
                              unit.path, ' '.join(places))


@check('hoistable-inline', 'info', 'Inline maths written out in more than one language')
def hoistable_inline(sources):
    r"""
    The same inline statement in two languages of one problem is two copies, and copies drift.

    `hoistable-equation` next door does this for display blocks, but it cannot be extended to
    reach inline maths: it groups by the `{#eq:…}` label, and inline maths has none. The grouping
    key here is the normalised body instead, which is what `strip_maths_whitespace` is for --
    `$a = b$` and `$a=b$` are one fragment, and the `\text{}` carve-out means a translated
    subscript still registers as a difference rather than being normalised away.

    **Where the line falls.** A relation and at least fifteen characters, which is the point at
    which a tag is shorter than what it replaces. Not every repeated span: 70 % of distinct
    fragments in phys already appear in two or more languages, because most of them are `$v$` and
    `$m$`. Not length alone either -- `inline-long` covers that at 90 characters, and it is asking
    a different question, about one span's readability rather than about duplication.

    Three kinds are left out because they have a better home than `eq:`: a bare `\qty` and a
    `symbol = \qty` are `values:` entries, and a fragment carrying a `\text{}` word is a `words:`
    one. The last is the same judgement `hoistable-equation` makes and for the same reason -- an
    undeclared subscript abbreviating a prose word is *meant* to follow the language.

    Informational, like both neighbours: CLAUDE.md is explicit that hoisting "is not worth any
    cost", and whether a span reads better inline is the author's call. The check says where to
    look, and says it loudest where the copies have already diverged in spelling -- 40 of the 355
    candidates in phys are written one way in one language and another in the next, which is the
    drift this is meant to catch before it reaches the physics.
    """
    for unit in sources.unit_list:
        spans = defaultdict(lambda: {'places': [], 'spellings': set()})
        for lang, name, text in unit.files():
            # by real file: a mirrored translation is one file reached by two names
            place = unit.real_label(lang, name)
            for m in RE_INLINE.finditer(without_blocks(text)):
                body = m.group(1)
                if not hoistable_fragment(body):
                    continue
                found = spans[strip_maths_whitespace(body)]
                found['spellings'].add(body.strip())
                if place not in found['places']:
                    found['places'].append(place)
        for body, found in sorted(spans.items()):
            places, spellings = found['places'], found['spellings']
            if len(places) < 2:
                continue
            shown = min(spellings)
            shown = shown if len(shown) <= 60 else shown[:57] + '…'
            if len(spellings) > 1:
                message = (f"`{shown}` is written out in {len(places)} files in "
                           f"{len(spellings)} spellings; one `eq:` entry with `|inl` would "
                           f"settle it")
            else:
                message = (f"`{shown}` is written out in {len(places)} files; it could be one "
                           f"`eq:` entry referenced with `|inl`")
            yield Finding('hoistable-inline', 'info', message, unit.path, ' '.join(places))


#: `$X = (§ x §)$`: a symbol, a relation and a value tag, where the symbol is the one the
#: quantity declares. The whole span is `(§ x.eq §)`.
RE_VALUE_EQUATION = re.compile(r'(?P<symbol>[^=\n]{1,24}?)\s*=\s*'
                               r'\(§\s*(?P<name>[A-Za-z_][A-Za-z_0-9]*)\s*§\)')


def declared_symbols(unit):
    """name -> symbol, for the `values:` entries that declare one."""
    values = (unit.meta or {}).get('values')
    if not isinstance(values, dict):
        return {}
    return {str(name): entry['symbol'] for name, entry in values.items()
            if isinstance(entry, dict) and isinstance(entry.get('symbol'), str)}


def inline_bodies(unit):
    """Every inline span in the problem, stripped, each real file counted once."""
    seen, out = set(), []
    for lang, name, text in unit.files():
        place = unit.real_label(lang, name)
        if place in seen:
            continue
        seen.add(place)
        out += [(place, m.group(1).strip()) for m in RE_INLINE.finditer(text)]
    return out


def has_decorated_sibling(symbol, bodies):
    r"""
    `$F_M$` written beside a symbol `F`.

    Then the letter is a family rather than a name, and which value a bare `$F$` means is an
    author's call: `24/crane`'s statement pulls with `F` while its solution calls the same force
    `F_M`. Ten problems in phys are like this and none of them wants a tag.
    """
    pattern = re.compile(re.escape(symbol) + r"[_^']")
    return any(pattern.match(body) for body in bodies)


@check('value-equation-literal', 'info', 'A value written as `symbol = tag` rather than `.eq`')
def value_equation_literal(sources):
    r"""
    `$X = (§ x §)$` where `values.x` already declares the symbol `X`.

    Both halves of that span are facts the meta holds. The symbol is one -- a symbol is declared
    on the quantity, not written beside it -- and so is the relation, which `eq` picks by
    `prints_exactly` rather than taking on trust: `const.speed_sound` prints back perfectly and
    is still not the speed of sound, and only the declaration knows that. Written out, a value
    that stops being exact keeps its `=` and nobody finds out.

    So it is `(§ x.eq §)`, keeping the dollars -- `eq` returns a string and `|inl` raises on one.
    A span that prints at a precision is `(§ x|ef(2) §)` or `(§ x|af(2) §)`, which assert the
    relation outright, and is not reported here: choosing between those two is a judgement about
    the value and the check has no opinion on it.

    493 sites in phys were of this shape before the sweep that added this check, and every one
    of them rendered byte-identically afterwards, which is what makes it mechanical.
    """
    for unit in sources.unit_list:
        if ignored(unit, 'value-equation-literal'):
            continue
        symbols = declared_symbols(unit)
        if not symbols:
            continue
        found = defaultdict(list)
        for place, body in inline_bodies(unit):
            m = RE_VALUE_EQUATION.fullmatch(body)
            if m and symbols.get(m['name']) == m['symbol']:
                found[m['name']].append(place)
        for name, places in sorted(found.items()):
            yield Finding('value-equation-literal', 'info',
                          f"`${symbols[name]} = (§ {name} §)$` is `$(§ {name}.eq §)$` -- the "
                          f"symbol is on the quantity and `eq` picks the relation",
                          unit.path, ' '.join(sorted(set(places))))


@check('value-symbol-literal', 'info', 'A declared symbol spelled out rather than `.s`')
def value_symbol_literal(sources):
    r"""
    `$X$` on its own, where `values.x` declares `X` as its symbol.

    `symbol:` states that this symbol names that quantity, so the prose should ask for it rather
    than keep a second copy. Renaming the symbol then reaches the prose, which is the whole point
    of declaring it; spelled out, the two drift and nothing says so.

    Only a span that is *nothing but* the symbol is reported. A symbol inside a longer span is
    a worse bet, not a better one: the span is usually a relation, and a tag inside a literal
    copy of it makes three spellings out of two. `hoistable-inline` is the check for those.

    `has_decorated_sibling` is the one carve-out, and it is not hypothetical -- see its docstring.
    """
    for unit in sources.unit_list:
        if ignored(unit, 'value-symbol-literal'):
            continue
        symbols = declared_symbols(unit)
        if not symbols:
            continue
        bodies = inline_bodies(unit)
        plain = [body for _, body in bodies]
        for name, symbol in sorted(symbols.items()):
            places = sorted({place for place, body in bodies if body == symbol})
            if not places or has_decorated_sibling(symbol, plain):
                continue
            yield Finding('value-symbol-literal', 'info',
                          f"`${symbol}$` is `$(§ {name}.s §)$` -- the symbol is declared on the "
                          f"quantity",
                          unit.path, ' '.join(places))


@check('file-empty', 'error', 'A source file exists but has no content')
def file_empty(sources):
    """
    An empty file is worse than a missing one. `\\protectedInput` boxes a *missing* file in red, so
    a hole in the booklet is loud; an empty one renders as nothing at all and `make` still exits 0.

    Volume 29 shipped three of these -- `brake-fade/en/problem.md`, `brake-fade/en/solution.md` and
    `starlight/en/solution.md`, all zero bytes -- which would have printed one blank problem and
    two blank solutions in the English booklet. `29/that/sk/solution.md` had been emptied once
    before that, so this is not a one-off.

    Whitespace-only counts as empty: a file holding a single newline sets nothing either.

    **An empty `answer.md` beside a written `answer-extra.md` is not reported.** That is a
    documented idiom, not an oversight: an answer that needs translated words cannot live in a
    shared file, so it moves to the translated extra and `answer.md` is left empty on purpose.
    `blocks/answer-body.jtex` even suppresses the joining comma for exactly this case, and
    `28/john-doe` and `20/big-brother` both rely on it. An empty `answer.md` beside an
    `answer-interval.md` *is* reported -- there the comma is not suppressed, so the answer cell
    opens with a stray one.
    """
    for unit in sources.unit_list:
        answer_moved = any(text.strip()
                           for files in unit.translated.values()
                           for name, text in files.items() if name == 'answer-extra.md')
        for lang, name, text in unit.files():
            if text.strip():
                continue
            if name == 'answer.md' and answer_moved:
                continue
            yield Finding('file-empty', 'error', f'`{name}` is empty',
                          unit.path, unit.real_label(lang, name))


#: A Jinja tag's insides, and a quoted string literal within them. Jinja decodes a string literal
#: with `unicode-escape`, so these are the characters that make a backslash disappear.
RE_JINJA_BODY = re.compile(r'\(§(.*?)§\)', re.DOTALL)
RE_STRING_LITERAL = re.compile(r"'([^'\n]*)'|\"([^\"\n]*)\"")
RE_PYTHON_ESCAPE = re.compile(r'(?<!\\)(?:\\\\)*\\([abfnrtv01234567xNuU])')


@check('jinja-string-escape', 'error', 'A LaTeX macro inside a Jinja string is being eaten')
def jinja_string_escape(sources):
    r"""
    `.alias('f_{\text{min}}')` does not do what it looks like. Two layers eat backslashes: YAML
    unescapes a double-quoted scalar, and Jinja then decodes the string literal with
    `unicode-escape`. `\t` becomes a tab, and `f_{<TAB>ext{min}}` sets as an italic "ext".

    It is silent -- a tab is whitespace to TeX, so the build stays green and the page is wrong.
    Volume 29 carried thirteen such lines for a month because `\mathrm` had been rewritten to
    `\text` and `\m` happens not to be an escape while `\t` is.

    The class is wide: `\rho`, `\nu`, `\alpha`, `\beta`, `\nabla`, `\varkappa`, `\forall` and
    `\times` would all corrupt. What is checked is the *parsed* value, because that is what Jinja
    receives, so the fix is a doubled backslash in a single-quoted YAML scalar.

    Only inside a `(§ … §)` tag, and inside a `derived:` value, which is a Jinja expression whole.
    LaTeX outside a tag never reaches a Python literal -- `29/starlight`'s `t'_1 = 0 … t'_2 = T`
    is two apostrophes in maths, not a string, and reporting it would be the obvious false
    positive.
    """
    def offenders(expression):
        for m in RE_STRING_LITERAL.finditer(expression):
            literal = m.group(1) if m.group(1) is not None else m.group(2)
            for esc in RE_PYTHON_ESCAPE.finditer(literal):
                yield esc.group(1)

    for unit in sources.unit_list:
        if not unit.meta:
            continue
        for key, value in (unit.meta.get('derived') or {}).items():
            if not isinstance(value, str):
                continue
            for char in offenders(value):
                yield Finding('jinja-string-escape', 'error',
                              rf'`derived.{key}` has a lone `\{char}` in a string; double it',
                              unit.path, 'meta.yaml')
        texts = [('meta.yaml', str(unit.meta.get('eq') or ''))]
        texts += [(f'{lang}/{name}' if lang else name, text) for lang, name, text in unit.files()]
        for where, text in texts:
            for tag in RE_JINJA_BODY.finditer(text):
                for char in offenders(tag.group(1)):
                    yield Finding('jinja-string-escape', 'error',
                                  rf'a lone `\{char}` in a Jinja string; double it',
                                  unit.path, where)


# --- macros nothing defines -------------------------------------------------

@check('macro-undefined', 'error', 'A macro the sources call and nothing defines')
def macro_undefined(sources):
    r"""
    A control word this file cannot decide about on its own, so it asks somebody who can.

    Whether `\Diff` exists is not a question about the sources. `core/latex/math.tex` names 191
    macros, `dgs.cls` loads 146 packages that shadow and complete each other, and the answers are
    surprising in both directions -- `\Chi` is defined (mathspec) while `\diff` is not, though
    `\diff@` is. So `core.audit.macros` puts the question to TeX in one `\ifcsname` pass over the
    whole tree and caches the answer; this reads that set and places the findings in the scope at
    hand.

    **No sweep, no findings.** `undefined_names()` returns nothing when the cache is absent, and
    nothing here guesses: an audit that has not asked must not answer. That is the quiet case this
    check is tested against, alongside the real one.

    One finding per file and macro rather than per occurrence. `TA1/2018/handouts/02` called
    `\diff` thirty-seven times in one file; thirty-seven rows say nothing the first one does not,
    and the count belongs in the message.
    """
    from core.audit import macros

    unknown = macros.undefined_names()
    if not unknown:
        return

    for unit in sources.unit_list:
        texts = [('meta.yaml', unit.meta_raw or '')]
        seen = set()
        for lang, name, text in unit.files():
            place = unit.real_label(lang, name)          # a mirrored translation is one file
            if place in seen:
                continue
            seen.add(place)
            texts.append((unit.label(lang, name), text))
        for where, text in texts:
            found = {}
            for number, line in enumerate(text.splitlines(), 1):
                for name in macros.RE_CONTROL_WORD.findall(line):
                    if name in unknown and name not in found:
                        found[name] = number
            for name, number in sorted(found.items(), key=lambda kv: kv[1]):
                times = sum(1 for m in macros.RE_CONTROL_WORD.findall(text) if m == name)
                often = f', {times} times' if times > 1 else ''
                yield Finding('macro-undefined', 'error',
                              rf'`\{name}` is not defined by anything the build loads{often}',
                              unit.path, where, number)


#: A fenced code block, and an inline code span. Markdown sets both verbatim, so a macro written
#: in one is being *named* rather than called -- which is how CLAUDE.md and the handouts discuss
#: `\qty` without tripping the check below.
RE_FENCE = re.compile(r'^[ \t]{0,3}(?P<fence>`{3,}|~{3,}).*?^[ \t]{0,3}(?P=fence)[ \t]*$',
                      re.DOTALL | re.MULTILINE)
RE_CODE_SPAN = re.compile(r'`+[^`\n]*`+')

#: A line opening with `%`. `convertor.py`'s `pre_regexes` deletes it before the page, so it is
#: not prose and nothing in it reaches a reader -- `22/heater/cs` carries a commented-out sentence
#: with a `\qtylist` in it, which was read as a siunitx macro in running text.
RE_COMMENT_LINE = re.compile(r'^%[^\n]*$', re.MULTILINE)

#: An HTML comment, which pandoc drops and which 37 files use to park the Slovak original above
#: the translation -- `23/thief-pro/ru` keeps the whole source statement that way, so a rule
#: reading it would report the Slovak twice and the Russian never. The sources write `<!--- … --->`
#: and the extra dashes are inside the ordinary delimiters, so one pattern takes both.
#:
#: **Adding it here moved nothing**, which is the only reason it is here rather than in the one
#: check that needed it: all 24 checks over all 33 naboj scopes report the same 2326 findings with
#: it and without. Two spellings of *what prose is* is how this file drifts, and the last time
#: this function gained a case it moved eight checks at once.
RE_HTML_COMMENT = re.compile(r'<!--.*?-->', re.S)


def only_prose(text):
    """
    The text with everything that is not prose blanked, newlines kept so line numbers survive.

    Display maths, inline maths, fenced blocks, code spans, commented-out lines, HTML comments
    and Jinja tags, in that order: a display has to go before an inline so that a `$$` is never
    read as two `$`.
    """
    text = without_blocks(text)
    for pattern in (RE_FENCE, RE_CODE_SPAN, RE_INLINE, RE_COMMENT_LINE, RE_HTML_COMMENT, RE_TAG):
        text = pattern.sub(lambda m: '\n' * m[0].count('\n'), text)
    return text


@check('siunitx-in-prose', 'warning', 'A siunitx macro written outside maths')
def siunitx_in_prose(sources):
    r"""
    A source is Markdown with Jinja in it, not LaTeX, so a quantity in running text is a tag or
    it is maths -- `(§ m §)` from `values:` for a number the statement gives, `$\qty{30}{\gram}$`
    for one it does not. A bare `\qty{30}{\gram}` between two words is neither.

    It survives into the booklet, which is why it has gone unnoticed for so long: xelatex loads
    siunitx and sets it perfectly. **The web is where it shows.**
    `Convertor.expand_for_the_web` reaches a prose macro before `rawtex.lua` can promote it to
    maths and expands it as though it were already there, so what lands on the page is
    `0{,}900 %` with the TeX braces showing, or `20 ` with the unit gone, or -- for `\ang` --
    the degree sign orphaned in a math span of its own and the following space eaten.

    So the quiet half of this check is everything that is *already* right: the same macro inside
    `$…$`, inside a `$$` block, inside a code span where it is being named rather than called,
    and inside a Jinja tag.

    The macro set is `RE_SI_HEAD`, not a list of its own, so the v2 spellings come with it:
    `seminar/FKS` is written in `\SI` almost throughout, and a hand-written list would have
    left that whole module unchecked, which is the mistake `SI_ARITY` records above.

    Volumes 25 and 26 are the worked examples of the fix -- `25/czechlights` writes
    `$\qty{9.73}{\ohm}$` and `$\qtylist{3.89;2.16;2.16;0.97}{\ampere}$`, both in running text,
    both in maths.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            label = unit.real_label(lang, name)
            if label in seen:
                continue
            seen.add(label)
            prose = only_prose(text)
            for m in RE_SI_HEAD.finditer(prose):
                yield Finding('siunitx-in-prose', 'warning',
                              rf'`\{m["macro"]}` is in running text; wrap it in `$…$`, or '
                              rf'declare the quantity in `values:` and write the tag',
                              unit.path, label, line_of(prose, m.start()))


# --- a reference to another problem -----------------------------------------

#: A word meaning *problem*, *task* or *example* in the eleven languages the sources are written
#: in. Spelled out per language rather than as one loose `problem\w*`, because two of the quiet
#: cases are adjectives built on the same stem: `28/alphabet` writes "one last **problematic**
#: solitaire" in English and "posledný **problémový** solitér" in Slovak, and a trailing `\w*`
#: reports both. Hence `problems?` and an explicit list of `problém`'s case endings, neither of
#: which can reach `problémový`.
#:
#: **Farsi is deliberately absent.** Its forty problems are not covered and are not pretended to
#: be: the words would have to be transcribed from a language nobody here reads, and a list that
#: is wrong is worse than a list that says it stops.
RE_PROBLEM_NOUN = (
    r'(?:úloh\w+|uloh\w+|príklad\w*|příklad\w*'
    r'|problem(?:s|u|ie|em|y|ów|ach)?|problém(?:u|e|y|om|och|ami)?'
    r'|zadani\w*|zadań'
    r'|feladat\w*|Aufgaben?'
    r'|problemas?|ejercicios?|exercícios?'
    r'|задач\w+|задани\w+|завданн\w+|приклад\w*)'
)

#: A word placing that problem relative to this one. Slavic, Germanic and Finno-Ugric put the
#: modifier first; Romance puts it after, which is why there are two patterns below rather than
#: one that accepts either order. Accepting either order everywhere is what reported
#: `23/dissolve`'s Hungarian "solve the problem with the **following** data" and
#: `28/circle-squared`'s "the **first** iteration of the problem" -- in a head-final language a
#: word after the noun modifies whatever comes next, not the noun.
RE_POSITION_BEFORE = (
    r'(?:predchádzajúc\w+|predošl\w+|predch\w+|minul\w+|nasleduj\w+|prv\w+|posledn\w+'
    r'|předchoz\w*|předcházej\w+|předeš\w+|následuj\w+|prvn\w+'
    r'|previous|preceding|prior|next|following|earlier|above|first|last'
    r'|poprzedni\w*|następn\w*|pierwsz\w*|ostatni\w*'
    r'|előző|következő|első|utolsó|fenti'
    r'|vorherig\w*|vorig\w*|vorherge\w+|nächst\w*|erste\w*|letzte\w*|obige\w*'
    r'|primer\w*|últim\w*|primeir\w*'
    r'|предыдущ\w+|следующ\w+|перв\w+|последн\w+|попередн\w+|наступн\w+|перш\w+|останн\w+)'
)
RE_POSITION_AFTER = r'(?:anterior|siguiente|seguinte|posterior|previa|prévio)'

#: *This* problem, which is not a reference to another one. `19/onion-capacity` writes
#: "elektrické pole medzi nejakými dvomi šupkami (napr. 2 a 3) je určené len nábojmi, ktoré ležia
#: na menších šupkách (v **tomto príklade** 1 a 2)" -- the digits are shell numbers and the
#: example is the one you are reading, so without this the numbered pattern below reports it.
RE_THIS = (
    r'(?:tomto|tomhle|tejto|této|tom|tým|tym|tej|naš\w+|this|our|the same'
    r'|ebben|ezen|diesem|dieser|este|esta|esse|essa|neste|nesta'
    r'|этом|нашем|данном|цьому|нашому|даному)'
)

RE_POSITIONAL_BEFORE = re.compile(rf'\b{RE_POSITION_BEFORE}\s+{RE_PROBLEM_NOUN}\b', re.I)
RE_POSITIONAL_AFTER = re.compile(rf'\b{RE_PROBLEM_NOUN}\s+{RE_POSITION_AFTER}\b', re.I)
RE_POSITIONAL_NUMBER = re.compile(
    rf'(?P<this>\b{RE_THIS}\s+)?\b{RE_PROBLEM_NOUN}\s*(?:č\.|no\.|nr\.?|#)?\s*\d+\b', re.I)


@check('positional-reference', 'warning',
       "Prose pointing at another problem by position", modules=('naboj',))
def positional_reference(sources):
    """
    A problem's prose may not refer to another problem by where it sits.

    "the previous problem", "problem 21", "the first example of this collection" -- each is a
    fact about **one document**, and a problem is not the property of one document. It is
    reused: picked out of a pool into a volume, and from this year into a selection grouped by
    tag or chosen by hand. Position is the one thing that does not survive that, and it is also
    the one kind of reference nothing can check -- a dangling `[-@sec:…]` is caught by
    `reference-dangling`, while "the previous problem" has no referent to dangle.

    **Two of the eight sites in the corpus were already wrong before any of this**, which is the
    argument for the rule in one line. `24/napkin2` is problem 25 and calls `napkin1`, problem
    14, "the previous problem"; `24/broken-cart` is problem 24 and says "Just like in previous
    problem", where problem 23 is a crane and the crossref beside it points at `broken-cart`'s
    own statement. Both have shipped. `19/onion-capacity` is the furthest gone, sending its
    reader to "the solution of problem 36 of the 2015 Náboj" -- another volume, by number.

    **The fix is `requires:` and a crossref, or no reference at all.** Where a solution genuinely
    builds on another problem, name it in the meta and point at its label, so a selection that
    omits it can say so; where it borrows a sentence or two, repeat them and let the problem
    stand alone. The ids already carry the relation in every case here --
    `deflected-speed`/`deflected-ratio`, `napkin1`/`napkin2`, `snow-thirst`/`snow-rate` -- so
    position was never the information, only a shorthand for it.

    The quiet half is four shapes that look like this and are not, each of which a looser version
    of this check reported: an adjective off the same stem (`problematic`, `problémový`), a
    modifier that in a head-final language belongs to the next word and not to the noun
    ("the problem with the following data"), "in **this** example 1 and 2" where the digits are
    not a problem number, and the whole of an HTML comment, where `23/thief-pro/ru` parks the
    Slovak original above its Russian translation.

    `23/worldbuilder` is reported and is narrative -- the exam *in the story* has a first problem
    -- so it is the `audit: {ignore: [...]}` case rather than a pattern to carve out: there is
    nothing in the sentence that distinguishes it from a real one.
    """
    for unit in sources.unit_list:
        seen = set()
        for lang, name, text in unit.files():
            label = unit.real_label(lang, name)
            if label in seen:
                continue
            seen.add(label)
            prose = only_prose(text)
            for pattern in (RE_POSITIONAL_BEFORE, RE_POSITIONAL_AFTER, RE_POSITIONAL_NUMBER):
                for m in pattern.finditer(prose):
                    if m.groupdict().get('this'):
                        continue
                    # A reference may be wrapped across a source line -- `23/thief-pro` writes
                    # "predošlej\núlohe" -- which is why this matches over the whole text and
                    # not line by line, and why the quoted fragment is re-joined before it is
                    # shown. A line-based version of this check missed three of the twenty-three.
                    quoted = ' '.join(m[0].split())
                    yield Finding(
                        'positional-reference', 'warning',
                        f'{quoted!r} places another problem rather than naming it; '
                        f'declare it in `requires:` and cross-reference its label, or make the '
                        f'solution stand alone',
                        unit.path, label, line_of(prose, m.start()))
