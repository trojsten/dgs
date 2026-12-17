from pathlib import Path

import pytest

from modules.seminar.builder.standalone import build


@pytest.mark.parametrize(('marker', 'gender', 'verb'), [
    ('Kubovia', 'm', 'opravovali'),
    ('Kubo', 'm', 'opravoval'),
    ('Lucka', 'f', 'opravovala'),
])
def test_group_names_in_credits(tmp_path, marker, gender, verb):
    unit = 'FKS/37/1/2/02'
    problem = tmp_path / unit
    problem.mkdir(parents=True)
    (tmp_path / 'FKS/meta.yaml').write_text('hacks: {pluralNames: [Kubovia]}\n')
    (problem / 'meta.yaml').write_text(
        'solution: [{name: Kubovia, gender: m}]\n'
        f'evaluation: [{{name: {marker}, gender: {gender}}}]\n'
    )
    build(tmp_path, unit, tmp_path, Path(__file__).parents[1] / 'templates')
    tex = (tmp_path / 'standalone.tex').read_text()
    assert rf'vzorák \textbf{{Kubovia}}, {verb} \textbf{{{marker}}}' in tex
