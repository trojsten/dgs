r"""
`/api/meta`, the route the audit grid writes a single cell through.

The thing worth pinning is not that it writes -- `/api/save` already did that -- but *what it
leaves alone*. A grid cell is set by a page that has never read the file, so the route's whole
job is to change one key and no other byte, in a corpus where 748 of 1374 metas carry comments
and several of those comments hold the argument for what they say.

Two fixtures, and the second is the point: a module **named `naboj`** over a `tmp_path` source
tree gets the real `modules.naboj.builder.renderer.CLIInterface`, because `module_cli` resolves
by name and that import needs no content checked out. So the schema that refuses a tag outside
the vocabulary here is the one the build uses, not a copy of it.
"""
import json
import pathlib
import sys

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'tools' / 'editor'))

import app                                                              # noqa: E402
from descriptors import Module, UnitKind                                # noqa: E402

DESCRIPTOR = UnitKind(
    glob='*/*/problems/*',
    levels=('competition', 'volume', 'kind', 'problem'),
    targets=('problem', 'solution', 'answer'),
    translated=('problem', 'solution'),
    render='render/{module}/{unit}/{language}/{target}.md',
    preview='output/{module}/{unit}/{language}/standalone.pdf',
)

#: A meta of the shape the corpus actually holds: a note above the block it explains, a note
#: beside the key it qualifies, and content keys under both.
META = """\
# Picked out of the pool in 2019; the numbers come from the original slide.
authors:
  idea: ['Kvík']
  problem: []
  solution: []
tags: ['kinematics']    # not `uam`: the acceleration is not constant
values:
  v0:
    symbol: 'v_0'
    magnitude: 3
    unit: 'metre / second'
audit:
  ignore: ['answer-literal']
"""

UNIT = 'phys/29/problems/thing'


def build(tmp_path, monkeypatch, name, meta=META):
    root = tmp_path / 'source' / name
    unit = root / 'phys' / '29' / 'problems' / 'thing'
    (unit / 'sk').mkdir(parents=True)
    (unit / 'sk' / 'problem.md').write_text('a problem\n')
    (unit / 'meta.yaml').write_text(meta)
    module = Module(name=name, label=name.title(), languages=True, kinds=(DESCRIPTOR,),
                    root=root, scope='volume', audit=True)
    monkeypatch.setattr(app, 'MODULES', {name: module})
    monkeypatch.setattr(app, 'REPO_ROOT', tmp_path)
    app.app.config.update(TESTING=True)
    return app.app.test_client(), unit


@pytest.fixture
def naboj(tmp_path, monkeypatch):
    """A module the real Náboj schema answers for, with no content repository in sight."""
    return build(tmp_path, monkeypatch, 'naboj')


@pytest.fixture
def widget(tmp_path, monkeypatch):
    """A module with no standalone renderer, so nothing can be asked about its values."""
    return build(tmp_path, monkeypatch, 'widget')


def put(client, module, path, value, unit=UNIT):
    return client.post(f'/api/meta/{module}/{unit}',
                       data=json.dumps({'path': path, 'value': value, 'lang': 'sk'}),
                       content_type='application/json')


class TestSettingACell:
    def test_it_sets_the_tags(self, naboj):
        client, unit = naboj
        body = put(client, 'naboj', ['tags'], ['kinematics', 'elegant']).get_json()
        assert body['ok'] and body['changed'] and body['validated']
        # The new file is not in the answer: a meta runs to kilobytes of `eq:` and the page
        # already knows what it sent.
        assert 'meta_yaml' not in body
        assert yaml.safe_load(unit.joinpath('meta.yaml').read_text())['tags'] == [
            'kinematics', 'elegant']

    def test_it_sets_an_author_role(self, naboj):
        client, unit = naboj
        assert put(client, 'naboj', ['authors', 'idea'], ['Jaro', 'Kai']).get_json()['ok']
        meta = yaml.safe_load(unit.joinpath('meta.yaml').read_text())
        assert meta['authors'] == {'idea': ['Jaro', 'Kai'], 'problem': [], 'solution': []}

    def test_it_inserts_a_difficulty_after_the_tags(self, naboj):
        """1 of the 1374 metas carries one, so inserting is the normal case for this key."""
        client, unit = naboj
        assert put(client, 'naboj', ['difficulty'], 4).get_json()['ok']
        lines = unit.joinpath('meta.yaml').read_text().splitlines()
        assert lines[lines.index('values:') - 1] == 'difficulty: 4'
        assert yaml.safe_load('\n'.join(lines))['difficulty'] == 4

    def test_emptying_a_role_is_how_a_problem_says_unrecorded(self, naboj):
        client, unit = naboj
        assert put(client, 'naboj', ['authors', 'idea'], []).get_json()['ok']
        assert yaml.safe_load(unit.joinpath('meta.yaml').read_text())['authors']['idea'] == []

    def test_an_unchanged_value_reports_no_change(self, naboj):
        client, unit = naboj
        before = unit.joinpath('meta.yaml').read_text()
        body = put(client, 'naboj', ['tags'], ['kinematics']).get_json()
        assert body['ok'] and not body['changed']
        assert unit.joinpath('meta.yaml').read_text() == before


class TestWhatItLeavesAlone:
    def test_every_comment_survives(self, naboj):
        client, unit = naboj
        put(client, 'naboj', ['authors', 'idea'], ['Jaro'])
        text = unit.joinpath('meta.yaml').read_text()
        assert text.startswith('# Picked out of the pool in 2019')
        assert '# not `uam`: the acceleration is not constant' in text

    def test_only_the_one_line_moves(self, naboj):
        client, unit = naboj
        put(client, 'naboj', ['tags'], ['uam'])
        changed = [(a, b) for a, b in zip(META.splitlines(),
                                          unit.joinpath('meta.yaml').read_text().splitlines())
                   if a != b]
        assert changed == [("tags: ['kinematics']    "
                            "# not `uam`: the acceleration is not constant",
                            "tags: ['uam']    "
                            "# not `uam`: the acceleration is not constant")]

    def test_the_rest_of_the_meta_parses_to_the_same_thing(self, naboj):
        client, unit = naboj
        put(client, 'naboj', ['tags'], ['uam'])
        after = yaml.safe_load(unit.joinpath('meta.yaml').read_text())
        before = yaml.safe_load(META)
        assert {k: v for k, v in after.items() if k != 'tags'} == {
            k: v for k, v in before.items() if k != 'tags'}


class TestWhatItRefuses:
    def test_a_tag_outside_the_vocabulary(self, naboj):
        """The mistake a grid actually makes, refused by the build's own schema."""
        client, unit = naboj
        body = put(client, 'naboj', ['tags'], ['kinematics', 'bounce']).get_json()
        assert not body['ok']
        assert unit.joinpath('meta.yaml').read_text() == META, 'the file was written anyway'

    def test_the_refusal_names_the_offending_value(self, naboj):
        """
        `schema` writes its message outside in, so the first line is `Key 'tags' error:` and the
        value that offended is on the last. A cell has room for one line and this is which one.
        """
        client, _unit = naboj
        assert 'bounce' in put(client, 'naboj', ['tags'],
                               ['kinematics', 'bounce']).get_json()['error']

    def test_a_difficulty_that_is_not_a_number(self, naboj):
        client, unit = naboj
        assert not put(client, 'naboj', ['difficulty'], ['hard']).get_json()['ok']
        assert unit.joinpath('meta.yaml').read_text() == META

    def test_a_key_outside_the_grid(self, naboj):
        """The whole file is editable through `/api/save`; this route edits the grid's columns."""
        client, unit = naboj
        assert put(client, 'naboj', ['eq', 'first'], ['x']).status_code == 400
        assert unit.joinpath('meta.yaml').read_text() == META

    def test_a_path_that_is_not_a_path(self, naboj):
        client, _unit = naboj
        assert put(client, 'naboj', [], ['x']).status_code == 400

    def test_a_missing_value(self, naboj):
        client, _unit = naboj
        response = client.post(f'/api/meta/naboj/{UNIT}', data=json.dumps({'path': ['tags']}),
                               content_type='application/json')
        assert response.status_code == 400

    def test_a_meta_that_is_a_symlink(self, tmp_path, monkeypatch):
        """`write_through`'s refusal, reached from here: a meta may arrive from GitHub as a link."""
        client, unit = build(tmp_path, monkeypatch, 'naboj')
        real = tmp_path / 'elsewhere.yaml'
        real.write_text(META)
        unit.joinpath('meta.yaml').unlink()
        unit.joinpath('meta.yaml').symlink_to(real)
        assert put(client, 'naboj', ['tags'], ['uam']).status_code == 400
        assert real.read_text() == META

    def test_a_unit_with_no_meta_at_all(self, tmp_path, monkeypatch):
        client, unit = build(tmp_path, monkeypatch, 'naboj')
        unit.joinpath('meta.yaml').unlink()
        assert put(client, 'naboj', ['tags'], ['uam']).status_code == 400


class TestAModuleWithNoSchema:
    def test_it_writes_and_says_nothing_validated_it(self, widget):
        """
        Honest rather than silent. The structural gate still holds -- the document parses either
        side of the line edit -- but no vocabulary was consulted, and the flag says so.
        """
        client, unit = widget
        body = put(client, 'widget', ['tags'], ['whatever-it-likes']).get_json()
        assert body['ok'] and body['changed'] and body['validated'] is False
        assert yaml.safe_load(unit.joinpath('meta.yaml').read_text())['tags'] == [
            'whatever-it-likes']


class TestTheVocabularyTheGridOffers:
    """
    `/api/audit/vocabulary`, which is the other half: a cell that refuses a wrong value is only
    useful next to one that offers the right ones.
    """

    def test_it_serves_the_module_s_own_tag_vocabulary(self, naboj):
        client, _unit = naboj
        body = client.get('/api/audit/vocabulary/naboj').get_json()
        # The gloss comes with it, which is the point: `oscillation` and `pendulum` are an
        # umbrella and its narrower tag, and only the gloss says which is which.
        assert body['tags']['oscillation'] == 'periodic motion about an equilibrium'

    def test_it_counts_the_people_already_credited(self, naboj):
        client, _unit = naboj
        body = client.get('/api/audit/vocabulary/naboj').get_json()
        assert body['people'] == [{'name': 'Kvík', 'n': 1}]
        assert body['metas'] == 1

    def test_the_count_is_over_every_role_and_every_unit(self, tmp_path, monkeypatch):
        """
        A name's weight is how often the corpus already credits it, anywhere -- which is what
        makes `Kvík` at 207 obviously the spelling and a one-off obviously a typo.
        """
        client, unit = build(tmp_path, monkeypatch, 'naboj', meta=META.replace(
            "  problem: []", "  problem: ['Kvík', 'Jaro']"))
        body = client.get('/api/audit/vocabulary/naboj').get_json()
        assert body['people'] == [{'name': 'Kvík', 'n': 2}, {'name': 'Jaro', 'n': 1}]

    def test_a_module_with_no_renderer_still_gets_its_people(self, widget):
        """No schema means no vocabulary to offer, and the names are read off the files anyway."""
        client, _unit = widget
        body = client.get('/api/audit/vocabulary/widget').get_json()
        assert body['tags'] == {}
        assert body['people'] == [{'name': 'Kvík', 'n': 1}]

    def test_an_unknown_module(self, naboj):
        client, _unit = naboj
        assert client.get('/api/audit/vocabulary/nothing').status_code == 400
