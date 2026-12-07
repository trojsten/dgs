"""
`core.metaedit` -- a line edit of one YAML key, and the parse that proves nothing else moved.

The cases that matter here are the ones a round-trip would get wrong for free: a comment above
the key, a comment beside it, an entry the editor must *insert* rather than replace, and a value
it must refuse to touch at all.
"""
import pytest
import yaml

from core import metaedit


COMMENTED = """\
# Why this problem ignores `answer-literal`: the answer is 100 % whatever the index is.
authors:
  idea: ['Kvík']
  problem: []
  solution: []
tags: ['optics', 'elegant']   # `elegant` because the index cancels
values:
  n:
    magnitude: 1.33
audit:
  ignore: ['answer-literal']
"""


class TestReplacingAValue:
    def test_it_sets_a_nested_list(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), ['Jaro', 'Kai'])
        assert "  idea: ['Jaro', 'Kai']\n" in out
        assert yaml.safe_load(out)['authors']['idea'] == ['Jaro', 'Kai']

    def test_it_sets_a_top_level_list(self):
        out = metaedit.assign(COMMENTED, ('tags',), ['optics'])
        assert yaml.safe_load(out)['tags'] == ['optics']

    def test_it_keeps_every_comment(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), ['Jaro'])
        assert out.startswith('# Why this problem ignores')
        assert '# `elegant` because the index cancels' in out

    def test_it_keeps_the_comment_beside_the_key_it_rewrites(self):
        out = metaedit.assign(COMMENTED, ('tags',), ['thermo'])
        assert "tags: ['thermo']   # `elegant` because the index cancels\n" in out

    def test_assigning_the_value_it_already_holds_changes_nothing(self):
        """The property the whole thing rests on, including the spacing around a comment."""
        for path in (('tags',), ('authors', 'idea'), ('authors', 'problem')):
            node = yaml.safe_load(COMMENTED)
            for key in path[:-1]:
                node = node[key]
            assert metaedit.assign(COMMENTED, path, node[path[-1]]) == COMMENTED

    def test_it_keeps_an_unusual_gap_after_the_colon(self):
        assert metaedit.assign("tags:   ['a']\n", ('tags',), ['b']) == "tags:   ['b']\n"

    def test_it_leaves_everything_else_byte_identical(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), ['Jaro'])
        changed = [(a, b) for a, b in zip(COMMENTED.splitlines(), out.splitlines()) if a != b]
        assert changed == [("  idea: ['Kvík']", "  idea: ['Jaro']")]

    def test_an_empty_list_is_written_as_one(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), [])
        assert '  idea: []\n' in out

    def test_a_hash_inside_a_value_is_not_a_comment(self):
        text = "tags: ['a # b']\n"
        assert metaedit.assign(text, ('tags',), ['c']) == "tags: ['c']\n"

    def test_an_apostrophe_is_doubled(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), ["O'Brien"])
        assert yaml.safe_load(out)['authors']['idea'] == ["O'Brien"]

    def test_a_file_with_no_trailing_newline_keeps_none(self):
        assert metaedit.assign("tags: ['a']", ('tags',), ['b']) == "tags: ['b']"


class TestInsertingAKeyThatIsNotThere:
    def test_a_role_lands_inside_its_block(self):
        text = "authors:\n  problem: ['Kvík']\ntags: []\n"
        out = metaedit.assign(text, ('authors', 'idea'), ['Jaro'])
        assert out == "authors:\n  problem: ['Kvík']\n  idea: ['Jaro']\ntags: []\n"

    def test_it_takes_the_indent_the_siblings_use(self):
        text = "authors:\n    problem: []\n"
        out = metaedit.assign(text, ('authors', 'idea'), ['Jaro'])
        assert "    idea: ['Jaro']\n" in out

    def test_a_block_with_no_children_gets_two_spaces(self):
        text = "authors:\ntags: []\n"
        out = metaedit.assign(text, ('authors', 'idea'), ['Jaro'])
        assert out == "authors:\n  idea: ['Jaro']\ntags: []\n"

    def test_a_top_level_key_lands_after_the_anchor(self):
        out = metaedit.assign(COMMENTED, ('difficulty',), 3, after=('authors', 'tags'))
        lines = out.splitlines()
        anchor = "tags: ['optics', 'elegant']   # `elegant` because the index cancels"
        assert lines[lines.index(anchor) + 1] == 'difficulty: 3'

    def test_it_goes_to_the_top_when_no_anchor_exists(self):
        out = metaedit.assign('values:\n  n: 1\n', ('difficulty',), 3, after=('tags',))
        assert out == 'difficulty: 3\nvalues:\n  n: 1\n'

    def test_a_missing_parent_is_a_refusal(self):
        with pytest.raises(metaedit.MetaEditError, match='no `authors:` block'):
            metaedit.assign('tags: []\n', ('authors', 'idea'), ['Jaro'])


class TestRemoving:
    def test_none_deletes_the_line(self):
        out = metaedit.assign(COMMENTED, ('authors', 'idea'), None)
        assert 'idea' not in yaml.safe_load(out)['authors']
        assert '  problem: []\n' in out

    def test_removing_what_is_absent_changes_nothing(self):
        assert metaedit.assign('tags: []\n', ('difficulty',), None) == 'tags: []\n'


class TestWhatItRefusesToTouch:
    """Each of these is a document shape the corpus does not have at these keys today -- and the
    refusal is what keeps that true rather than a corrupted `eq:` entry finding out later."""

    def test_a_block_sequence(self):
        text = 'tags:\n  - optics\n  - elegant\n'
        with pytest.raises(metaedit.MetaEditError, match='continues onto the next line'):
            metaedit.assign(text, ('tags',), ['thermo'])

    def test_a_block_scalar(self):
        text = 'eq:\n  first: |\n    a = b\n'
        with pytest.raises(metaedit.MetaEditError, match='continues onto the next line'):
            metaedit.assign(text, ('eq', 'first'), ['x'])

    def test_a_parent_that_is_not_a_block(self):
        with pytest.raises(metaedit.MetaEditError, match='holds a value on its own line'):
            metaedit.assign("authors: ['Kvík']\n", ('authors', 'idea'), ['Jaro'])

    def test_a_path_three_deep(self):
        with pytest.raises(metaedit.MetaEditError, match='one or two keys deep'):
            metaedit.assign('a:\n  b:\n    c: 1\n', ('a', 'b', 'c'), 1)

    def test_a_document_that_does_not_parse(self):
        with pytest.raises(metaedit.MetaEditError, match='does not parse as YAML to begin with'):
            metaedit.assign('tags: [\n', ('tags',), ['a'])

    def test_a_value_of_the_wrong_type(self):
        with pytest.raises(metaedit.MetaEditError, match='cannot write a float'):
            metaedit.assign('tags: []\n', ('difficulty',), 2.5)

    def test_a_boolean_is_refused_by_name(self):
        with pytest.raises(metaedit.MetaEditError, match='boolean'):
            metaedit.assign('tags: []\n', ('draft',), True)

    def test_a_list_of_anything_but_strings(self):
        with pytest.raises(metaedit.MetaEditError, match='strings only'):
            metaedit.assign('tags: []\n', ('tags',), [1, 2])


class TestTheKeyItFinds:
    """Indentation is the whole of the scoping, so these are the ways a naive search goes wrong."""

    def test_a_child_of_another_block_is_not_the_key(self):
        text = "values:\n  tags: ['wrong']\ntags: ['right']\n"
        out = metaedit.assign(text, ('tags',), ['edited'])
        assert yaml.safe_load(out) == {'values': {'tags': ['wrong']}, 'tags': ['edited']}

    def test_a_grandchild_is_not_a_child(self):
        text = "authors:\n  problem: []\nvalues:\n  idea: ['wrong']\n"
        out = metaedit.assign(text, ('authors', 'idea'), ['right'])
        assert yaml.safe_load(out)['values']['idea'] == ['wrong']
        assert yaml.safe_load(out)['authors']['idea'] == ['right']

    def test_a_longer_key_with_the_same_prefix_is_not_it(self):
        text = "tags_extra: ['wrong']\ntags: ['right']\n"
        out = metaedit.assign(text, ('tags',), ['edited'])
        assert yaml.safe_load(out)['tags_extra'] == ['wrong']

    def test_a_commented_out_key_is_not_it(self):
        text = "# tags: ['commented']\ntags: ['real']\n"
        out = metaedit.assign(text, ('tags',), ['edited'])
        assert out == "# tags: ['commented']\ntags: ['edited']\n"


#: Everything a name or a tag could contain that means something to a YAML reader. Both quote
#: styles are emitted by hand, so this is the only thing standing between a corpus of 1374 files
#: and a writer that is subtly wrong about one of them.
NASTY = [
    "O'Brien", 'He said "hi"', 'back\\slash', 'a # b', 'a: b', '- dash', '[br]', '{br}',
    '*star', '&anchor', '%percent', '@at', '`tick`', '!bang', '|pipe', '>gt', '?question',
    'yes', 'no', 'null', '~', 'true', 'on', 'off', '123', '1.5', '1e5', '0x10',
    '  leading', 'trailing  ', 'tab\there', 'Kvík', 'Tömáš', '日本語', ' ', '', ',comma',
    "''", '""', "'", '"', '\\', '#', ': ', ' #', '- - -',
]


class TestTheValueSurvivesBeingQuoted:
    """
    The emitter is the one piece of hand-written YAML here, so every value it writes is read
    back by PyYAML and compared with what it was handed -- on every call, not only in this file.
    """

    @pytest.mark.parametrize('text', NASTY)
    @pytest.mark.parametrize('style', ["authors:\n  idea: ['x']\n", 'authors:\n  idea: ["x"]\n'],
                             ids=['single-quoted file', 'double-quoted file'])
    def test_it_round_trips(self, style, text):
        out = metaedit.assign(style, ('authors', 'idea'), [text, 'Kvík'])
        assert yaml.safe_load(out)['authors']['idea'] == [text, 'Kvík']

    @pytest.mark.parametrize('text', NASTY)
    def test_it_round_trips_when_the_key_is_inserted(self, text):
        """The insert path writes through the same emitter, and is the one chem will take."""
        out = metaedit.assign('authors:\n  problem: []\n', ('authors', 'idea'), [text])
        assert yaml.safe_load(out)['authors']['idea'] == [text]

    def test_a_carriage_return_is_refused_because_yaml_eats_it(self):
        """
        The case the value check exists for, and it is not hypothetical: PyYAML reads `a\rb`
        inside a quoted scalar back as `a b`. The document parses, the schema sees a string and
        is content, and the name is silently not the name. Only comparing what came back with
        what was asked for catches it.
        """
        with pytest.raises(metaedit.MetaEditError, match='did not survive being quoted'):
            metaedit.assign("tags: ['a']\n", ('tags',), ['a\rb'])

    @pytest.mark.parametrize('text', ['\x00', '\x07', '\x1b', '\x7f'])
    def test_a_control_character_is_refused_rather_than_written(self, text):
        """These do not survive as themselves either, and a refusal is the only honest answer."""
        with pytest.raises(metaedit.MetaEditError):
            metaedit.assign("tags: ['a']\n", ('tags',), [text])


class TestTheParseThatProvesNothingElseMoved:
    def test_it_catches_an_emitter_that_lies(self, monkeypatch):
        """
        The other half of the net. `strip` takes the edited path out of both documents before
        comparing them, so without this check the one value a call actually wrote would be the
        one value nothing looked at.
        """
        monkeypatch.setattr(metaedit, 'render_value', lambda value, style="'": "['wrong']")
        with pytest.raises(metaedit.MetaEditError, match='did not survive being quoted'):
            metaedit.assign("tags: ['a']\n", ('tags',), ['right'])

    def test_it_catches_an_edit_that_would_lose_a_sibling(self, monkeypatch):
        # The net, exercised by breaking the thing it nets: a mutation that touches a key the
        # caller did not ask about. It must still parse, or the earlier guard catches it first.
        monkeypatch.setattr(metaedit, 'assign_at',
                            lambda lines, *a, **k: lines + ["difficulty: 3\n"])
        with pytest.raises(metaedit.MetaEditError, match='moved something other than tags'):
            metaedit.assign("authors:\n  idea: []\ntags: []\n", ('tags',), ['a'])

    def test_a_bare_block_gaining_its_first_child_is_not_a_move(self):
        # `authors:` alone loads as None and loads as a mapping once it has a role, which is a
        # type change the net must not read as collateral damage.
        out = metaedit.assign('authors:\n', ('authors', 'idea'), ['Jaro'])
        assert yaml.safe_load(out) == {'authors': {'idea': ['Jaro']}}


#: `29/drenched` reduced to the shape that caught this: an `authors:` block written in single
#: quotes, inside a file whose majority is double-quoted `derived:` expressions.
MIXED = """\
authors:
  idea: ['Kvík']
  problem: []
  solution: []
tags: ['kinematics', 'drag']
values:
  h:
    unit: "m"
  v:
    unit: "km/h"
derived:
  S: "(2 * P / (Cd * rho * v**3)).to('metre**2')"
  r: "(S / (2 * h)).to('metre')"
  result: "(Vtop + Vside).to('millilitre')"
"""


class TestWhichQuoteItWrites:
    """
    An empty list carries no quote character of its own, which is the common case here -- most
    of what this editor does is fill in a name nobody recorded. What it falls back on decides
    whether the file stays in one style.
    """

    def test_it_follows_the_siblings_and_not_the_file(self):
        # The document's majority is 11 double-quoted scalars against 3 single-quoted, and all
        # of the majority is `values:`/`derived:` -- a different kind of scalar from a name.
        out = metaedit.assign(MIXED, ('authors', 'solution'), ['Mirko'])
        assert "  solution: ['Mirko']\n" in out

    def test_it_follows_the_value_being_replaced_over_the_siblings(self):
        # The old value opens with a `"` of its own, and that beats every count.
        out = metaedit.assign(MIXED, ('derived', 'S'), 'x')
        assert '  S: "x"\n' in out

    def test_a_sibling_in_a_flow_list_is_evidence(self):
        # `idea: ['Kvík']` offers no `: '`, which is what the first version counted, so the one
        # piece of evidence in the block was invisible to it.
        assert metaedit.quote_style('', "  idea: ['Kvík']\n  problem: []\n") == "'"
        assert metaedit.quote_style('', '  idea: ["Kvik"]\n') == '"'

    def test_an_undecided_context_defers_to_the_next_one(self):
        assert metaedit.quote_style('', '  problem: []\n', 'x: "y"\n') == '"'
        assert metaedit.quote_style('', "  problem: []\n", "x: 'y'\n") == "'"

    def test_nothing_anywhere_is_single_quoted(self):
        assert metaedit.quote_style('', '', '') == "'"

    def test_a_top_level_key_reads_its_own_neighbours(self):
        out = metaedit.assign(MIXED, ('similar',), ['sinking'], after=('tags',))
        assert "similar: ['sinking']\n" in out

    def test_chem_still_gets_its_own_style(self):
        chem = 'authors:\n    idea: ["?"]\n    problem: ["?"]\n    solution: []\n'
        out = metaedit.assign(chem, ('authors', 'solution'), ['Kvík'])
        assert '    solution: ["Kvík"]\n' in out
