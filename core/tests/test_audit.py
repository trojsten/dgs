"""
Tests for the source-only audit checks.

Every check gets two tests: one that it fires on the thing it is for, and one that it stays quiet on
a case that looks like that thing and is not. The second half is the point. Each of those quiet
cases is a false positive that a hand-written version of the same sweep actually produced while
volumes 19 to 29 were being audited, and every one of them cost time to chase down.
"""
import pathlib

import pytest
import yaml

from core.audit import audit, checks, stale
from core.audit.checks import magnitudes, si_calls, strip_maths_whitespace
from core.audit.sources import SHARED_FILES, TRANSLATED_FILES, read_scope
from core.audit.status import translation_status
from tools.ninja import generate


def make_problem(tmp_path, name='widget', meta='authors:\n  idea: []\n  problem: []\n'
                                                '  solution: []\ntags: [\'kinematics\']\n',
                 files=None, shared=None, assets=()):
    """A problem directory. `files` is {language: {filename: text}}, `shared` is {filename: text}."""
    root = tmp_path / 'phys' / '99' / 'problems' / name
    root.mkdir(parents=True)
    if meta is not None:
        (root / 'meta.yaml').write_text(meta)
    for filename, text in (shared or {}).items():
        (root / filename).write_text(text)
    for lang, contents in (files or {}).items():
        (root / lang).mkdir(exist_ok=True)
        for filename, text in contents.items():
            (root / lang / filename).write_text(text)
    for asset in assets:
        (root / asset).write_text('<svg/>')
    return root


def run(tmp_path, **kwargs):
    make_problem(tmp_path, **kwargs)
    return audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/' + kwargs.get('name', 'widget')])


def volume_meta(tmp_path, problems):
    """The volume's own meta.yaml -- the `problems:` list is the running order and the build list."""
    (tmp_path / 'phys' / '99').mkdir(parents=True, exist_ok=True)
    listed = ''.join(f'  - {p}\n' for p in problems)
    (tmp_path / 'phys' / '99' / 'meta.yaml').write_text(f'problems:\n{listed}')


def ids(report):
    return {f.check for f in report.findings}


class TestSiunitxParsing:
    """Arity, because reading a range as if it were a `\\qty` invents findings out of nothing."""

    @pytest.mark.parametrize('text, values, unit', [
        (r'\qty{200}{\kilo\gram}', ['200'], r'\kilo\gram'),
        (r'\qty[per-mode=symbol]{200}{\kilo\gram}', ['200'], r'\kilo\gram'),
        (r'\qtyrange{0}{30}{\celsius}', ['0', '30'], r'\celsius'),
        (r'\qtylist{20;30;60}{\ohm}', ['20;30;60'], r'\ohm'),
        (r'\num{1.25}', ['1.25'], None),
        (r'\ang{40}', ['40'], None),
    ])
    def test_arity(self, text, values, unit):
        call, = si_calls(text)
        assert call.values == values
        assert call.unit == unit

    def test_option_group_does_not_hide_the_call(self):
        # the first version of this regex had no option group, so every `\qty[...]` was invisible
        # and the cross-language comparison reported disagreements that did not exist
        assert magnitudes(r'\qty[per-mode=symbol]{200}{\kilo\gram}') == {'200': 1}

    def test_whitespace_between_arguments(self):
        # TeX skips it, so we must: two Russian statements looked as though they lacked a number
        assert si_calls(r'\qty{10} {\centi\metre}').__next__().unit == r'\centi\metre'
        assert si_calls('\\qty{0.3}\n{\\metre}').__next__().unit == r'\metre'

    def test_range_matches_two_separate_quantities(self):
        # `\qtyrange{0}{30}{\celsius}` and `\qty{0}{\celsius} až \qty{30}{\celsius}` say the same
        # thing; 21/flat-earth writes it each way and they must not read as a disagreement
        assert magnitudes(r'\qtyrange{0}{30}{\celsius}') == \
               magnitudes(r'\qty{0}{\celsius} a \qty{30}{\celsius}')


class TestMathsWhitespace:
    def test_maths_whitespace_is_not_significant(self):
        assert strip_maths_whitespace(r'\frac{1}{2^n k}') == strip_maths_whitespace(r'\frac{1}{2^nk}')

    def test_text_whitespace_is_significant(self):
        # inside \text{} it is real text, and a difference there is a translated word
        assert strip_maths_whitespace(r'\text{a b}') != strip_maths_whitespace(r'\text{ab}')


class TestMetadata:
    def test_meta_missing(self, tmp_path):
        assert 'meta-missing' in ids(run(tmp_path, meta=None))

    def test_meta_empty(self, tmp_path):
        assert 'meta-empty' in ids(run(tmp_path, meta=''))

    def test_meta_unparseable(self, tmp_path):
        assert 'meta-unparseable' in ids(run(tmp_path, meta='authors: [\n'))

    def test_meta_invalid(self, tmp_path):
        assert 'meta-invalid' in ids(run(tmp_path, meta='tags: []\n'))

    def test_valid_meta_is_quiet(self, tmp_path):
        assert not {'meta-missing', 'meta-empty', 'meta-invalid'} & ids(run(tmp_path))

    def test_authors_empty(self, tmp_path):
        assert 'authors-empty' in ids(run(tmp_path))

    def test_author_placeholder(self, tmp_path):
        meta = ("authors:\n  idea: ['unknown']\n  problem: []\n  solution: []\n"
                "tags: ['kinematics']\n")
        assert 'author-placeholder' in ids(run(tmp_path, meta=meta))

    def test_question_mark_is_the_unknown_marker(self, tmp_path):
        # `?` is what this repo writes for "not recorded" -- chem/04 uses it in all 36 problems --
        # so it counts as unrecorded rather than as a name that would be typeset
        meta = "authors:\n  idea: ['?']\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
        report = run(tmp_path, meta=meta)
        assert 'author-placeholder' not in ids(report)
        assert 'authors-empty' in ids(report)
        assert report.stats.authors == {}

    def test_real_author_is_quiet(self, tmp_path):
        meta = "authors:\n  idea: ['Kvík']\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
        found = ids(run(tmp_path, meta=meta))
        assert 'author-placeholder' not in found and 'authors-empty' not in found

    def test_tags_empty(self, tmp_path):
        meta = 'authors:\n  idea: []\n  problem: []\n  solution: []\ntags: []\n'
        assert 'tags-empty' in ids(run(tmp_path, meta=meta))

    def test_a_mechanical_tag_alone_is_still_untagged(self, tmp_path):
        # `from-picture` was applied by a sweep to every statement with a figure, so it says
        # nothing about whether anyone has tagged the problem.
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
                "tags: ['from-picture']\n")
        assert 'tags-empty' in ids(run(tmp_path, meta=meta))

    def test_a_real_tag_beside_a_mechanical_one_is_quiet(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
                "tags: ['kinematics', 'from-picture']\n")
        assert 'tags-empty' not in ids(run(tmp_path, meta=meta))

    def test_tag_unknown(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
                "tags: ['not-a-real-tag']\n")
        assert 'tag-unknown' in ids(run(tmp_path, meta=meta))


class TestMaths:
    def test_left_right_unbalanced(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    \\left(2M + m)g\n$$\n'}}
        assert 'left-right-unbalanced' in ids(run(tmp_path, files=files))

    def test_rightarrow_is_not_a_right(self, tmp_path):
        # `\rightarrow` contains `\right`; the naive version reported every cycle problem
        files = {'sk': {'problem.md': '$$\n    1 \\rightarrow 2 \\rightarrow 3\n$$\n'}}
        assert 'left-right-unbalanced' not in ids(run(tmp_path, files=files))

    def test_right_before_a_newline_is_fine(self, tmp_path):
        # `\right` is a control word, so TeX skips the newline to find its delimiter --
        # 24/cominterna writes it this way in two languages and it compiles
        files = {'sk': {'solution.md': '$$\n    x \\left[\n        y\\right\n    ]\n$$\n'}}
        assert 'left-right-unbalanced' not in ids(run(tmp_path, files=files))

    def test_dollar_unpaired(self, tmp_path):
        files = {'en': {'problem.md': 'was $\\qty{255}{\\second}$ and \\qty{285}{\\second}$ of\n'}}
        assert 'dollar-unpaired' in ids(run(tmp_path, files=files))

    def test_escaped_dollar_is_not_a_delimiter(self, tmp_path):
        files = {'en': {'problem.md': 'it costs \\$5 and $x$ is fine\n'}}
        assert 'dollar-unpaired' not in ids(run(tmp_path, files=files))

    def test_block_indent(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n   z = 1\n$$\n'}}
        assert 'block-indent' in ids(run(tmp_path, files=files))

    def test_four_space_indent_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    z = 1\n$$\n'}}
        assert 'block-indent' not in ids(run(tmp_path, files=files))

    def test_deeper_indent_is_kept(self, tmp_path):
        # only the *minimum* matters; a continuation line lines up under an `&=`
        files = {'sk': {'solution.md': '$${\n    a &= b \\\\\n        &= c\n}$$\n'}}
        assert 'block-indent' not in ids(run(tmp_path, files=files))

    def test_aligned_shorthand(self, tmp_path):
        """
        `$${ … }$$` is a custom extension on its way out; `|align` no longer emits it.

        This check said the opposite until the filter changed -- it reported the longhand and
        asked for the shorthand, because `MathObject` had a format spec for each and the same
        equation in two spellings read as two equations. There is one spelling now.
        """
        files = {'sk': {'solution.md': '$${\n    a &= b\n}$$\n'}}
        assert 'aligned-shorthand' in ids(run(tmp_path, files=files))

    def test_the_longhand_is_quiet(self, tmp_path):
        """What `|align` writes, and what the shorthand is rewritten into anyway."""
        files = {'sk': {'solution.md':
                        '$$\n    \\begin{aligned}\n        a &= b\n    \\end{aligned}\n$$\n'}}
        assert 'aligned-shorthand' not in ids(run(tmp_path, files=files))

    def test_a_labelled_block_is_told_to_hoist(self, tmp_path):
        """
        The fix is `eq:` and `|align`, not `\\begin{aligned}` written into the source by hand.
        Rewriting it in place trades one local dialect for a block that is still a per-language
        copy, which is the duplication everything else here exists to remove.
        """
        files = {'sk': {'solution.md': '$${\n    a &= b\n}$$ {#eq:widget:first}\n'}}
        report = run(tmp_path, files=files)
        message = next(f.message for f in report.findings if f.check == 'aligned-shorthand')
        assert 'eq.first|align' in message

    def test_an_unlabelled_block_is_told_why_it_cannot(self, tmp_path):
        """
        The key becomes the label, so hoisting an unlabelled block would give a solution's
        display a number it never had and renumber everything after it.
        """
        files = {'sk': {'solution.md': '$${\n    a &= b\n}$$\n'}}
        report = run(tmp_path, files=files)
        message = next(f.message for f in report.findings if f.check == 'aligned-shorthand')
        assert 'no `{#eq:' in message and 'align' not in message

    def test_delimiter_indented(self, tmp_path):
        files = {'hu': {'solution.md': ' $$\n    a = b\n$$\n'}}
        assert 'delimiter-indented' in ids(run(tmp_path, files=files))

    def test_indented_delimiter_suppresses_block_checks(self, tmp_path):
        """
        The reason this check exists. With a delimiter at column one, `^$$` pairs one block's
        closing marker with the next block's opener and reads the prose between them as maths, so
        every block-level finding in that file is nonsense. Report the cause, not the symptoms.
        """
        files = {'hu': {'solution.md': ' $$\n    a = b\n$$\n\nprose\n\n$$\n    c = d\n$$\n'}}
        found = ids(run(tmp_path, files=files))
        assert 'delimiter-indented' in found
        assert 'block-indent' not in found

    def test_double_backslash_macro(self, tmp_path):
        files = {'hu': {'solution.md': '$${\n    a &= 0 \\\\QQText{és} b\n}$$\n'}}
        assert 'double-backslash-macro' in ids(run(tmp_path, files=files))

    def test_row_break_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': '$${\n    a &= b \\\\\n    c &= d\n}$$\n'}}
        assert 'double-backslash-macro' not in ids(run(tmp_path, files=files))

    def test_decode_damage(self, tmp_path):
        files = {'sk': {'solution.md': 'trvá $\\sqrt{}\\frac{1}{1 - v^2/c^2}$-krát dlhšie\n'}}
        assert 'decode-damage' in ids(run(tmp_path, files=files))

    def test_a_radical_with_a_radicand_is_quiet(self, tmp_path):
        """
        The check is for an *empty* group, which is what a vinculum floating off its own line
        leaves behind. Every real root, vector and arrow in the archive looks like this line, and
        a checker that matched `\\sqrt` or `\\rightarrow` at all would fire on all of them.
        """
        files = {'sk': {'solution.md':
                        'rýchlosť $\\sqrt{2gh}$, pole $\\vec{B}$, teda $a \\rightarrow b$\n'}}
        assert 'decode-damage' not in ids(run(tmp_path, files=files))


class TestLabels:
    def test_label_schema(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    a = b\n$$ {#eq:widget-first}\n'}}
        assert 'label-schema' in ids(run(tmp_path, files=files))

    def test_conforming_label_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    a = b\n$$ {#eq:widget:first}\n'}}
        assert 'label-schema' not in ids(run(tmp_path, files=files))

    def test_reference_dangling(self, tmp_path):
        files = {'sk': {'solution.md': 'see [-@eq:widget:nowhere]\n'}}
        assert 'reference-dangling' in ids(run(tmp_path, files=files))

    def test_reference_to_a_hoisted_equation_is_quiet(self, tmp_path):
        # a hoisted equation defines its label in meta.yaml, not in any source; a checker that
        # reads only the sources calls every one of them a broken reference
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "eq:\n  first: 'a = b'\n")
        files = {'sk': {'solution.md': 'see [-@eq:widget:first]\n'}}
        assert 'reference-dangling' not in ids(run(tmp_path, meta=meta, files=files))

    def test_section_reference_is_quiet(self, tmp_path):
        # the templates emit \label{sec:<problem>:problem} for every problem
        files = {'sk': {'solution.md': 'as in [-@sec:widget:problem]\n'}}
        assert 'reference-dangling' not in ids(run(tmp_path, files=files))


class TestSiunitxChecks:
    def test_literal_unit(self, tmp_path):
        files = {'en': {'problem.md': 'it is $\\qty{100}{km}$ away\n'}}
        assert 'literal-unit' in ids(run(tmp_path, files=files))

    def test_licensed_literal_unit_is_quiet(self, tmp_path):
        files = {'en': {'problem.md':
                        'a rod $\\qty[forbid-literal-units=false]{1}{grrrr}$ long\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))

    def test_a_v2_spelling_is_seen(self, tmp_path):
        # `seminar/FKS` is written in `\SI`/`\si` almost throughout, and leaving them out of the
        # macro table made every siunitx check blind to that module
        files = {'en': {'problem.md': 'at $\\SI{1}{au}$, $\\si{ly}$ and '
                                      '$\\SIrange{1}{2}{km}$\n'}}
        found = [f.message for f in run(tmp_path, files=files).findings
                 if f.check == 'literal-unit']
        assert len(found) == 3, found

    def test_a_symbolic_magnitude_is_not_a_number(self, tmp_path):
        """`parse-numbers=false` says so outright, and `n_0` is not the number zero."""
        files = {'en': {'problem.md': 'we placed $\\qty[parse-numbers=false]{n_0}{\\mole}$ in\n'},
                 'sk': {'problem.md': 'do nádoby sme vložili $n_0$ mólov\n'}}
        assert 'magnitude-disagreement' not in ids(run(tmp_path, files=files))

    def test_a_real_disagreement_is_still_seen(self, tmp_path):
        files = {'en': {'problem.md': 'a rope $\\qty{30}{\\metre}$ long\n'},
                 'sk': {'problem.md': 'lano dlhé $\\qty{75}{\\metre}$\n'}}
        assert 'magnitude-disagreement' in ids(run(tmp_path, files=files))

    def test_a_v2_call_with_real_units_is_quiet(self, tmp_path):
        files = {'en': {'problem.md': 'at $\\SI{1}{\\au}$ and $\\si{\\lightyear}$\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))

    def test_a_product_separates_its_factors_with_x(self, tmp_path):
        # `x` is the separator, not a symbol, so neither factor is a symbolic number
        files = {'en': {'problem.md':
                        'a brick $\\qtyproduct{2.5 x 1.5 x 0.5}{\\centi\\metre}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_range_second_number_is_not_a_unit(self, tmp_path):
        # reading `\qtyrange{0}{30}{\celsius}` as `\qty` makes `30` look like a literal unit
        files = {'en': {'problem.md': 'between $\\qtyrange{0}{30}{\\celsius}$\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))

    def test_symbolic_number(self, tmp_path):
        files = {'en': {'problem.md': 'area $S = \\qty{\\pi}{\\milli\\metre\\squared}$\n'}}
        assert 'symbolic-number' in ids(run(tmp_path, files=files))

    def test_uncertainty_is_quiet(self, tmp_path):
        files = {'en': {'problem.md': 'half-life $\\qty{5730 \\pm 40}{\\year}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_an_uncertainty_with_an_exponent_is_quiet(self, tmp_path):
        files = {'en': {'problem.md':
                        'stiffness $\\qty{136.7 \\pm 8.5e3}{\\newton\\per\\metre}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_bare_exponent_is_quiet(self, tmp_path):
        # `\qty{e13}{...}` means 10^13; valid siunitx, and the spelling this repo prefers
        files = {'en': {'problem.md': 'about $\\qty{e13}{\\metre}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_list_is_quiet(self, tmp_path):
        files = {'en': {'problem.md': 'resistors $\\qtylist{20;30;60}{\\ohm}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_degrees_minutes_seconds_is_quiet(self, tmp_path):
        files = {'en': {'problem.md': 'latitude $\\ang{30;15;0}$\n'}}
        assert 'symbolic-number' not in ids(run(tmp_path, files=files))

    def test_number_unparsed(self, tmp_path):
        files = {'en': {'solution.md':
                        'energy $\\qty[parse-numbers=false]{8 \\cdot 10^{-21}}{\\joule}$\n'}}
        assert 'number-unparsed' in ids(run(tmp_path, files=files))

    def test_a_closed_form_is_quiet(self, tmp_path):
        # every one of these needs the option: an exact fraction, a surd, a factorial, and `4^2`,
        # which is a power and not a power of ten -- the statement's 4 m, squared
        files = {'en': {'solution.md':
                        '$\\qty[parse-numbers=false]{\\frac{30}{13}}{\\metre}$, '
                        '$\\qty[parse-numbers=false]{20\\sqrt{3}}{\\metre}$, '
                        '$\\qty[parse-numbers=false]{10!}{\\second}$, '
                        '$\\qty[parse-numbers=false]{4^2}{\\metre\\squared}$\n'}}
        assert 'number-unparsed' not in ids(run(tmp_path, files=files))

    def test_angle_as_qty(self, tmp_path):
        files = {'en': {'problem.md': 'turned by $\\qty{60}{\\degree}$\n'}}
        assert 'angle-as-qty' in ids(run(tmp_path, files=files))

    def test_a_rate_and_a_collection_of_angles_are_quiet(self, tmp_path):
        # a rate is not an angle, and siunitx has no `\anglist` or `\angrange` for the other two
        files = {'en': {'problem.md':
                        '$\\qty{30}{\\degree\\per\\second}$, $\\qtyrange{30}{60}{\\degree}$ '
                        'and $\\qtylist{30;60}{\\degree}$\n'}}
        assert 'angle-as-qty' not in ids(run(tmp_path, files=files))

    def test_a_half_symbolic_range_is_quiet(self, tmp_path):
        # the option is per call, so the `0.5` cannot drop it on its own
        files = {'en': {'solution.md':
                        'between $\\qtyrange[parse-numbers=false]'
                        '{0.\\overline{3}}{0.5}{\\metre}$\n'}}
        assert 'number-unparsed' not in ids(run(tmp_path, files=files))


class TestUnknownUnits:
    """
    A unit macro the repository does not define -- `\\qty{90}{\\kg}`.

    **Nothing else catches these.** They compile and the booklet prints the right thing, so the
    PDF never complained; and `macro-undefined` cannot see them either, because TeX reports `\\kg`
    as *defined* -- siunitx guards the deprecated abbreviations, and `\\m` is an OT1 text command.
    A macro defined as an error is invisible to a check that only asks whether it exists. What
    breaks is the web, where units are expanded against the set the repository declares.
    """

    def test_it_fires_on_a_unit_that_is_not_ours(self, tmp_path):
        report = run(tmp_path, files={'sk': {'solution.md': r'Hmotnosť $\qty{90}{\kg}$.'}})
        assert 'unit-unknown' in ids(report)

    def test_it_names_the_macro(self, tmp_path):
        report = run(tmp_path, files={'sk': {'solution.md': r'$\SI{10}{\m}$'}})
        message = next(f.message for f in report.findings if f.check == 'unit-unknown')
        assert r'\m' in message

    @pytest.mark.parametrize('text', [
        r'$\qty{90}{\kilo\gram}$',                 # the spelling the convention asks for
        r'$\qty{3}{\metre\per\second\squared}$',   # prefixes and the two powers
        r'$\unit{\watthour}$',                      # declared in `core/latex/siunitx.tex`
        r'$\qty{1.5}{\percent}$',                   # siunitx's own, declared nowhere here
        r'$\qtyrange{1}{2}{\celsius}$',             # the unit sits in the third argument
        r'$\qty{5}{\eur}$',                        # the custom currency
        r'A sentence with \textbf{bold} and no units.',
        r'$E = \frac{1}{2} m v^2$',                 # `\frac` is not in a unit slot
    ])
    def test_it_stays_quiet_on_units_that_are_ours(self, tmp_path, text):
        """
        The quiet half, and the one that would hurt: this reads every `\\qty` in the repository,
        and a false positive on `\\metre` would bury the real findings.
        """
        report = run(tmp_path, files={'sk': {'solution.md': text}})
        assert 'unit-unknown' not in ids(report)


class TestTranslations:
    def test_magnitude_disagreement(self, tmp_path):
        files = {'sk': {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'},
                 'en': {'problem.md': 'a $\\qty{40}{\\metre}$ pole\n'}}
        assert 'magnitude-disagreement' in ids(run(tmp_path, files=files))

    def test_agreeing_translations_are_quiet(self, tmp_path):
        files = {'sk': {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'},
                 'en': {'problem.md': 'a $\\qty{30}{\\meter}$ pole\n'}}
        assert 'magnitude-disagreement' not in ids(run(tmp_path, files=files))

    def test_a_jinja_tag_is_the_same_everywhere(self, tmp_path):
        # a tag reads from meta.yaml, so it cannot differ; only literals can
        files = {'sk': {'problem.md': 'a $(§ h §)$ pole\n'},
                 'en': {'problem.md': 'a $(§ h §)$ pole\n'}}
        assert 'magnitude-disagreement' not in ids(run(tmp_path, files=files))

    def test_hardcoded_value(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "values:\n  h:\n    magnitude: 30\n    unit: 'metre'\n")
        files = {'sk': {'problem.md': 'a $(§ h §)$ pole\n'},
                 'en': {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'}}
        assert 'hardcoded-value' in ids(run(tmp_path, meta=meta, files=files))

    def test_presence(self, tmp_path):
        files = {'sk': {'problem.md': 'x\n', 'solution.md': 'y\n'}, 'en': {'problem.md': 'x\n'}}
        assert 'presence' in ids(run(tmp_path, files=files))

    def test_matching_languages_are_quiet(self, tmp_path):
        files = {'sk': {'problem.md': 'x\n'}, 'en': {'problem.md': 'x\n'}}
        assert 'presence' not in ids(run(tmp_path, files=files))


class TestFiles:
    def test_insert_picture(self, tmp_path):
        files = {'sk': {'problem.md': '\\insertPicture{belt.pdf}{40mm}\n'}}
        assert 'insert-picture' in ids(run(tmp_path, files=files))

    def test_markdown_figure_is_quiet(self, tmp_path):
        files = {'sk': {'problem.md': '![](belt.svg){height=40mm}\n'}}
        report = run(tmp_path, files=files, assets=('belt.svg',))
        assert not {'insert-picture', 'figure-missing', 'figure-unsized'} & ids(report)

    def test_figure_missing(self, tmp_path):
        files = {'sk': {'problem.md': '![](nope.svg){height=40mm}\n'}}
        assert 'figure-missing' in ids(run(tmp_path, files=files))

    def test_figure_unsized(self, tmp_path):
        files = {'sk': {'problem.md': '![](belt.svg)\n'}}
        assert 'figure-unsized' in ids(run(tmp_path, files=files, assets=('belt.svg',)))

    def test_asset_unused(self, tmp_path):
        assert 'asset-unused' in ids(run(tmp_path, assets=('orphan.svg',)))

    #: A meta whose `pictures:` declares `belt.svg` under the key `belt`.
    PICTURES_META = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
                     "tags: ['kinematics']\n"
                     "pictures:\n  belt:\n    file: belt.svg\n    height: 40mm\n")

    def test_picture_literal(self, tmp_path):
        """A hand-typed include of a file the problem's own `pictures:` already declares."""
        files = {'sk': {'problem.md': '![](belt.svg){height=40mm}\n'}}
        assert 'picture-literal' in ids(run(tmp_path, meta=self.PICTURES_META, files=files,
                                            assets=('belt.svg',)))

    def test_picture_literal_is_quiet_where_nothing_is_declared(self, tmp_path):
        """
        The same include in a problem with no `pictures:` block. A problem nobody has converted is
        not a problem with a defect in it, and every include in the repository looks like this
        until its volume is swept.
        """
        files = {'sk': {'problem.md': '![](belt.svg){height=40mm}\n'}}
        assert 'picture-literal' not in ids(run(tmp_path, files=files, assets=('belt.svg',)))

    def test_picture_literal_is_quiet_for_an_undeclared_file(self, tmp_path):
        """
        A converted problem may still include a drawing it has not declared -- the check is about
        a second spelling of one entry, not about every image in a converted unit.
        """
        files = {'sk': {'problem.md': '![](other.svg){height=40mm}\n'}}
        assert 'picture-literal' not in ids(run(tmp_path, meta=self.PICTURES_META, files=files,
                                                assets=('belt.svg', 'other.svg')))

    def test_a_declared_picture_is_not_unused(self, tmp_path):
        """
        `asset-unused` counts what the text references. Once a figure is a `pictures:` entry the
        text no longer names the file, so without this every converted drawing would be reported
        as referenced by no language.
        """
        files = {'sk': {'problem.md': '(§ pictures.belt §)\n'}}
        assert 'asset-unused' not in ids(run(tmp_path, meta=self.PICTURES_META, files=files,
                                             assets=('belt.svg',)))

    def test_a_reference_to_a_declared_picture_resolves(self, tmp_path):
        """
        `(§ pictures.belt §)` emits `{#fig:widget:belt}` at render time, so the source holds no
        label and the crossref looks broken to anything reading the sources. It is not: the
        booklet resolves it. Three references in volume 29 read as dangling until this.
        """
        files = {'sk': {'solution.md': 'see [-@fig:widget:belt]\n\n(§ pictures.belt §)\n'}}
        assert 'reference-dangling' not in ids(run(tmp_path, meta=self.PICTURES_META, files=files,
                                                   assets=('belt.svg',)))

    def test_a_reference_to_an_undeclared_picture_still_dangles(self, tmp_path):
        """The quiet half: declaring one figure must not excuse a reference to another."""
        files = {'sk': {'solution.md': 'see [-@fig:widget:nope]\n\n(§ pictures.belt §)\n'}}
        assert 'reference-dangling' in ids(run(tmp_path, meta=self.PICTURES_META, files=files,
                                               assets=('belt.svg',)))

    def test_a_declared_picture_that_does_not_exist(self, tmp_path):
        """The render refuses it too, but the audit reads sources without building anything."""
        meta = self.PICTURES_META.replace('belt.svg', 'nope.svg')
        files = {'sk': {'problem.md': '(§ pictures.belt §)\n'}}
        assert 'figure-missing' in ids(run(tmp_path, meta=meta, files=files, assets=('belt.svg',)))

    def test_encoding(self, tmp_path):
        files = {'sk': {'problem.md': 'trailing   \nand\ttab\n'}}
        assert 'encoding' in ids(run(tmp_path, files=files))

    def test_clean_file_is_quiet(self, tmp_path):
        files = {'sk': {'problem.md': 'nothing wrong here\n'}}
        assert 'encoding' not in ids(run(tmp_path, files=files))


class TestHoisting:
    def test_hoistable_equation(self, tmp_path):
        block = '$$\n    a = b\n$$ {#eq:widget:first}\n'
        files = {'sk': {'solution.md': block}, 'en': {'solution.md': block}}
        report = run(tmp_path, files=files)
        assert 'hoistable-equation' in ids(report)
        assert 'identical' in next(f.message for f in report.findings
                               if f.check == 'hoistable-equation')

    def test_whitespace_does_not_block_hoisting(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    a = b\n$$ {#eq:widget:first}\n'},
                 'en': {'solution.md': '$$\n    a =\n    b\n$$ {#eq:widget:first}\n'}}
        message, = [f.message for f in run(tmp_path, files=files).findings
                    if f.check == 'hoistable-equation']
        assert 'identical' in message

    def test_trailing_punctuation_does_not_block_hoisting(self, tmp_path):
        # `MathObject` carries it in the format spec: |disp('.') in one place, |disp in the other
        files = {'sk': {'solution.md': '$$\n    a = b.\n$$ {#eq:widget:first}\n'},
                 'en': {'solution.md': '$$\n    a = b\n$$ {#eq:widget:first}\n'}}
        message, = [f.message for f in run(tmp_path, files=files).findings
                    if f.check == 'hoistable-equation']
        assert 'identical' in message

    def test_a_translated_subscript_does_block_hoisting(self, tmp_path):
        files = {'sk': {'solution.md':
                        '$$\n    Q_{\\text{prijaté}} = 0\n$$ {#eq:widget:first}\n'},
                 'en': {'solution.md':
                        '$$\n    Q_{\\text{absorbed}} = 0\n$$ {#eq:widget:first}\n'}}
        message, = [f.message for f in run(tmp_path, files=files).findings
                    if f.check == 'hoistable-equation']
        assert 'variants' in message

    def test_one_copy_is_not_hoistable(self, tmp_path):
        files = {'sk': {'solution.md': '$$\n    a = b\n$$ {#eq:widget:first}\n'}}
        assert 'hoistable-equation' not in ids(run(tmp_path, files=files))


class TestOptOut:
    def test_a_problem_can_ignore_a_check(self, tmp_path):
        """
        Some findings are the point of the problem: `23/grammar-nazi` is deliberately misspelled,
        and `23/bats`, `27/escalator` and `28/john-doe` have invented units.
        """
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "audit:\n  ignore: ['literal-unit']\n")
        files = {'en': {'problem.md': 'a rod $\\qty{1}{grrrr}$ long\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, meta=meta, files=files))

    def test_the_opt_out_is_per_check(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "audit:\n  ignore: ['encoding']\n")
        files = {'en': {'problem.md': 'a rod $\\qty{1}{grrrr}$ long\n'}}
        assert 'literal-unit' in ids(run(tmp_path, meta=meta, files=files))


class TestLiteralUnitWrappers:
    def test_text_wrapped_unit_is_still_literal(self, tmp_path):
        # siunitx refuses `\text{...}` in a unit argument exactly as it refuses bare text;
        # chem/01/zaklínač writes `\qty{522}{\text{ľudí}}` and its solutions target would not build
        files = {'sk': {'solution.md': 'poisons $\\qty{522}{\\text{ľudí}}$\n'}}
        assert 'literal-unit' in ids(run(tmp_path, files=files))

    def test_licensed_text_wrapped_unit_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md':
                        '$\\qty[forbid-literal-units=false]{1}{\\text{konská hmotnosť}}$\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))

    def test_real_units_are_quiet(self, tmp_path):
        files = {'sk': {'solution.md': '$\\qty{645.746}{\\gram\\per\\mole}$\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))

    def test_text_mixed_with_a_real_macro_is_literal(self, tmp_path):
        # `rok\tothe{-1}` has a backslash in it and is still literal text; a genuine unit argument
        # is macros all the way down. chem/01/rádiouhlík wrote this and would not compile.
        files = {'sk': {'solution.md':
                        '$\\qty[per-mode=reciprocal]{1.21e-4}{rok\\tothe{-1}}$\n'}}
        assert 'literal-unit' in ids(run(tmp_path, files=files))

    def test_a_macro_unit_with_an_exponent_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': '$\\qty{1}{\\metre\\tothe{-1}}$\n'}}
        assert 'literal-unit' not in ids(run(tmp_path, files=files))


def statuses_of(tmp_path, **kwargs):
    """The four status verdicts for a single problem."""
    report = run(tmp_path, **kwargs)
    name = kwargs.get('name', 'widget')
    return report.statuses[f'phys/99/problems/{name}']


class TestTranslationStatus:
    def test_all_languages_written(self, tmp_path):
        files = {l: {'problem.md': 'x\n', 'solution.md': 'y\n'} for l in ('sk', 'en')}
        assert statuses_of(tmp_path, files=files)['translations'].state == 'ok'

    def test_a_missing_language(self, tmp_path):
        files = {'sk': {'problem.md': 'x\n', 'solution.md': 'y\n'},
                 'en': {'solution.md': 'y\n'}}
        status = statuses_of(tmp_path, files=files)['translations']
        assert status.state == 'missing'
        assert status.detail['languages']['en']['files']['problem.md']['state'] == 'missing'

    def test_an_empty_file(self, tmp_path):
        files = {'sk': {'problem.md': 'x\n', 'solution.md': 'y\n'},
                 'en': {'problem.md': 'x\n', 'solution.md': '   \n'}}
        status = statuses_of(tmp_path, files=files)['translations']
        assert status.state == 'partial'
        assert status.detail['languages']['en']['files']['solution.md']['state'] == 'empty'

    def test_a_mirrored_translation(self, tmp_path):
        """
        A translation nobody has written yet points at its master rather than keeping a stale copy.
        That is deliberate, and the status says which language it is waiting on.
        """
        root = make_problem(tmp_path, files={'sk': {'problem.md': 'x\n', 'solution.md': 'y\n'},
                                             'en': {'problem.md': 'x\n'}})
        (root / 'en' / 'solution.md').symlink_to('../sk/solution.md')
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        status = report.statuses['phys/99/problems/widget']['translations']
        entry = status.detail['languages']['en']['files']['solution.md']
        assert entry['state'] == 'symlink'
        assert 'mirrors sk' in entry['note']


class TestPictureStatusForDeclaredPictures:
    """
    The verdict shown on the `/audit` page for a figure declared in `pictures:`.

    **Named apart from `TestPictureStatus` below, which used to shadow it.** Two
    classes in one module may share a name and Python keeps the second; these three
    tests were therefore never collected, and they are the only coverage of a
    declared figure in the status layer. The class they hid behind covers the older
    shape, a literal `![](...)` include, which is a different question about the same
    verdict -- hence two classes, now with two names.

    Nothing exercised this verdict at all until `pictures:` existed, which is how a missing
    import that would have raised here went unnoticed for a whole commit.
    """

    META = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
            "tags: ['kinematics']\n"
            "pictures:\n  belt:\n    file: belt.svg\n    height: 40mm\n")

    def test_a_declared_picture_counts_as_included(self, tmp_path):
        """`(§ pictures.belt §)` names no file, so the drawing would otherwise read as unused."""
        files = {'sk': {'problem.md': '(§ pictures.belt §)\n'}}
        status = statuses_of(tmp_path, meta=self.META, files=files, assets=('belt.svg',))['pictures']
        assert status.state == 'ok'
        assert status.detail['declared'] == ['belt']
        assert status.detail['unused'] == []

    def test_a_declared_picture_that_does_not_exist_is_broken(self, tmp_path):
        meta = self.META.replace('belt.svg', 'nope.svg')
        files = {'sk': {'problem.md': '(§ pictures.belt §)\n'}}
        status = statuses_of(tmp_path, meta=meta, files=files, assets=('belt.svg',))['pictures']
        assert status.state == 'broken'
        assert status.detail['broken'] == ['pictures.belt: nope.svg']

    def test_a_literal_include_still_reads_as_it_did(self, tmp_path):
        """The quiet half: nothing about an unconverted problem moves."""
        files = {'sk': {'problem.md': '![](belt.svg){height=40mm}\n'}}
        status = statuses_of(tmp_path, files=files, assets=('belt.svg',))['pictures']
        assert status.state == 'ok'
        assert status.detail['declared'] == []


class TestEquationStatus:
    def test_nothing_to_deduplicate(self, tmp_path):
        # One solution, so nothing is written out twice, which is the end state rather than a
        # not-applicable: volumes 19 and 23 have Slovak solutions only and are already there.
        files = {'sk': {'solution.md': '$$\n    a = b\n$$ {#eq:widget:first}\n'}}
        assert statuses_of(tmp_path, files=files)['equations'].state == 'ok'

    def test_no_equations_at_all(self, tmp_path):
        files = {'sk': {'solution.md': 'the answer is four\n'}}
        assert statuses_of(tmp_path, files=files)['equations'].state == 'none'

    def test_duplicated_and_not_hoisted(self, tmp_path):
        block = '$$\n    a = b\n$$ {#eq:widget:first}\n'
        files = {'sk': {'solution.md': block}, 'en': {'solution.md': block}}
        status = statuses_of(tmp_path, files=files)['equations']
        assert status.state == 'missing'
        assert status.detail['duplicated'] == ['first']

    def test_hoisted(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "eq:\n  first: 'a = b'\n")
        files = {l: {'solution.md': '(§ eq.first|disp §)\n'} for l in ('sk', 'en')}
        assert statuses_of(tmp_path, meta=meta, files=files)['equations'].state == 'ok'

    def test_divergent_copies_cannot_be_hoisted(self, tmp_path):
        files = {'sk': {'solution.md':
                        '$$\n    Q_{\\text{prijaté}} = 0\n$$ {#eq:widget:first}\n'},
                 'en': {'solution.md':
                        '$$\n    Q_{\\text{absorbed}} = 0\n$$ {#eq:widget:first}\n'}}
        status = statuses_of(tmp_path, files=files)['equations']
        assert status.state == 'partial'
        assert status.detail['divergent'] == ['first']


class TestPictureStatus:
    def test_no_pictures(self, tmp_path):
        assert statuses_of(tmp_path)['pictures'].state == 'none'

    def test_properly_included(self, tmp_path):
        files = {'sk': {'problem.md': '![](belt.svg){height=40mm}\n'}}
        assert statuses_of(tmp_path, files=files,
                           assets=('belt.svg',))['pictures'].state == 'ok'

    def test_never_included(self, tmp_path):
        status = statuses_of(tmp_path, assets=('orphan.svg',))['pictures']
        assert status.state == 'partial'
        assert status.detail['unused'] == ['orphan.svg']

    def test_naming_the_built_file(self, tmp_path):
        """
        `x.pdf` where the repository holds `x.svg` still resolves, because make converts one into
        the other -- so it is a naming slip rather than a hole, and must not read as broken.
        """
        files = {'sk': {'problem.md': '![](belt.pdf){height=40mm}\n'}}
        status = statuses_of(tmp_path, files=files, assets=('belt.svg',))['pictures']
        assert status.state == 'partial'
        assert status.detail['misnamed'] and not status.detail['broken']

    def test_a_file_that_exists_nowhere_is_broken(self, tmp_path):
        files = {'sk': {'problem.md': '![](nope.svg){height=40mm}\n'}}
        status = statuses_of(tmp_path, files=files, assets=('belt.svg',))['pictures']
        assert status.state == 'broken'

    def test_a_malformed_target_is_broken(self, tmp_path):
        files = {'sk': {'solution.md': '![](belt.svg}{height=40mm}\n'}}
        report = run(tmp_path, files=files, assets=('belt.svg',))
        assert 'figure-malformed' in ids(report)


class TestValueStatus:
    def test_no_numbers(self, tmp_path):
        files = {l: {'problem.md': 'a rod of length $L$\n'} for l in ('sk', 'en')}
        assert statuses_of(tmp_path, files=files)['values'].state == 'none'

    def test_shared_number_not_extracted(self, tmp_path):
        files = {l: {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'} for l in ('sk', 'en')}
        status = statuses_of(tmp_path, files=files)['values']
        assert status.state == 'missing'
        assert status.detail['literal'] == ['30']

    def test_extracted(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "values:\n  h:\n    magnitude: 30\n    unit: 'metre'\n")
        files = {l: {'problem.md': 'a $(§ h §)$ pole\n'} for l in ('sk', 'en')}
        assert statuses_of(tmp_path, meta=meta, files=files)['values'].state == 'ok'

    def test_partly_extracted(self, tmp_path):
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "values:\n  h:\n    magnitude: 30\n    unit: 'metre'\n")
        files = {l: {'problem.md': 'a $(§ h §)$ pole in $\\qty{5}{\\second}$\n'}
                 for l in ('sk', 'en')}
        assert statuses_of(tmp_path, meta=meta, files=files)['values'].state == 'partial'

    def test_a_number_in_only_one_language_is_not_evidence(self, tmp_path):
        # it appears in one translation and not the others, so it is a translation slip or something
        # incidental -- either way not a parameter of the problem
        files = {'sk': {'problem.md': 'a pole\n'},
                 'en': {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'}}
        assert statuses_of(tmp_path, files=files)['values'].state == 'none'

    EXTRACTED = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                 "values:\n  h:\n    magnitude: 30\n    unit: 'metre'\n")
    TAGGED = {l: {'problem.md': 'a $(§ h §)$ pole\n'} for l in ('sk', 'en')}
    TYPED = {'answer.md': '$\\qty{950}{\\kilo\\gram}$\n'}

    def test_a_typed_answer_holds_the_verdict_at_partial(self, tmp_path):
        """The statement is fully extracted, so the answer is the only thing left saying `partial`."""
        status = statuses_of(tmp_path, meta=self.EXTRACTED, files=self.TAGGED,
                             shared=self.TYPED)['values']
        assert status.state == 'partial'
        assert status.detail['typed_answer'] == ['answer.md']

    def test_opting_out_of_answer_literal_frees_the_verdict(self, tmp_path):
        """
        A problem whose answer is not the output of a calculation opts out of `answer-literal`, and
        then a typed answer must stop holding the verdict at `partial`. `28/central-lamp` answers
        100 % whatever its refractive index is: nothing to compute, so nothing to report.
        """
        meta = self.EXTRACTED.replace('values:', "audit:\n  ignore: ['answer-literal']\nvalues:")
        status = statuses_of(tmp_path, meta=meta, files=self.TAGGED, shared=self.TYPED)['values']
        assert status.state == 'ok'
        assert status.detail['typed_answer'] == []

    def test_opting_out_of_another_check_does_not_free_it(self, tmp_path):
        """Per check, so an unrelated opt-out must leave the answer counted."""
        meta = self.EXTRACTED.replace('values:', "audit:\n  ignore: ['encoding']\nvalues:")
        assert statuses_of(tmp_path, meta=meta, files=self.TAGGED,
                           shared=self.TYPED)['values'].state == 'partial'

    def test_the_opt_out_does_not_excuse_an_unextracted_statement(self, tmp_path):
        """
        It frees the answer half only. `28/gravity-sudoku` had both halves wanting: an answer of 0
        by symmetry, which is not a calculation, and a cell size still written out, which is.
        """
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "audit:\n  ignore: ['answer-literal']\n")
        files = {l: {'problem.md': 'a $\\qty{30}{\\metre}$ pole\n'} for l in ('sk', 'en')}
        assert statuses_of(tmp_path, meta=meta, files=files,
                           shared=self.TYPED)['values'].state == 'missing'


class TestUnitDefinitionsAreNotParameters:
    r"""
    `\qty[forbid-literal-units=false]{1}{glg}` introduces a unit the problem invents. The 1 is
    part of the definition, not a number the statement gives, and there is no version of the
    problem where it is a 2 -- so it must not hold the `values` verdict below `ok`.

    `28/john-doe` defines three units this way, `23/bats` and `27/escalator` two apiece.
    """

    DEFINES = ('- $\\qty[forbid-literal-units=false]{1}{glg}$ is the volume he can swallow\n')

    def test_a_unit_definition_is_not_a_shared_number(self, tmp_path):
        files = {l: {'problem.md': self.DEFINES} for l in ('sk', 'en')}
        status = statuses_of(tmp_path, files=files)['values']
        assert status.state == 'none', status.detail
        assert status.detail['literal'] == []

    def test_a_real_one_is_still_counted(self, tmp_path):
        r"""The narrowness is the point: `\qty{1}{\metre}` is a number the problem gives."""
        files = {l: {'problem.md': 'a pole $\\qty{1}{\\metre}$ long\n'} for l in ('sk', 'en')}
        status = statuses_of(tmp_path, files=files)['values']
        assert status.state == 'missing'
        assert status.detail['literal'] == ['1']

    def test_an_invented_unit_with_another_magnitude_is_counted(self, tmp_path):
        """`23/bats` asks for a mass in `ugh`; the number there is a real answer, not a definition."""
        files = {l: {'problem.md': 'weighs $\\qty[forbid-literal-units=false]{5}{ugh}$\n'}
                 for l in ('sk', 'en')}
        assert statuses_of(tmp_path, files=files)['values'].detail['literal'] == ['5']


class TestVolumeListing:
    """
    The volume meta's `problems:` list is what `ContextVolume` iterates, so it decides both the
    order and what gets built at all. Volume 19 listed `onion` for years after the directory became
    `onion-capacity`: the booklet built, exited 0, and printed `Missing file ...!` on page 42.
    """

    def test_unlisted_problem_fires(self, tmp_path):
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['something-else'])
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'unit-unlisted' in ids(report)

    def test_listed_problem_is_quiet(self, tmp_path):
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget'])
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'unit-unlisted' not in ids(report)

    def test_no_volume_meta_is_quiet(self, tmp_path):
        """A scope with no list to check against is not a scope where everything is unlisted."""
        assert 'unit-unlisted' not in ids(run(tmp_path))

    def test_listed_with_no_directory_fires(self, tmp_path):
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget', 'onion'])
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'listed-missing' in ids(report)
        assert any('onion' in f.message for f in report.findings if f.check == 'listed-missing')

    def test_every_listed_problem_present_is_quiet(self, tmp_path):
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget'])
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'listed-missing' not in ids(report)

    def test_order_follows_the_meta_not_the_alphabet(self, tmp_path):
        for name in ('alpha', 'beta', 'gamma'):
            make_problem(tmp_path, name=name)
        volume_meta(tmp_path, ['gamma', 'alpha', 'beta'])
        sources = read_scope(tmp_path, 'naboj', 'phys/99',
                             [f'phys/99/problems/{n}' for n in ('alpha', 'beta', 'gamma')])
        assert [u.name for u in sources.unit_list] == ['gamma', 'alpha', 'beta']
        assert [u.order for u in sources.unit_list] == [0, 1, 2]

    def test_unlisted_units_sort_last_and_keep_their_place(self, tmp_path):
        """An unlisted problem still has to appear, or the audit hides the thing worth seeing."""
        for name in ('alpha', 'beta', 'stray'):
            make_problem(tmp_path, name=name)
        volume_meta(tmp_path, ['beta', 'alpha'])
        sources = read_scope(tmp_path, 'naboj', 'phys/99',
                             [f'phys/99/problems/{n}' for n in ('alpha', 'beta', 'stray')])
        assert [u.name for u in sources.unit_list] == ['beta', 'alpha', 'stray']
        assert sources.unit_list[-1].order is None


def make_repo(tmp_path, built=(), beside_the_scope=(), languages=(), built_languages=()):
    """
    A repository shape rather than a bare module root, because `build-orphan` is the one check
    that looks outside `source/` and has to find `build/` beside it.

    `built` names directories to create under both mirrors at the unit level; `beside_the_scope`
    names directories to create one level up, where the generated aggregates live. `languages`
    names the translations the scope has, and `built_languages` the ones its mirrors hold --
    which is how a dropped translation is staged, by listing it in the second and not the first.
    """
    module_root = tmp_path / 'source' / 'naboj'
    module_root.mkdir(parents=True)
    make_problem(module_root, name='widget')
    for name in languages:
        target = module_root / 'phys' / '99' / 'languages' / name
        target.mkdir(parents=True)
        (target / 'meta.yaml').write_text('booklet:\n    contents:\n        problems: True\n')
    for stage in ('render', 'build'):
        for name in built:
            target = tmp_path / stage / 'naboj' / 'phys' / '99' / 'problems' / name
            target.mkdir(parents=True)
            (target / 'solution.tex').write_text('stale')
        for name in beside_the_scope:
            target = tmp_path / stage / 'naboj' / 'phys' / '99' / name
            target.mkdir(parents=True)
            (target / 'answers.tex').write_text('generated')
        for name in built_languages:
            target = tmp_path / stage / 'naboj' / 'phys' / '99' / 'languages' / name
            target.mkdir(parents=True)
            (target / 'booklet.tex').write_text('stale')
    return module_root


class TestBuildOrphans:
    """
    What is left under `build/` and `render/` when a problem is renamed. Make cannot clear it up
    -- a target whose prerequisite has vanished has no rule left to remove it -- so the booklet
    goes on including the stale `.tex` through `\\protectedInput`.

    The quiet cases are the point here. A first version that merely asked "is there a source
    directory of this name" called **567** directories stale across the repository, because
    `build/` is full of generated ones that never had a source: `answers/`, `solutions/`,
    `build/core/`, every aggregate a template produces.
    """

    def test_renamed_problem_leaves_an_orphan(self, tmp_path):
        module_root = make_repo(tmp_path, built=('widget', 'old-name'))
        report = audit(module_root, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'build-orphan' in ids(report)
        messages = [f.message for f in report.findings if f.check == 'build-orphan']
        assert len(messages) == 2                               # one per mirror
        assert all('old-name' in m for m in messages)
        assert not any('widget' in m for m in messages)

    def test_a_built_unit_that_still_has_its_source_is_quiet(self, tmp_path):
        module_root = make_repo(tmp_path, built=('widget',))
        assert 'build-orphan' not in ids(audit(module_root, 'naboj', 'phys/99',
                                               ['phys/99/problems/widget']))

    def test_a_generated_directory_beside_the_scope_is_quiet(self, tmp_path):
        """`answers/` and `solutions/` are built from templates and never had a source."""
        module_root = make_repo(tmp_path, built=('widget',),
                                beside_the_scope=('answers', 'solutions', 'languages'))
        assert 'build-orphan' not in ids(audit(module_root, 'naboj', 'phys/99',
                                               ['phys/99/problems/widget']))

    def test_a_tree_that_was_never_built_is_quiet(self, tmp_path):
        """No `build/` at all reports nothing, as `macro-undefined` does without its sweep."""
        module_root = make_repo(tmp_path)
        for stage in ('render', 'build'):
            assert not (tmp_path / stage).exists()
        assert 'build-orphan' not in ids(audit(module_root, 'naboj', 'phys/99',
                                               ['phys/99/problems/widget']))

    def test_a_dropped_translation_leaves_an_orphan(self, tmp_path):
        r"""
        The case the unit sweep cannot see: `languages/` is not a place units live, so a stale
        `build/naboj/phys/29/languages/uk/` sits there unnoticed -- and the language documents
        are pattern rules, so it is enough to build a whole booklet from. Volume 29 printed a
        40-page Ukrainian problems booklet that way, out of a volume that has `en`, `es`, `sk`.
        """
        module_root = make_repo(tmp_path, built=('widget',),
                                languages=('sk',), built_languages=('sk', 'uk'))
        report = audit(module_root, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        messages = [f.message for f in report.findings if f.check == 'build-orphan']
        assert len(messages) == 2                               # one per mirror
        assert all('languages/uk' in m for m in messages)
        assert not any('languages/sk' in m for m in messages)

    def test_a_translation_that_still_has_its_source_is_quiet(self, tmp_path):
        module_root = make_repo(tmp_path, built=('widget',),
                                languages=('sk', 'en'), built_languages=('sk', 'en'))
        assert 'build-orphan' not in ids(audit(module_root, 'naboj', 'phys/99',
                                               ['phys/99/problems/widget']))

    def test_a_module_with_no_languages_at_all_is_quiet(self, tmp_path):
        """
        Seminar's shape. There is no `source/<scope>/languages/`, so there is no notion of a
        language directory here and the pass yields nothing -- it is self-limiting rather than
        a rule about naboj. The built `languages/` below would otherwise be a tempting orphan.
        """
        module_root = make_repo(tmp_path, built=('widget',), beside_the_scope=('languages',))
        assert 'build-orphan' not in ids(audit(module_root, 'naboj', 'phys/99',
                                               ['phys/99/problems/widget']))

    def test_remove_takes_the_directory_and_reports_what_went(self, tmp_path):
        module_root = make_repo(tmp_path, built=('widget', 'old-name'))
        sources = read_scope(module_root, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        found = stale.orphans(sources)
        assert [o.stage for o in found] == ['render', 'build']
        assert stale.remove(found[0]) == 1
        assert not found[0].path.exists()
        assert (tmp_path / 'render' / 'naboj' / 'phys' / '99' / 'problems' / 'widget').is_dir()

    def test_remove_unlinks_a_symlink_rather_than_following_it(self, tmp_path):
        """`source/` holds 84 symlinks; a prune that followed one would delete outside the tree."""
        module_root = make_repo(tmp_path, built=('widget', 'old-name'))
        outside = tmp_path / 'precious.md'
        outside.write_text('not ours to delete')
        orphan_dir = tmp_path / 'render' / 'naboj' / 'phys' / '99' / 'problems' / 'old-name'
        (orphan_dir / 'link.md').symlink_to(outside)
        sources = read_scope(module_root, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        stale.remove(next(o for o in stale.orphans(sources) if o.stage == 'render'))
        assert outside.read_text() == 'not ours to delete'

    def test_fingerprint_ignores_the_order(self, tmp_path):
        """Reordering the meta must not call every cached build stale."""
        for name in ('alpha', 'beta'):
            make_problem(tmp_path, name=name)
        paths = ['phys/99/problems/alpha', 'phys/99/problems/beta']
        volume_meta(tmp_path, ['alpha', 'beta'])
        first = read_scope(tmp_path, 'naboj', 'phys/99', paths).fingerprint()
        volume_meta(tmp_path, ['beta', 'alpha'])
        assert read_scope(tmp_path, 'naboj', 'phys/99', paths).fingerprint() == first


class TestTranslationDetail:
    """
    The per-language columns read this, so it has to say what happened to every file -- not only
    the two that decide the verdict.
    """

    def _status(self, tmp_path, **kwargs):
        make_problem(tmp_path, **kwargs)
        sources = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        return translation_status(sources.unit_list[0], ['sk', 'en'])

    def test_required_files_are_reported_per_language(self, tmp_path):
        s = self._status(tmp_path, files={'sk': {'problem.md': 'text', 'solution.md': 'text'},
                                          'en': {'problem.md': 'text'}})
        assert s.detail['languages']['sk']['files']['solution.md']['state'] == 'ok'
        assert s.detail['languages']['en']['files']['solution.md']['state'] == 'missing'

    def test_empty_is_not_missing(self, tmp_path):
        s = self._status(tmp_path, files={'sk': {'problem.md': 'text', 'solution.md': '  \n'},
                                          'en': {'problem.md': 'text', 'solution.md': 'text'}})
        assert s.detail['languages']['sk']['files']['solution.md']['state'] == 'empty'

    def test_an_optional_extra_is_reported_where_it_is_absent(self, tmp_path):
        """Once one language carries an extra, another not carrying it is a gap worth showing."""
        s = self._status(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'b', 'answer-extra.md': 'c'},
            'en': {'problem.md': 'a', 'solution.md': 'b'},
        })
        assert s.detail['languages']['en']['files']['answer-extra.md']['state'] == 'missing'
        assert s.detail['languages']['sk']['files']['answer-extra.md']['required'] is False
        assert s.detail['languages']['sk']['files']['problem.md']['required'] is True

    def test_an_absent_optional_extra_does_not_spoil_the_verdict(self, tmp_path):
        """`trans` answers "is this translated"; an answer sheet extra does not change the answer."""
        s = self._status(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'b', 'answer-extra.md': 'c'},
            'en': {'problem.md': 'a', 'solution.md': 'b'},
        })
        assert s.detail['languages']['en']['state'] == 'ok'
        assert s.state == 'ok'

    def test_no_extras_means_only_the_required_two(self, tmp_path):
        s = self._status(tmp_path, files={'sk': {'problem.md': 'a', 'solution.md': 'b'},
                                          'en': {'problem.md': 'a', 'solution.md': 'b'}})
        assert s.detail['order'] == ['problem.md', 'solution.md']

    def test_a_mirror_names_the_language_it_mirrors(self, tmp_path):
        """The cell shows `\u2192en`, so the target has to be a field and not only prose."""
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'b'},
                            'en': {'problem.md': 'a'}})
        link = tmp_path / 'phys' / '99' / 'problems' / 'widget' / 'en' / 'solution.md'
        link.symlink_to('../sk/solution.md')
        sources = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        entry = (translation_status(sources.unit_list[0], ['sk', 'en'])
                 .detail['languages']['en']['files']['solution.md'])
        assert entry['state'] == 'symlink'
        assert entry['language'] == 'sk'

    def test_a_link_that_is_not_a_language_names_none(self, tmp_path):
        """`link_language` returning None must not put a path fragment in a two-character cell."""
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'b'},
                            'en': {'problem.md': 'a'}})
        elsewhere = tmp_path / 'phys' / '99' / 'shared-solution.md'
        elsewhere.write_text('b')
        link = tmp_path / 'phys' / '99' / 'problems' / 'widget' / 'en' / 'solution.md'
        link.symlink_to('../../../shared-solution.md')
        sources = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        entry = (translation_status(sources.unit_list[0], ['sk', 'en'])
                 .detail['languages']['en']['files']['solution.md'])
        assert entry['state'] == 'symlink'
        assert entry['language'] is None
        assert 'shared-solution.md' in entry['note']

    def test_a_missing_language_directory_has_no_file_detail(self, tmp_path):
        """One dash for the language, not one mark per file it does not have."""
        s = self._status(tmp_path, files={'sk': {'problem.md': 'a', 'solution.md': 'b'}})
        assert s.detail['languages']['en'] == {'state': 'missing', 'note': 'no directory'}


class TestFileFamiliesMatchTheBuild:
    """
    `modules/naboj/editor.yaml` mirrors the build's two file families, and the audit page reads the
    mirror. If the build gains a file and the descriptor does not, the page silently stops having a
    column for it -- so the mirror is pinned here rather than trusted.

    **The authority is the graph generator, because it is what builds.** This used to regex
    `modules/naboj/module.mk` for the `$(foreach filename,…)` driving each rule family, which was
    right when make was the build and wrong afterwards: every entry point has gone through
    `tools.ninja.generate` since it replaced the Makefile, so the pin was anchoring the living
    descriptor to a layer nothing ran. Make is gone and this reads the constants the graph is
    actually emitted from.
    """

    def families_from_generator(self):
        return {'translated': list(generate.TRANSLATED), 'shared': list(generate.SHARED)}

    def families_from_descriptor(self):
        spec = yaml.safe_load(pathlib.Path('modules/naboj/editor.yaml').read_text())
        kind = spec['units'][0]
        translated = list(kind['translated'])
        shared = [t for t in kind['targets'] if t not in translated]
        return {'translated': translated, 'shared': shared}

    def test_the_descriptor_lists_what_the_graph_builds(self):
        graph = self.families_from_generator()
        desc = self.families_from_descriptor()
        assert sorted(desc['translated']) == sorted(graph['translated'])
        assert sorted(desc['shared']) == sorted(graph['shared'])

    def test_the_audit_defaults_match_the_descriptor(self):
        """`core.audit` falls back to its own copy when no caller says; it must be the same copy."""
        desc = self.families_from_descriptor()
        assert sorted(TRANSLATED_FILES) == sorted(f'{n}.md' for n in desc['translated'])
        assert sorted(SHARED_FILES) == sorted(f'{n}.md' for n in desc['shared'])

    def test_a_file_the_rules_define_is_a_column_even_where_nothing_has_it(self, tmp_path):
        """`present_translated` narrows to the volume; the rules decide the order and the vocabulary."""
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'answer-extra.md': 'c'}})
        s = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert s.present_translated() == ('problem.md', 'answer-extra.md')

    def test_an_unexpected_file_is_not_hidden(self, tmp_path):
        """A file no rule defines still has to show up, or the table lies by omission."""
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'b', 'notes.md': 'c'}})
        s = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        st = translation_status(s.unit_list[0], ['sk'], s.translated_files)
        assert 'notes.md' in st.detail['order']

    def test_shared_files_are_reported_from_the_rules(self, tmp_path):
        make_problem(tmp_path, name='widget',
                     shared={'answer.md': '42', 'answer-interval.md': '40-44'},
                     files={'sk': {'problem.md': 'a', 'solution.md': 'b'}})
        s = read_scope(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert s.present_shared() == ('answer.md', 'answer-interval.md')


class TestHoistableKeys:
    """A suggestion that cannot be carried out is worse than no suggestion."""

    def _twice(self, tmp_path, label):
        block = ('$$\n    x = 1\n$$ {#eq:widget:' + label + '}\n')
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'text\n' + block},
                            'en': {'problem.md': 'a', 'solution.md': 'text\n' + block}})
        return ids(audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget']))

    def test_a_plain_label_is_reported(self, tmp_path):
        assert 'hoistable-equation' in self._twice(tmp_path, 'tau')

    def test_a_hyphenated_label_is_not(self, tmp_path):
        """`eq.stone-x` parses as `eq.stone - x`, so there is no way to reference it."""
        assert 'hoistable-equation' not in self._twice(tmp_path, 'stone-x')

    def test_a_mirrored_translation_is_not_a_second_copy(self, tmp_path):
        """
        `27/brakemaster` reported seven copies of what is written five times, because `cs` and `es`
        are symlinks. One equation reachable through two language paths is one equation.
        """
        block = '$$\n    x = 1\n$$ {#eq:widget:tau}\n'
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'text\n' + block},
                            'cs': {'problem.md': 'a'}})
        root = tmp_path / 'phys' / '99' / 'problems' / 'widget'
        (root / 'cs' / 'solution.md').symlink_to('../sk/solution.md')
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'hoistable-equation' not in ids(report)
        status = report.statuses['phys/99/problems/widget']['equations']
        assert status.detail['duplicated'] == []

    def test_two_real_files_still_count(self, tmp_path):
        block = '$$\n    x = 1\n$$ {#eq:widget:tau}\n'
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'text\n' + block},
                            'en': {'problem.md': 'a', 'solution.md': 'text\n' + block}})
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'hoistable-equation' in ids(report)

    def test_unnameable_is_its_own_category(self, tmp_path):
        """Identical everywhere and still unhoistable is not the same as differing."""
        block = '$$\n    x = 1\n$$ {#eq:widget:stone-x}\n'
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'text\n' + block},
                            'en': {'problem.md': 'a', 'solution.md': 'text\n' + block}})
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        status = report.statuses['phys/99/problems/widget']['equations']
        assert status.detail['unnameable'] == ['stone-x']
        assert status.detail['divergent'] == []
        assert 'not a usable key' in status.summary


class TestLabellingRule:
    """
    Náboj's rule is asymmetric: every display block in a solution carries a label, and no block
    outside a solution carries one. Both halves need a check, and each needs a case where the
    opposite file kind must stay quiet.
    """

    BLOCK = '$$\n    x = 1\n$$'
    LABELLED = '$$\n    x = 1\n$$ {#eq:widget:tau}'

    def test_an_unlabelled_block_in_a_solution_fires(self, tmp_path):
        assert 'solution-unlabelled' in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'text\n' + self.BLOCK + '\n'}}))

    def test_a_labelled_block_in_a_solution_is_quiet(self, tmp_path):
        assert 'solution-unlabelled' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'text\n' + self.LABELLED + '\n'}}))

    def test_an_unlabelled_block_in_a_statement_is_quiet(self, tmp_path):
        """The rule is asymmetric; a statement is where an unlabelled block belongs."""
        found = ids(run(tmp_path, files={
            'sk': {'problem.md': 'text\n' + self.BLOCK + '\n', 'solution.md': 'a'}}))
        assert 'solution-unlabelled' not in found
        assert 'problem-labelled' not in found

    def test_a_labelled_block_in_a_statement_fires(self, tmp_path):
        assert 'problem-labelled' in ids(run(tmp_path, files={
            'sk': {'problem.md': 'text\n' + self.LABELLED + '\n', 'solution.md': 'a'}}))

    def test_a_block_closing_a_footnote_is_exempt(self, tmp_path):
        """`$$]` closes the footnote; a label after that would sit outside it and change the page."""
        footnote = 'text^[a note\n' + self.BLOCK + '] and on\n'
        assert 'solution-unlabelled' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': footnote}}))

    def test_an_ordinary_block_is_still_required_to_have_one(self, tmp_path):
        """The exemption is for the footnote, not for anything that happens to follow a block."""
        assert 'solution-unlabelled' in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'text\n' + self.BLOCK + ' and on\n'}}))

    def test_a_mirrored_solution_is_not_a_second_unlabelled_block(self, tmp_path):
        """One block reachable through two language paths is one finding, not two."""
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': 'text\n' + self.BLOCK + '\n'},
                            'cs': {'problem.md': 'a'}})
        root = tmp_path / 'phys' / '99' / 'problems' / 'widget'
        (root / 'cs' / 'solution.md').symlink_to('../sk/solution.md')
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert len([f for f in report.findings if f.check == 'solution-unlabelled']) == 1


class TestHoistableInline:
    r"""
    Inline maths written out in two languages of one problem.

    `hoistable-equation` does this for display blocks but cannot reach inline maths: it groups by
    the `{#eq:…}` label and inline maths has none, so the key here is the normalised body.

    Half of these are the quiet cases, and they carry the rule. Most repeated inline maths is `$v$`
    and `$m$` -- 70 % of distinct fragments in phys already appear in two or more languages -- so
    what the check must get right is everything it declines to report.
    """

    def two(self, tmp_path, sk, en):
        return ids(run(tmp_path, files={'sk': {'solution.md': sk}, 'en': {'solution.md': en}}))

    # ------------------------------------------------------------------ it fires

    def test_the_same_statement_in_two_languages(self, tmp_path):
        span = 'teda $F_g = mg \\sin \\alpha$ a potom\n'
        assert 'hoistable-inline' in self.two(tmp_path, span, span)

    def test_an_inequality_is_a_statement_too(self, tmp_path):
        span = 'teda $T_1 < T_H < T_2$ a potom\n'
        assert 'hoistable-inline' in self.two(tmp_path, span, span)

    def test_two_spellings_are_one_fragment_and_say_so(self, tmp_path):
        """
        `$a = b$` and `$a=b$` are the same maths, and that they are written both ways is the
        argument for hoisting rather than an obstacle to it.
        """
        report = run(tmp_path, files={
            'sk': {'solution.md': 'teda $F_g = mg \\sin \\alpha$ tu\n'},
            'en': {'solution.md': 'so $F_g=mg\\sin\\alpha$ here\n'}})
        found = [f for f in report.findings if f.check == 'hoistable-inline']
        assert len(found) == 1, found
        assert '2 spellings' in found[0].message

    # ------------------------------------------------------------------ it stays quiet

    def test_one_copy_is_not_hoistable(self, tmp_path):
        assert 'hoistable-inline' not in self.two(
            tmp_path, 'teda $F_g = mg \\sin \\alpha$ tu\n', 'nothing here\n')

    def test_a_short_span_is_quiet(self, tmp_path):
        """`$a = b$` is seven characters and `(§ eq.ab|inl §)` is fifteen."""
        assert 'hoistable-inline' not in self.two(tmp_path, 'so $a = b$ x\n', 'so $a = b$ x\n')

    def test_an_siunitx_option_is_not_a_relation(self, tmp_path):
        r"""`\qty[per-mode = symbol]{…}` is a key and a value, not a statement."""
        span = 'so $\\qty[per-mode = symbol]{2.2e-11}{\\metre\\per\\second}$ x\n'
        assert 'hoistable-inline' not in self.two(tmp_path, span, span)

    def test_a_literal_quantity_belongs_in_values(self, tmp_path):
        """`(§ x.eq §)` prints `symbol = value` and picks the relation by `prints_exactly`."""
        span = 'so $\\alpha = \\ang{45.000}$ x\n'
        assert 'hoistable-inline' not in self.two(tmp_path, span, span)

    def test_a_translated_subscript_belongs_in_words(self, tmp_path):
        """
        The judgement `hoistable-equation` already makes: an undeclared subscript abbreviating a
        prose word is *meant* to follow the language, so hoisting it would be wrong.
        """
        assert 'hoistable-inline' not in self.two(
            tmp_path, 'teda $F_{\\text{miska}} = Mg$ tu\n', 'so $F_{\\text{bowl}} = Mg$ here\n')

    def test_a_mirrored_translation_is_not_a_second_copy(self, tmp_path):
        span = 'teda $F_g = mg \\sin \\alpha$ tu\n'
        make_problem(tmp_path, name='widget',
                     files={'sk': {'problem.md': 'a', 'solution.md': span},
                            'cs': {'problem.md': 'a'}})
        root = tmp_path / 'phys' / '99' / 'problems' / 'widget'
        (root / 'cs' / 'solution.md').symlink_to('../sk/solution.md')
        report = audit(tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])
        assert 'hoistable-inline' not in ids(report)

    def test_a_display_block_is_not_read_as_inline(self, tmp_path):
        block = '$$\n    F_g = mg \\sin \\alpha\n$$ {#eq:widget:g}\n'
        assert 'hoistable-inline' not in self.two(tmp_path, block, block)


class TestInlineLength:
    """Long inline maths is worth hoisting; ordinary inline maths is not, and there is a lot of it."""

    def test_a_long_span_fires(self, tmp_path):
        long_maths = '$' + 'a + ' * 30 + 'b$'
        assert 'inline-long' in ids(run(tmp_path, files={
            'sk': {'problem.md': f'text {long_maths} more', 'solution.md': 'a'}}))

    def test_an_ordinary_span_is_quiet(self, tmp_path):
        """The median span is seven characters; flagging those would bury everything else."""
        assert 'inline-long' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'the speed $v = v_0 - at$ falls', 'solution.md': 'a'}}))

    def test_a_display_block_is_not_read_as_inline(self, tmp_path):
        """`$$` masked first: otherwise one long display block reads as two inline spans."""
        block = '$$\n    ' + 'a + ' * 40 + 'b\n$$ {#eq:widget:long}\n'
        assert 'inline-long' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'text\n' + block}}))


class TestWordSubscripts:
    """A word subscript is upright; a label is not a word."""

    def test_a_bare_word_subscript_fires(self, tmp_path):
        assert 'subscript-unwrapped' in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'the energy $E_{kin}$ is'}}))

    def test_a_wrapped_one_is_quiet(self, tmp_path):
        assert 'subscript-unwrapped' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'the energy $E_{\\text{kin}}$ is'}}))

    def test_capitals_are_labels_not_words(self, tmp_path):
        """`T_{KJ}` is the time from K to J; upright roman would be wrong."""
        assert 'subscript-unwrapped' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'the time $T_{KJ}$ and $c_{Kx}$'}}))

    def test_a_single_letter_is_a_symbol(self, tmp_path):
        assert 'subscript-unwrapped' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'the speed $v_0$ and $v_x$'}}))

    def test_an_identifier_in_a_template_tag_is_not_a_subscript(self, tmp_path):
        """`(§ t_up - t_down §)` names two `values:` entries. 220 of these were false positives."""
        assert 'subscript-unwrapped' not in ids(run(tmp_path, files={
            'sk': {'problem.md': 'a', 'solution.md': 'lasts $(§ t_{up} - t_{down} §)$ seconds'}}))


class TestAnswerLiteral:
    """
    An answer is the result of the problem, so it should be computed. `value_status` cannot see this:
    it reads the statement, to ask whether the numbers the problem is *given* are named.
    """

    def test_a_typed_answer_fires(self, tmp_path):
        found = ids(run(tmp_path, shared={'answer.md': '$\\qty{950}{\\kilo\\gram}$\n'}))
        assert 'answer-literal' in found

    def test_an_answer_that_reads_a_value_is_quiet(self, tmp_path):
        assert 'answer-literal' not in ids(run(tmp_path, shared={
            'answer.md': '$(§ result|f0 §)$\n'}))

    def test_a_non_numeric_answer_is_quiet(self, tmp_path):
        """226 answers are a chemical formula or a word. There is nothing to compute."""
        assert 'answer-literal' not in ids(run(tmp_path, shared={
            'answer.md': '\\ce{Hg}, \\ce{Ra}, \\ce{Li}\n'}))

    def test_an_empty_answer_is_quiet(self, tmp_path):
        assert 'answer-literal' not in ids(run(tmp_path, shared={'answer.md': '\n'}))

    def test_a_bare_integer_is_quiet(self, tmp_path):
        """`chem/01/ciment` answers `12`. Not a quantity, so not a `values:` candidate."""
        assert 'answer-literal' not in ids(run(tmp_path, shared={'answer.md': '12\n'}))

    def test_the_verdict_notices_a_typed_answer(self, tmp_path):
        """A statement fully extracted but an answer still typed is `partial`, not `ok`."""
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
                "tags: ['kinematics']\nvalues:\n  v:\n    magnitude: 3\n    unit: 'metre'\n")
        report = audit(*_scope(tmp_path, meta=meta,
                              shared={'answer.md': '$\\qty{950}{\\kilo\\gram}$\n'},
                              files={'sk': {'problem.md': 'no numbers here'}}))
        status = report.statuses['phys/99/problems/widget']['values']
        assert status.state == 'partial'
        assert 'answer.md' in status.summary


def _scope(tmp_path, **kwargs):
    make_problem(tmp_path, **kwargs)
    return (tmp_path, 'naboj', 'phys/99', ['phys/99/problems/widget'])


class TestTranslatedWords:
    """
    `word-missing` is the safety net for the red box the renderer now emits instead of failing.
    The box alone is not one: volume 19 printed `Missing file …onion…!` on page 42 for years
    while `make` stayed green, so the check has to read the sources.
    """

    def test_i18n_word_the_language_lacks(self, tmp_path):
        # Russian carries no `words:` at all, so `and` is genuinely absent there
        files = {'ru': {'solution.md': "$a (§ i18n.andw|qq §) b$\n"}}
        assert 'word-missing' in ids(run(tmp_path, files=files))

    def test_i18n_word_the_language_has_is_quiet(self, tmp_path):
        # Slovak defines `and` as `a`; this must not fire
        files = {'sk': {'solution.md': "$a (§ i18n.andw|qq §) b$\n"}}
        assert 'word-missing' not in ids(run(tmp_path, files=files))

    def test_the_subscript_spelling_is_seen_too(self, tmp_path):
        files = {'ru': {'solution.md': "$a (§ i18n.words['and'] §) b$\n"}}
        assert 'word-missing' in ids(run(tmp_path, files=files))

    def test_a_locale_key_is_not_a_word(self, tmp_path):
        """`i18n.full` is the locale's own name. It looks exactly like a word lookup and is not."""
        files = {'sk': {'solution.md': "language: (§ i18n.full §)\n"}}
        assert 'word-missing' not in ids(run(tmp_path, files=files))

    #: The tag every test below resolves, and the file that has to answer it.
    ASKS = "$V_{\\text{(§ words.air §)}}$\n"

    def test_problem_word_missing_for_this_language(self, tmp_path):
        """Slovak declares it and English does not, which is a gap in English's own file."""
        files = {'sk': {'solution.md': self.ASKS, 'words.yaml': "air: 'vzduch'\n"},
                 'en': {'solution.md': self.ASKS}}
        assert 'word-missing' in ids(run(tmp_path, files=files))

    def test_problem_word_present_for_this_language_is_quiet(self, tmp_path):
        """The quiet half: each language asks for the word and each language's file has it."""
        files = {'sk': {'solution.md': self.ASKS, 'words.yaml': "air: 'vzduch'\n"},
                 'en': {'solution.md': self.ASKS, 'words.yaml': "air: 'air'\n"}}
        assert 'word-missing' not in ids(run(tmp_path, files=files))

    def test_a_words_file_that_does_not_parse_is_reported(self, tmp_path):
        """
        Unreadable is not absent, although the render cannot tell them apart -- both box every
        term in red. They want opposite fixes, so the audit keeps the difference.
        """
        files = {'en': {'solution.md': self.ASKS, 'words.yaml': "air: 'air\n  bad: [\n"}}
        report = run(tmp_path, files=files)
        assert 'word-missing' in ids(report)
        assert any('could not be read' in f.message for f in report.findings)

    def test_a_words_block_left_in_the_meta_is_reported(self, tmp_path):
        """
        The schema refuses the key outright, so this never reaches a render. It is a finding
        because the schema names the key and not the cure, and because `meta-invalid` would
        call the whole meta broken over a block that is merely in the wrong file.
        """
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: []\n"
                "words:\n  air:\n    sk: vzduch\n    en: air\n")
        files = {'en': {'solution.md': self.ASKS, 'words.yaml': "air: 'air'\n"}}
        report = run(tmp_path, meta=meta, files=files)
        assert 'words-in-meta' in ids(report)
        assert any('`air`' in f.message for f in report.findings if f.check == 'words-in-meta')

    def test_a_meta_without_one_is_quiet(self, tmp_path):
        """The quiet half, which is every migrated problem in the repository."""
        files = {'en': {'solution.md': self.ASKS, 'words.yaml': "air: 'air'\n"}}
        assert 'words-in-meta' not in ids(run(tmp_path, files=files))

    def test_a_non_keyword_ending_in_w_is_not_stripped(self, tmp_path):
        """`i18n.nw` must not be read as the word `n`; only Jinja keywords carry the suffix."""
        files = {'sk': {'solution.md': "$(§ i18n.nw §)$\n"}}
        assert 'word-missing' in ids(run(tmp_path, files=files))


class TestCamelCaseKey:
    """
    A content key is named `symbol_subscript`, never camelCase. The quiet half is the whole of the
    difficulty: a chemical formula, a standard quantity name and a differential all carry a capital
    in the middle and all of them are right.
    """

    BASE = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n")

    def meta(self, block):
        return self.BASE + block

    def test_a_camelcase_value_is_reported(self, tmp_path):
        meta = self.meta("values:\n  tempAir:\n    magnitude: 20\n    unit: 'celsius'\n")
        report = run(tmp_path, meta=meta, files={'sk': {'problem.md': 'x\n'}})
        assert 'camelcase-key' in ids(report)
        assert any('values.tempAir' in f.message
                   for f in report.findings if f.check == 'camelcase-key')

    def test_every_named_mapping_is_looked_at(self, tmp_path):
        meta = self.meta("values:\n  mPerson:\n    magnitude: 1\n    unit: 'kg'\n"
                         "derived:\n  mTotal: 'mPerson'\n"
                         "eq:\n  gasLaw: 'pV = nRT'\n"
                         "pictures:\n  beltSolution:\n    file: 'belt.svg'\n")
        report = run(tmp_path, meta=meta, files={'sk': {'problem.md': 'x\n'}}, assets=('belt.svg',))
        reported = {f.message.split('`')[1] for f in report.findings if f.check == 'camelcase-key'}
        assert reported == {'values.mPerson', 'derived.mTotal', 'eq.gasLaw', 'pictures.beltSolution'}

    def test_a_single_letter_head_counts(self, tmp_path):
        """`KApprox` has no lowercase to run into a capital and is camelCase all the same."""
        meta = self.meta("derived:\n  KApprox: '1'\n")
        assert 'camelcase-key' in ids(run(tmp_path, meta=meta, files={'sk': {'problem.md': 'x\n'}}))

    @pytest.mark.parametrize('key', [
        'm_person', 'T_air', 'result_approx', 'belt_solution', 'v_A', 'FS_max', 'Ek_Ep',
        'm_NaCl', 'n_KMnO4', 'V_H2O', 'M_CaOH2', 'M_KClO3',        # symbol and formula
        'pH', 'pOH', 'pKa', 'pKs', 'pH_buffer',                     # the name carries the capital
        'dT', 'dL', 'dU', 'dx', 'dEp1', 'dT_h', 'dB_dt', 'dW_dF',  # Leibniz notation
        'M_M2O', 'rel_2I',                                          # a digit before a capital
        'v0', 'R1', 'Tv', 'MH', 'tA', 'pV', 'deltaT', 'etaJ', 'Cd', 'ke', 'mv0',  # a short index
    ])
    def test_the_quiet_half(self, tmp_path, key):
        """Every one of these is in the sources and every one of them must stay as it is."""
        meta = self.meta(f"derived:\n  {key}: '1'\n")
        assert 'camelcase-key' not in ids(run(tmp_path, meta=meta,
                                              files={'sk': {'problem.md': 'x\n'}}))

    def test_a_differential_keeps_its_symbol_attached(self, tmp_path):
        """
        `d` is an operator, not a symbol with an index, so the `d` and what it differentiates stay
        together and the underscore is left to separate a numerator from a denominator: `dT`, and
        `dB_dt` for dB/dt. Seven problems were already written that way -- three of them declaring
        `symbol: '\\FDiff{T}'` -- and a sweep that split them to `d_T` would have been claiming
        the quantity is called *d* with an index *T*.
        """
        meta = self.meta("values:\n  dT:\n    magnitude: 2\n    unit: 'kelvin'\n"
                         "    symbol: '\\FDiff{T}'\n")
        assert 'camelcase-key' not in ids(run(tmp_path, meta=meta,
                                              files={'sk': {'problem.md': 'x\n'}}))

    def test_a_short_index_rides_on_its_symbol(self, tmp_path):
        """
        A key is a variable name, so an index of one character joins the symbol it belongs to --
        `v0`, `Tv`, `tA`, `deltaT` -- exactly as the subscript sits on the symbol in print. 163
        keys were joined on 2026-11-16 and the hump rule had to learn the difference, which is
        the final capital: `deltaT` ends on its index where `tempAir` runs on past it.
        """
        meta = self.meta("derived:\n  deltaT: '1'\n  tA: '1'\n  v0: '1'\n  tempAir: '1'\n")
        report = run(tmp_path, meta=meta, files={'sk': {'problem.md': 'x\n'}})
        reported = {f.message.split('`')[1] for f in report.findings if f.check == 'camelcase-key'}
        assert reported == {'derived.tempAir'}

    def test_a_word_index_keeps_its_underscore(self, tmp_path):
        """
        The other half of the same rule: `centroid_x` is a word and an index, not a symbol and an
        index, so joining it would spell the word without its separator. Nothing reports it, and
        nothing should report `centroidx` either -- the check has no opinion on a name with no
        capital in it. What it must not do is report the underscored form.
        """
        meta = self.meta("derived:\n  centroid_x: '1'\n  m_person: '1'\n  T_air: '1'\n")
        assert 'camelcase-key' not in ids(run(tmp_path, meta=meta,
                                              files={'sk': {'problem.md': 'x\n'}}))

    def test_a_formula_without_its_underscore_is_still_reported(self, tmp_path):
        """
        `mNaCl` is `m_NaCl` with the underscore missing, and the formula exemption must not swallow
        it -- only a segment that reads as a formula on its own is exempt, and `mNaCl` does not.
        """
        meta = self.meta("eq:\n  mNaCl: 'm = n M'\n")
        assert 'camelcase-key' in ids(run(tmp_path, meta=meta, files={'sk': {'problem.md': 'x\n'}}))


class TestTheAuditCanSeeEveryShapeOfMaths:
    r"""
    Two shapes used to fall outside `RE_BLOCK` and `RE_INLINE`, and a file containing either had
    every block- and inline-level check blinded on it: an inline span wrapped across a source
    line, and a display delimiter indented by four -- the repository's own idiom for an equation
    inside a list item, which sat between `^\$\$` and `RE_DELIMITER_INDENTED`'s one-to-three.
    Closing them took 78 invented `siunitx-in-prose` findings out of phys and let eight other
    checks reach the files they had been reporting nothing about.
    """

    @staticmethod
    def prose(tmp_path, text, check, name='widget'):
        report = run(tmp_path, name=name, files={'sk': {'solution.md': text}})
        return [f for f in report.findings if f.check == check]

    def test_a_wrapped_inline_span_is_maths(self, tmp_path):
        r"""`--wrap=preserve` keeps the authored break, so authors wrap. `$R =\n\qty{…}{…}$`."""
        text = 'Odpor je $R =\n\\qty{9.73}{\\ohm}$ a~nič viac.\n'
        assert self.prose(tmp_path, text, 'siunitx-in-prose') == []

    def test_a_blank_line_still_ends_a_span(self, tmp_path):
        """
        The quiet half of the quiet half: letting a span cross a newline must not let it cross a
        paragraph, or one stray `$` swallows the rest of the file and the check goes silent.
        """
        text = 'Cena je $5 za kus.\n\nFuňo váži \\qty{30}{\\gram} aj s~chvostom.\n'
        assert len(self.prose(tmp_path, text, 'siunitx-in-prose')) == 1

    def test_a_display_indented_by_four_is_a_block(self, tmp_path):
        """`(§ eq.x|disp('.')|indent(4) §)` is how a list item carries an equation."""
        text = "-   prvá\n    $$\n        R = \\qty{9.73}{\\ohm}\n    $$ {#eq:t:a}\n-   druhá\n"
        assert self.prose(tmp_path, text, 'siunitx-in-prose') == []

    def test_an_indented_block_is_measured_against_its_own_delimiter(self, tmp_path):
        """Eight is right inside a list item -- four for the list, four for `disp`."""
        good = "-   prvá\n    $$\n        z = 1\n    $$ {#eq:t:a}\n"
        assert self.prose(tmp_path, good, 'block-indent', name='good') == []

    def test_an_indented_block_a_space_out_is_reported(self, tmp_path):
        bad = "-   prvá\n    $$\n      z = 1\n    $$ {#eq:t:a}\n"
        found = self.prose(tmp_path, bad, 'block-indent')
        assert len(found) == 1 and 'asks for 8' in found[0].message

    def test_a_one_line_display_is_a_block(self, tmp_path):
        r"""`$$L - \sqrt{…} = ….$$` -- `RE_BLOCK` used to require a newline after the `$$`."""
        text = 'Preto\n\n$$R = \\qty{9.73}{\\ohm}.$$\n\nA~tak.\n'
        assert self.prose(tmp_path, text, 'siunitx-in-prose') == []

    def test_a_one_line_display_is_not_asked_about_its_indentation(self, tmp_path):
        """
        It has no body line to indent, so `indented by 0` would be an answer to a question nobody
        asked -- and 55 of the 57 blocks this reached when the regex learnt to see them were this
        shape, `20/flea` and `20/rappel` above all.
        """
        assert self.prose(tmp_path, 'Preto\n\n$$z = 1.$$\n\nA~tak.\n', 'block-indent') == []

    def test_a_commented_out_line_is_not_prose(self, tmp_path):
        r"""`convertor.py` deletes a line opening with `%`, so nothing in it reaches a reader."""
        text = '%Naposledy našiel tri rezistory \\qtylist{20;30;60}{\\ohm}.\nPrvá veta.\n'
        assert self.prose(tmp_path, text, 'siunitx-in-prose') == []

    def test_a_percent_inside_a_line_still_leaves_it_prose(self, tmp_path):
        """Only a line *opening* with `%` is deleted; one in the middle is a per cent sign."""
        text = 'Účinnosť 50 % a~hmotnosť \\qty{30}{\\gram} navyše.\n'
        assert len(self.prose(tmp_path, text, 'siunitx-in-prose')) == 1

    def test_a_plain_block_is_unchanged(self, tmp_path):
        """The shapes that always worked must go on working, byte for byte."""
        from core.audit.checks import RE_BLOCK
        text = "text\n$$\n    x = y\n$$ {#eq:a:b}\nmore\n"
        m, = RE_BLOCK.finditer(text)
        assert (m['indent'], m['open'], m['body'], m['close'], m['tail']) == \
               ('', '', '    x = y\n', '', '{#eq:a:b}')

    def test_the_shorthand_is_unchanged(self, tmp_path):
        from core.audit.checks import RE_BLOCK
        text = "$${\n    a &= b\n}$$ {#eq:a:b}\n"
        m, = RE_BLOCK.finditer(text)
        assert (m['open'], m['body'], m['close'], m['tail']) == \
               ('{', '    a &= b\n', '}', '{#eq:a:b}')


class TestDisplayParagraph:
    """
    A display ending in a full stop ends the sentence, so a blank line follows it. One ending in a
    comma, a semicolon or nothing does not, so the prose carries straight on.
    """

    def test_full_stop_without_a_break(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp('.') §)\nĎalšia veta.\n"}}
        assert 'display-paragraph' in ids(run(tmp_path, files=files))

    def test_full_stop_with_a_break_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp('.') §)\n\nĎalšia veta.\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_comma_with_a_break(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp(',') §)\n\nkde $x$ je nieco.\n"}}
        assert 'display-paragraph' in ids(run(tmp_path, files=files))

    def test_comma_without_a_break_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp(',') §)\nkde $x$ je nieco.\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_end_of_file_exempts_the_rule(self, tmp_path):
        """Nothing can follow the last block in a file, whatever it ends with."""
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp('.') §)\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_a_list_after_a_comma_is_quiet(self, tmp_path):
        """Markdown needs the blank line before a list however the sentence is going."""
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp(',') §)\n\n-   polozka\n-   druha\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_a_figure_after_a_comma_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp(',') §)\n\n![c](p.svg){#fig:x}\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_a_display_nested_in_a_list_is_quiet(self, tmp_path):
        """
        `28/tetristor` indents six blocks inside list items, where the next bullet is the break.
        The paragraph rule is about prose, so an indented block is not its business.
        """
        files = {'sk': {'solution.md':
                        "-   prva\n    $$\n        x = 1.\n    $$ {#eq:t:a}\n-   druha\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))

    def test_a_literal_block_is_seen_too(self, tmp_path):
        files = {'sk': {'solution.md': "text\n$$\n    x = 1.\n$$ {#eq:t:a}\nDalsia veta.\n"}}
        assert 'display-paragraph' in ids(run(tmp_path, files=files))

    def test_a_literal_array_hides_its_stop_behind_the_close(self, tmp_path):
        r"""
        An array puts the terminal stop *inside* the final cell -- after `\end{array}` it would
        float at the array's vertical centre -- so the last body line is the close, not the stop.
        """
        files = {'sk': {'solution.md':
                        "text\n$$\n    \\begin{array}{rcl}\n        x &=& 1.\n"
                        "    \\end{array}\n$$ {#eq:t:a}\nDalsia veta.\n"}}
        assert 'display-paragraph' in ids(run(tmp_path, files=files))

    def test_a_literal_array_with_the_break_is_quiet(self, tmp_path):
        """The same block followed by a blank line agrees with its own stop."""
        files = {'sk': {'solution.md':
                        "text\n$$\n    \\begin{array}{rcl}\n        x &=& 1.\n"
                        "    \\end{array}\n$$ {#eq:t:a}\n\nDalsia veta.\n"}}
        assert 'display-paragraph' not in ids(run(tmp_path, files=files))


class TestDisplayTrailingText:
    """
    A display reference expands to a whole `$$ … $$ {#eq:…}` block, so its line is spoken for.

    The stray stop is the case this exists for, and it was invisible to every other check: a
    trailing `.` takes the line out of `RE_DISPLAY_REF`, which is anchored at end of line, so
    `display-paragraph` could not see the block at all.
    """

    def message(self, report):
        return next(f.message for f in report.findings if f.check == 'display-trailing-text')

    def test_a_stop_after_a_display_that_already_has_one(self, tmp_path):
        files = {'hu': {'solution.md': "szoveg\n(§ eq.a|disp('.') §).\n\nTovabb.\n"}}
        report = run(tmp_path, files=files)
        assert 'display-trailing-text' in ids(report)
        assert 'already ends with `.`' in self.message(report)

    def test_a_comma_after_a_display_that_asked_for_none(self, tmp_path):
        """The fix is the other one -- put it in the filter -- so the message says so."""
        files = {'hu': {'solution.md': "szoveg\n(§ eq.a|disp §),\nmert valami.\n"}}
        report = run(tmp_path, files=files)
        assert 'display-trailing-text' in ids(report)
        assert "disp(',')" in self.message(report)

    def test_the_suffix_spelling_is_seen_too(self, tmp_path):
        files = {'de': {'solution.md': "text\n(§ eq.a|dispd §).\n\nWeiter.\n"}}
        assert 'display-trailing-text' in ids(run(tmp_path, files=files))

    def test_prose_after_a_display_that_ended_the_sentence(self, tmp_path):
        """`29/curveball`: the stop lands mid-sentence and `sein.` ends it a line later."""
        files = {'de': {'solution.md': "text\n(§ eq.a|disp('.') §) sein.\n\nWeiter.\n"}}
        report = run(tmp_path, files=files)
        assert 'display-trailing-text' in ids(report)
        assert 'carries it on' in self.message(report)

    def test_prose_after_a_comma_is_quiet(self, tmp_path):
        """
        The filter ends its output with a newline, so the clause already renders on its own
        line: `22/hop` is byte-identical whichever way the source is written. The first version
        of this check called it a defect, and the render is what said otherwise.
        """
        files = {'hu': {'solution.md': "szoveg\n(§ eq.a|disp(',') §) amelynek ket van.\n"}}
        assert 'display-trailing-text' not in ids(run(tmp_path, files=files))

    def test_chained_displays_on_one_line_are_quiet(self, tmp_path):
        """`pool/bouncy-l` writes three and two connectives, and all five render correctly."""
        files = {'sk': {'solution.md':
                        "text\n(§ eq.a|dispc §) cize (§ eq.b|disp §) a navyse (§ eq.c|alignd §)\n"}}
        assert 'display-trailing-text' not in ids(run(tmp_path, files=files))

    def test_a_display_alone_on_its_line_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': "text\n(§ eq.a|disp('.') §)\n\nDalsia veta.\n"}}
        assert 'display-trailing-text' not in ids(run(tmp_path, files=files))

    def test_an_inline_reference_keeps_its_stop(self, tmp_path):
        """
        `|inl` emits `$…$`, so the stop after it is the sentence's and belongs exactly there.
        Reporting it would condemn the commonest correct shape in the corpus.
        """
        files = {'sk': {'solution.md': "Vieme, ze (§ eq.a|inl §). Dalsia veta.\n"}}
        assert 'display-trailing-text' not in ids(run(tmp_path, files=files))

    def test_a_bracket_closing_a_footnote_is_quiet(self, tmp_path):
        """
        `28/a12-speed` puts a display inside an inline footnote in five languages, and the `]`
        is the footnote's own rather than something left over after the block.
        """
        files = {'sk': {'solution.md':
                        "cas,^[Pozn.\n(§ eq.vt|disp('.') §)] teda\n(§ eq.av|disp('.') §)\n"}}
        assert 'display-trailing-text' not in ids(run(tmp_path, files=files))

    def test_the_arr_column_spec_is_not_mistaken_for_punctuation(self, tmp_path):
        """`arr` takes its columns first, so a one-argument call asks for no stop at all."""
        files = {'sk': {'solution.md': "text\n(§ eq.a|arr('rcl') §).\n\nDalsia.\n"}}
        report = run(tmp_path, files=files)
        assert 'display-trailing-text' in ids(report)
        assert "disp('.')" in self.message(report)      # not "already ends with `rcl`"

    def test_a_literal_array_ending_in_a_comma_wants_no_break(self, tmp_path):
        """And the close must not read as "no punctuation" and invert the verdict."""
        files = {'sk': {'solution.md':
                        "text\n$$\n    \\begin{array}{rcl}\n        x &=& 1,\n"
                        "    \\end{array}\n$$ {#eq:t:a}\n\nkde $x$ je nieco.\n"}}
        assert 'display-paragraph' in ids(run(tmp_path, files=files))


class TestEncodingTrailingWhitespace:
    """
    Trailing whitespace is reported unless it is doing something. Two idioms are, and
    both were found by a sweep that stripped them and broke the page.
    """

    def test_a_plain_trailing_space_is_reported(self, tmp_path):
        files = {'sk': {'solution.md': 'text with a trailing space \nmore text\n'}}
        assert 'encoding' in ids(run(tmp_path, files=files))

    def test_a_whitespace_only_line_is_reported(self, tmp_path):
        """A line of spaces is never a break -- a break needs content before it."""
        files = {'sk': {'solution.md': 'text\n   \nmore\n'}}
        assert 'encoding' in ids(run(tmp_path, files=files))

    def test_two_spaces_before_content_is_a_line_break(self, tmp_path):
        """`chem/02/hviezdoslavov-kubín` is a poem and needs these between its verses."""
        files = {'sk': {'solution.md': 'prvý verš  \ndruhý verš.\n'}}
        assert 'encoding' not in ids(run(tmp_path, files=files))

    def test_two_spaces_before_a_blank_line_is_reported(self, tmp_path):
        """A break at the end of a paragraph does nothing, so it is not an idiom."""
        files = {'sk': {'solution.md': 'text  \n\nnew paragraph\n'}}
        assert 'encoding' in ids(run(tmp_path, files=files))

    def test_an_escaped_space_is_the_non_breaking_space(self, tmp_path):
        r"""`\ ` is CLAUDE.md's non-breaking space; stripping it leaves a hard break."""
        files = {'sk': {'answer.md': '\\ \n\n![](fig.svg)\n'}}
        assert 'encoding' not in ids(run(tmp_path, files=files))

    def test_an_even_run_of_backslashes_does_not_escape(self, tmp_path):
        r"""`\\ ` is an escaped backslash then an ordinary space -- report it."""
        files = {'sk': {'solution.md': 'text \\\\ \nmore\n'}}
        assert 'encoding' in ids(run(tmp_path, files=files))

    def test_a_clean_file_is_quiet(self, tmp_path):
        files = {'sk': {'solution.md': 'text\nmore text\n'}}
        assert 'encoding' not in ids(run(tmp_path, files=files))


class TestListedButNotOnDisk:
    """
    `listed-missing` is an error-severity check that could never fire: `read_unit` called
    `iterdir()` on the directory before any check ran, so a listed-but-absent problem raised
    `FileNotFoundError` and took the whole audit with it. `phys/03` lists one problem and has no
    `problems/` directory at all, and the editor's `/audit` page aggregates at volume scope.
    """

    def test_a_listed_problem_with_no_directory_is_reported(self, tmp_path):
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget', 'ghost'])
        report = audit(tmp_path, 'naboj', 'phys/99',
                       ['phys/99/problems/widget', 'phys/99/problems/ghost'])
        assert 'listed-missing' in ids(report)

    def test_it_does_not_raise(self, tmp_path):
        """The point: one absent directory must not cost the other thirty-nine their audit."""
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget', 'ghost'])
        report = audit(tmp_path, 'naboj', 'phys/99',
                       ['phys/99/problems/widget', 'phys/99/problems/ghost'])
        assert any(f.unit_name == 'widget' or not f.unit for f in report.findings)

    def test_it_is_not_also_called_meta_missing(self, tmp_path):
        """
        A unit with no directory has no meta.yaml either, and saying so would be true and
        misleading in the same breath -- the reader would go looking for a directory to fix.
        """
        make_problem(tmp_path, name='widget')
        volume_meta(tmp_path, ['widget', 'ghost'])
        report = audit(tmp_path, 'naboj', 'phys/99',
                       ['phys/99/problems/widget', 'phys/99/problems/ghost'])
        assert not [f for f in report.findings
                    if f.check == 'meta-missing' and f.unit_name == 'ghost']

    def test_a_problem_that_exists_but_has_no_meta_still_is(self, tmp_path):
        """The quiet half: `meta-missing` must keep working for a directory that is really there."""
        assert 'meta-missing' in ids(run(tmp_path, name='widget', meta=None))


class TestFileEmpty:
    """
    A missing file is boxed in red by `\\protectedInput`; an empty one renders as nothing at all,
    and `make` still exits 0. Volume 29 carried three zero-byte files in its `en/` directories.
    """

    def test_an_empty_solution_is_reported(self, tmp_path):
        assert 'file-empty' in ids(run(tmp_path, files={'sk': {'problem.md': 'p\n',
                                                               'solution.md': ''}}))

    def test_a_whitespace_only_file_is_reported(self, tmp_path):
        """A lone newline sets exactly as much as no bytes at all."""
        assert 'file-empty' in ids(run(tmp_path, files={'sk': {'solution.md': '   \n\n'}}))

    def test_an_empty_answer_beside_a_written_extra_is_quiet(self, tmp_path):
        """
        The documented idiom, not an oversight: an answer needing translated words cannot live in
        a shared file, so it moves to `answer-extra.md` and `answer.md` is deliberately left
        empty. `blocks/answer-body.jtex` suppresses the joining comma for exactly this case, and
        `28/john-doe` and `20/big-brother` both rely on it.
        """
        report = run(tmp_path, shared={'answer.md': ''},
                     files={'sk': {'answer-extra.md': 'Tomáš, o $\\qty{0.5}{\\second}$.\n'}})
        assert 'file-empty' not in ids(report)

    def test_an_empty_answer_beside_only_an_interval_is_reported(self, tmp_path):
        """
        The comma is suppressed only for `answer-extra`, so here the answer cell would open with a
        stray one. `22/hop` does this today.
        """
        report = run(tmp_path, shared={'answer.md': '',
                                       'answer-interval.md': '$\\qtyrange{2.4}{2.5}{\\second}$\n'})
        assert 'file-empty' in ids(report)

    def test_a_written_file_is_quiet(self, tmp_path):
        assert 'file-empty' not in ids(run(tmp_path, files={'sk': {'solution.md': 'text\n'}}))


class TestJinjaStringEscape:
    r"""
    Two layers eat backslashes: YAML unescapes a double-quoted scalar, and Jinja decodes the
    string literal inside the expression with `unicode-escape`. `.alias('f_{\text{min}}')`
    therefore aliases `f_{<TAB>ext{min}}`, which sets as an italic "ext" -- silently, because a
    tab is whitespace to TeX and the build stays green.
    """

    META = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
            "values:\n  x:\n    magnitude: 1\n    unit: 'metre'\n"
            "derived:\n  y: {expr}\n")

    def test_a_lone_backslash_t_is_reported(self, tmp_path):
        meta = self.META.format(expr='"x.alias(\'f_{\\\\text{min}}\')"')
        assert 'jinja-string-escape' in ids(run(tmp_path, meta=meta))

    def test_a_lone_backslash_in_a_greek_macro_is_reported(self, tmp_path):
        r"""`\rho` is a carriage return, `\nu` a newline, `\alpha` a bell -- the class is wide."""
        meta = self.META.format(expr='"x.alias(\'\\\\rho\')"')
        assert 'jinja-string-escape' in ids(run(tmp_path, meta=meta))

    def test_a_doubled_backslash_is_quiet(self, tmp_path):
        """The fix: single-quoted YAML, so the pair survives to Jinja and comes out as one."""
        meta = self.META.format(expr="'x.alias(\"f_{\\\\text{min}}\")'")
        assert 'jinja-string-escape' not in ids(run(tmp_path, meta=meta))

    def test_a_macro_that_is_not_an_escape_is_quiet(self, tmp_path):
        r"""`\m` and `\p` are not escapes, which is why `\mathrm` survived where `\text` did not."""
        meta = self.META.format(expr='"x.alias(\'\\\\mathrm{min}\')"')
        assert 'jinja-string-escape' not in ids(run(tmp_path, meta=meta))

    def test_latex_outside_a_tag_is_quiet(self, tmp_path):
        r"""
        The obvious false positive. `29/starlight` writes `t'_1 = 0 \QQText{a} t'_2 = T` -- two
        apostrophes in maths, not a string literal -- and every `eq:` entry is full of backslashes
        that never reach a Python literal at all.
        """
        meta = ("authors:\n  idea: []\n  problem: []\n  solution: []\ntags: ['kinematics']\n"
                "eq:\n  times: \"t'_1 = 0 \\\\QQText{a} t'_2 = T\"\n"
                "  tan: '\\tan\\phi = \\frac{\\nu}{\\rho}'\n")
        report = run(tmp_path, meta=meta,
                     files={'sk': {'solution.md': "$t'_1 = 0$ and $\\nu_{\\text{a}}$\n"}})
        assert 'jinja-string-escape' not in ids(report)


class TestMacroUndefined:
    r"""
    The check itself is three lines of placement; the oracle is what costs a xelatex run.

    So the oracle is injected here. What is being tested is that a name in it is reported once per
    file with its count, that the correctly spelled sibling one letter away is not, and -- the case
    that matters -- that an audit which has never run the sweep reports nothing rather than
    guessing.
    """

    ORACLE = frozenset({'diff'})

    @pytest.fixture
    def oracle(self, monkeypatch):
        def set_to(names):
            from core.audit import macros
            monkeypatch.setattr(macros, 'undefined_names', lambda *a, **k: frozenset(names))
        return set_to

    def test_reports_a_macro_nothing_defines(self, tmp_path, oracle):
        oracle(self.ORACLE)
        report = run(tmp_path, files={'sk': {'solution.md': 'Teleso\n$\\frac{\\diff x}{\\diff t}$\n'}})
        found = [f for f in report.findings if f.check == 'macro-undefined']
        assert len(found) == 1, found
        assert '\\diff' in found[0].message
        assert '2 times' in found[0].message          # one finding per file, the count in the text
        assert found[0].line == 2

    def test_quiet_on_the_macro_that_does_exist(self, tmp_path, oracle):
        r"""`\Diff` is one letter from `\diff` and is the right one. Case is the whole difference."""
        oracle(self.ORACLE)
        report = run(tmp_path, files={'sk': {'solution.md': '$\\frac{\\Diff x}{\\Diff t}$\n'}})
        assert 'macro-undefined' not in ids(report)

    def test_quiet_when_the_sweep_has_never_run(self, tmp_path, oracle):
        """An audit that has not asked TeX must not answer for it."""
        oracle(frozenset())
        report = run(tmp_path, files={'sk': {'solution.md': '$\\diff x$\n'}})
        assert 'macro-undefined' not in ids(report)


class TestMacroCollection:
    r"""
    What the sweep is allowed to ask about.

    Reading a meta raw offers TeX the escapes of a double-quoted YAML scalar -- `\t`, `\u0144`,
    `\x41` -- as though they were control words. The first version of this sweep did exactly that
    and reported `\tStefa` out of `"Agata\tStefa\u0144ska"` in a venue meta, along with sixty-odd
    `\xED…` fragments from author names. Parsing first spends the escapes, so only what reaches
    the renderer is asked about.
    """

    def test_yaml_escapes_are_not_control_words(self, tmp_path):
        from core.audit import macros
        (tmp_path / 'meta.yaml').write_text(
            'organisers:\n  - "Agata\\tStefa\\u0144ska"\n'
            'derived:\n  result: "(a / b).to(\'m\')"\n'
            'eq:\n  x: \'\\Diff t\'\n'
        )
        found = macros.collect(tmp_path)
        assert 'tStefa' not in found
        assert 'Diff' in found                        # the real LaTeX in the meta is still asked

    def test_markdown_is_read_verbatim(self, tmp_path):
        """Markdown has no escape layer of its own, so what is written is what TeX will see."""
        from core.audit import macros
        (tmp_path / 'solution.md').write_text('$\\diff x$ and \\Paren{y}\n')
        assert {'diff', 'Paren'} <= macros.collect(tmp_path)


VALUES_META = ("authors:\n  idea: []\n  problem: []\n  solution: []\n"
               "tags: ['kinematics']\n"
               "values:\n"
               "  v:\n    magnitude: 3\n    unit: 'metre / second'\n    symbol: 'v'\n"
               "  fmin:\n    magnitude: 20\n    unit: 'hertz'\n    symbol: 'f_{\\text{min}}'\n")


class TestValueEquationLiteral:
    r"""
    `$X = (§ x §)$` where the quantity already declares the symbol `X`.

    Both halves of that span are the meta's: the symbol, and the relation, which `eq` picks by
    `prints_exactly` instead of taking on trust. The quiet cases are the ones that matter --
    every shape below that looks like this and is not came out of the real sweep.
    """

    def one(self, tmp_path, text, meta=VALUES_META):
        return ids(run(tmp_path, meta=meta, files={'sk': {'solution.md': text}}))

    # ------------------------------------------------------------------ it fires

    def test_the_declared_symbol_beside_its_own_tag(self, tmp_path):
        assert 'value-equation-literal' in self.one(tmp_path, 'Riešte pre $v = (§ v §)$.\n')

    def test_a_compound_symbol_too(self, tmp_path):
        assert 'value-equation-literal' in self.one(
            tmp_path, 'pri $f_{\\text{min}} = (§ fmin §)$ nastane\n')

    def test_whitespace_is_not_a_difference(self, tmp_path):
        assert 'value-equation-literal' in self.one(tmp_path, 'teda $v=(§ v §)$ a potom\n')

    # ------------------------------------------------------------------ it stays quiet

    def test_a_different_symbol_is_a_different_statement(self, tmp_path):
        """
        `24/crane`'s solution writes `$F_M = (§ F §)$` where its statement writes `$F$`. The
        left-hand side is then a second name for the value, not the one it declares, and
        which of the two should win is an author's call.
        """
        assert 'value-equation-literal' not in self.one(tmp_path, 'teda $u = (§ v §)$ a potom\n')

    def test_a_precision_is_a_different_filter(self, tmp_path):
        """`$v = (§ v|f2 §)$` is `|ef(2)` or `|af(2)`, and choosing between those is a judgement
        about the value. The check declines rather than recommending the wrong one."""
        assert 'value-equation-literal' not in self.one(tmp_path, 'teda $v = (§ v|f2 §)$ a potom\n')

    def test_an_undeclared_symbol_is_not_this(self, tmp_path):
        """Nothing to point at: the entry holds no `symbol:`, so there is no `.eq` to write."""
        meta = VALUES_META.replace("    symbol: 'v'\n", '')
        assert 'value-equation-literal' not in self.one(tmp_path, 'teda $v = (§ v §)$ a potom\n',
                                                        meta=meta)

    def test_the_tag_is_already_eq(self, tmp_path):
        assert 'value-equation-literal' not in self.one(tmp_path, 'teda $(§ v.eq §)$ a potom\n')

    def test_a_word_between_two_tags_is_not_a_span(self, tmp_path):
        r"""
        The hazard this check must not reproduce. A regex for `$…$` over the raw text matches
        across the gap between two tags, and `(§ v.eq §)$ a $(§ fmin.eq §)` offers `$ a $` --
        where `a` is the Slovak for *and*. `RE_INLINE` consumes left to right, so it does not.
        """
        assert 'value-equation-literal' not in self.one(
            tmp_path, 'Ondite pre $(§ v.eq §)$ a $(§ fmin.eq §)$.\n')


class TestValueSymbolLiteral:
    """A declared symbol standing alone in the prose, where `.s` would ask the quantity for it."""

    def one(self, tmp_path, text, meta=VALUES_META):
        return ids(run(tmp_path, meta=meta, files={'sk': {'solution.md': text}}))

    # ------------------------------------------------------------------ it fires

    def test_the_symbol_on_its_own(self, tmp_path):
        assert 'value-symbol-literal' in self.one(tmp_path, 'rýchlosťou $v$ po dráhe\n')

    def test_a_compound_symbol_on_its_own(self, tmp_path):
        assert 'value-symbol-literal' in self.one(tmp_path, 'frekvencia $f_{\\text{min}}$ je\n')

    # ------------------------------------------------------------------ it stays quiet

    def test_a_decorated_sibling_makes_the_letter_a_family(self, tmp_path):
        """`$v_1$` beside a symbol `v`: which value a bare `$v$` means is then not the check's
        to decide. Ten problems in phys are this shape."""
        assert 'value-symbol-literal' not in self.one(
            tmp_path, 'rýchlosti $v$ a $v_1$ sa líšia\n')

    def test_the_symbol_inside_a_longer_span(self, tmp_path):
        """A relation wants hoisting whole into `eq:`; a tag inside a literal copy of it makes
        three spellings out of two. That is `hoistable-inline`'s question, not this one."""
        assert 'value-symbol-literal' not in self.one(tmp_path, 'teda $v = s / t$ a potom\n')

    def test_a_display_block_is_not_an_inline_span(self, tmp_path):
        assert 'value-symbol-literal' not in self.one(tmp_path, 'teda\n$$\n    v\n$$\n')

    def test_an_undeclared_symbol_is_not_this(self, tmp_path):
        meta = VALUES_META.replace("    symbol: 'v'\n", '')
        assert 'value-symbol-literal' not in self.one(tmp_path, 'rýchlosťou $v$ po dráhe\n',
                                                      meta=meta)

    def test_the_problem_may_opt_out(self, tmp_path):
        meta = VALUES_META + "audit:\n  ignore: ['value-symbol-literal']\n"
        assert 'value-symbol-literal' not in self.one(tmp_path, 'rýchlosťou $v$ po dráhe\n',
                                                      meta=meta)


class TestSiunitxInProse:
    r"""
    A quantity in running text is a tag or it is maths; a bare `\qty` is neither.

    The quiet half is the whole point of this one. Every shape below that does *not* fire is
    somewhere the macro is already right: `$…$`, a `$$` block, a code span naming the macro
    rather than calling it, a Jinja tag, and mhchem, which is not siunitx and works either way.
    """

    @staticmethod
    def findings(tmp_path, text):
        report = run(tmp_path, files={'sk': {'problem.md': text}})
        return [f for f in report.findings if f.check == 'siunitx-in-prose']

    def test_it_fires_on_a_bare_qty(self, tmp_path):
        assert len(self.findings(tmp_path, r'Fuňo váži \qty{30}{\gram} aj s~chvostom.')) == 1

    def test_it_names_the_macro_and_the_line(self, tmp_path):
        found = self.findings(tmp_path, 'Prvý riadok.\n\nUhol \\ang{32.53} od zvislice.\n')
        assert r'\ang' in found[0].message
        assert found[0].line == 3

    def test_the_v2_spelling_counts_too(self, tmp_path):
        """`seminar/FKS` is written in these; a hand-written macro list would have missed it."""
        assert len(self.findings(tmp_path, r'Vzdialenosť \SI{1}{au} od Slnka.')) == 1

    def test_an_option_group_does_not_hide_it(self, tmp_path):
        assert len(self.findings(
            tmp_path, r'Hustota \qty[per-mode=symbol]{1000}{\kilo\gram} vody.')) == 1

    @pytest.mark.parametrize('text', [
        pytest.param(r'Odpor $\qty{9.73}{\ohm}$ je malý.', id='inline-maths'),
        pytest.param('Preto\n\n$$\n    R = \\qty{9.73}{\\ohm}\n$$\n', id='display-block'),
        pytest.param('Píšeme `\\qty{30}{\\gram}` v~zdroji.', id='code-span'),
        pytest.param('Skript:\n\n```\n\\qty{30}{\\gram}\n```\n', id='fenced-block'),
        pytest.param(r'Hmotnosť (§ m|f0 §) a~nič viac.', id='jinja-tag'),
        pytest.param(r'Roztok \ce{NaCl} vo vode.', id='mhchem-is-not-siunitx'),
    ])
    def test_it_stays_quiet(self, tmp_path, text):
        assert self.findings(tmp_path, text) == []


class TestUnitIdDuplicate:
    """
    One id, one problem, across a whole competition.

    It is the only guarantor of that, now that the tree stays volume-shaped: the filesystem
    enforces uniqueness inside a volume and nothing enforces it between two. What a duplicate
    costs is not a broken build -- both problems build, and their labels are per document -- but
    the ability to *name* a problem from a document that is not a volume, which is what a
    selection has to do.

    Two shapes, deliberately given different messages, because the fix is opposite: two volumes
    is a clash and the older one is renamed; a volume and the pool is a copy left behind when the
    problem was picked, and the pooled one goes.
    """

    @staticmethod
    def elsewhere(tmp_path, scope, name):
        """A second problem directory of the same competition, outside the scope under audit."""
        root = tmp_path / 'phys' / scope / 'problems' / name
        root.mkdir(parents=True)
        (root / 'meta.yaml').write_text("authors: {}\ntags: ['kinematics']\n")
        return root

    @staticmethod
    def findings(report):
        return [f for f in report.findings if f.check == 'unit-id-duplicate']

    def test_two_volumes_sharing_an_id_are_reported(self, tmp_path):
        self.elsewhere(tmp_path, '98', 'widget')
        found = self.findings(run(tmp_path))
        assert len(found) == 1
        assert 'phys/98/problems/widget' in found[0].message
        assert 'rename' in found[0].message

    def test_a_pool_copy_is_a_different_message(self, tmp_path):
        """From the volume's page: the volume copy stays, the pooled one goes."""
        self.elsewhere(tmp_path, 'pool', 'widget')
        found = self.findings(run(tmp_path))
        assert len(found) == 1
        assert 'leaves no copy in the pool' in found[0].message
        assert 'rename' not in found[0].message

    def test_from_the_pool_the_advice_is_the_other_way_round(self, tmp_path):
        """
        The same pair read from the pool's own page says to remove *this* copy. Getting this
        backwards would have told an author to rename a problem that has already shipped.
        """
        make_problem(tmp_path, name='widget')
        pooled = tmp_path / 'phys' / 'pool' / 'problems' / 'widget'
        pooled.mkdir(parents=True)
        (pooled / 'meta.yaml').write_text("authors: {}\ntags: ['kinematics']\n")
        found = self.findings(
            audit(tmp_path, 'naboj', 'phys/pool', ['phys/pool/problems/widget']))
        assert len(found) == 1
        assert 'remove this one' in found[0].message
        assert 'phys/99/problems/widget' in found[0].message

    def test_a_unique_id_is_quiet(self, tmp_path):
        """The quiet half, and the ordinary case: 1372 of the corpus's 1377 problems."""
        self.elsewhere(tmp_path, '98', 'gadget')
        assert self.findings(run(tmp_path)) == []

    def test_another_competition_is_a_separate_namespace(self, tmp_path):
        """
        `schnitzel` names a physics problem and a chemistry one, and that is not a collision:
        a selection is a selection *of* a competition, so the id only has to be unique there.
        """
        root = tmp_path / 'chem' / '01' / 'problems' / 'widget'
        root.mkdir(parents=True)
        (root / 'meta.yaml').write_text("authors: {}\ntags: ['kinematics']\n")
        assert self.findings(run(tmp_path)) == []

    def test_a_dotted_directory_is_not_a_problem(self, tmp_path):
        """
        `chem/.pool` was dotted until recently and every sweep in the repository skipped it.
        Scaffolding under a dot is not a second problem and must not be reported as one.
        """
        root = tmp_path / 'phys' / '.template' / 'problems' / 'widget'
        root.mkdir(parents=True)
        (root / 'meta.yaml').write_text("authors: {}\ntags: ['kinematics']\n")
        assert self.findings(run(tmp_path)) == []


class TestPositionalReference:
    """
    Prose that points at another problem by where it sits, which is a fact about one document.

    The rule exists because a problem is reused -- picked out of a pool into a volume, and out
    of a volume into a selection grouped by tag -- and position is the one thing that does not
    travel. It is also unverifiable: `reference-dangling` catches a crossref with no target,
    and "the previous problem" has no target to miss. Two of the corpus's sites were already
    wrong when this was written, both in volume 24.

    The quiet half is four shapes a looser version of this check reported, every one of them
    live in the sources rather than invented for the test.
    """

    @staticmethod
    def findings(tmp_path, text, name='solution.md'):
        report = run(tmp_path, files={'sk': {name: text}})
        return [f for f in report.findings if f.check == 'positional-reference']

    def test_it_fires_on_the_previous_problem(self, tmp_path):
        assert len(self.findings(tmp_path, 'Vyjdeme z riešenia predchádzajúcej úlohy.')) == 1

    def test_it_fires_on_a_problem_number(self, tmp_path):
        """`12/snow-rate` is problem 45 and sends its reader to problem 21."""
        found = self.findings(tmp_path, "Ten sme určili v\\ úlohe 21 ako")
        assert len(found) == 1 and 'úlohe 21' in found[0].message

    def test_a_numbered_reference_may_spell_out_its_marker(self, tmp_path):
        assert len(self.findings(tmp_path, 'ako sme čítali vo vzoráku úlohy č. 21, že')) == 1

    @pytest.mark.parametrize('text', [
        pytest.param('Let us build on the previous problem about filters.', id='en'),
        pytest.param('Építkezzünk az előző feladat megoldására.', id='hu'),
        pytest.param('Optimální řešení známe z předcházející úlohy.', id='cs'),
        pytest.param('Квик уже с предыдущего задания знает, какую долю.', id='ru'),
        pytest.param('Korzystamy z poprzedniego zadania.', id='pl'),
        pytest.param('Wie in der vorherigen Aufgabe gezeigt.', id='de'),
        pytest.param('Como en el problema anterior.', id='es-postposed'),
    ])
    def test_every_language_the_sources_use(self, tmp_path, text):
        assert len(self.findings(tmp_path, text)) == 1

    def test_a_reference_wrapped_across_a_source_line_still_counts(self, tmp_path):
        """
        `23/thief-pro` writes "predošlej\\núlohe", and a line-by-line version of this check
        missed that one and two others -- the same gap `siunitx-in-prose` had.
        """
        found = self.findings(tmp_path, 'Kvík už vie z\\ predošlej\núlohe, ako na to.')
        assert len(found) == 1
        assert '\n' not in found[0].message

    @pytest.mark.parametrize('text', [
        pytest.param('There remains one last problematic solitaire.', id='problematic'),
        pytest.param('Ešte zostáva posledný problémový solitér.', id='problemovy'),
        pytest.param('Oldjátok meg a feladatot következő adatokkal.', id='head-final-modifier'),
        pytest.param('Nézzük meg a feladat első iterációját.', id='its-own-first-iteration'),
        pytest.param('pole je určené nábojmi na menších šupkách (v tomto príklade 1 a 2).',
                     id='this-example-and-two-digits'),
        pytest.param('<!---\nVyjdeme z predchádzajúcej úlohy.\n--->\nThe Russian text.\n',
                     id='the-slovak-original-in-a-comment'),
        pytest.param('Riešenie `predchádzajúcej úlohy` v~zdroji.', id='code-span'),
        pytest.param('Teda $x_\\text{previous problem}$ je malé.', id='inline-maths'),
    ])
    def test_it_stays_quiet(self, tmp_path, text):
        assert self.findings(tmp_path, text) == []


class TestAScopeMetaThatDoesNotParse:
    """
    The firing case and the two quiet ones, because this check exists precisely because the
    *absence* of a finding was the bug: a volume whose own meta would not parse read clean.
    """

    def scope(self, tmp_path, meta: str | None):
        root = tmp_path / 'naboj'
        (root / 'phys' / '29' / 'problems' / 'x').mkdir(parents=True)
        if meta is not None:
            (root / 'phys' / '29' / 'meta.yaml').write_text(meta)
        return read_scope(root, 'naboj', 'phys/29', ['phys/29/problems/x'])

    def test_a_broken_scope_meta_is_reported(self, tmp_path):
        # A real parse error, not merely odd: `- a\n   - b` folds into one string and parses
        # perfectly, which is its own trap and not the one this check is for.
        src = self.scope(tmp_path, 'problems: [a, b\n')         # unclosed flow sequence
        found = list(checks.scope_meta_unparseable(src))
        assert len(found) == 1
        assert found[0].severity == 'error'

    def test_the_order_really_is_lost_when_it_breaks(self, tmp_path):
        """
        Why it is an error and not a warning: this is what the rest of the audit then believes.
        With no `problems:` every unit is unordered, which is what made `unit-unlisted` and
        `listed-missing` both go quiet and the volume read clean.
        """
        src = self.scope(tmp_path, 'problems: [a, b\n')
        assert all(unit.order is None for unit in src.unit_list)
        assert src.scope_meta is None

    def test_a_scope_with_no_meta_at_all_is_quiet(self, tmp_path):
        """
        The quiet case that matters. Seminar and scholar scopes carry no meta, and a volume that
        has not been given one yet is not a volume with a broken one.
        """
        src = self.scope(tmp_path, None)
        assert src.scope_meta_error is None
        assert not list(checks.scope_meta_unparseable(src))

    def test_a_scope_whose_meta_parses_is_quiet(self, tmp_path):
        src = self.scope(tmp_path, 'problems:\n  - x\n')
        assert src.scope_meta_error is None
        assert not list(checks.scope_meta_unparseable(src))
        assert [unit.order for unit in src.unit_list] == [0]


class TestChemistryIsTaggedLikeEverythingElse:
    """
    `tag-unknown` used to collapse a whole chemistry scope into one scope-level finding, because
    `VALID_TAGS` was physics-only. It is not any more -- it carries `inorganic`, `organic`,
    `acid-base`, `redox` and five more -- so the branch was asserting something false and
    suppressing every per-problem finding for the competition. It was quiet only because no
    chemistry problem is tagged yet.
    """

    def scope(self, tmp_path, scope_name, tags):
        root = tmp_path / 'naboj'
        unit = root / scope_name / 'problems' / 'x'
        unit.mkdir(parents=True)
        (unit / 'meta.yaml').write_text('tags:\n' + ''.join(f'  - {tag}\n' for tag in tags))
        return read_scope(root, 'naboj', scope_name, [f'{scope_name}/problems/x'])

    def test_an_unknown_chemistry_tag_is_reported_against_its_problem(self, tmp_path):
        found = list(checks.tag_unknown(self.scope(tmp_path, 'chem/01', ['not-a-real-tag'])))
        assert len(found) == 1
        assert found[0].unit == 'chem/01/problems/x', 'reported at scope level, not at the problem'
        assert 'not-a-real-tag' in found[0].message

    def test_a_real_chemistry_tag_is_quiet(self, tmp_path):
        """The quiet case, and the reason the old branch is wrong: these are in the vocabulary."""
        src = self.scope(tmp_path, 'chem/01', ['acid-base', 'redox', 'stoichiometry'])
        assert not list(checks.tag_unknown(src))
