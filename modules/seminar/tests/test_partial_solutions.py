from pathlib import Path

from core.builder.jinja import StaticRenderer
from modules.seminar.builder.context import ContextBooklet


def test_solution_booklets_omit_unanswered_problems(tmp_path):
    folder = tmp_path / 'FKS/42/1/2'
    folder.mkdir(parents=True)
    (tmp_path / 'FKS/meta.yaml').write_text("""
short: FKS
language: sk
full: {nominative: FKS}
head: {name: Test, email: test@example.org, phone: '123'}
founded: 1985
urls: {web: https://example.org, submit: https://example.org}
email: test@example.org
organisation: {department: {short: D}, faculty: {short: F}, address: A}
categories: [[]]
hacks: {smallLogoRaise: 0pt}
""")
    (tmp_path / 'FKS/42/meta.yaml').write_text('categories: [[], [], [], []]')
    (folder.parent / 'meta.yaml').write_text('')
    (folder / 'meta.yaml').write_text('deadline: 2026-11-02')
    for number, solution in enumerate(['Answer', '  \n', None, 'Another answer'], 1):
        problem = folder / f'{number:02d}'
        problem.mkdir()
        (problem / 'meta.yaml').write_text(
            f"title: Task{number}\nsolution: ''\nevaluation: ''\npoints: {{description: 9}}\n"
        )
        (problem / 'problem.md').write_text('Statement')
        if solution is not None:
            (problem / 'solution.md').write_text(solution)

    booklet = ContextBooklet(tmp_path, 'FKS', 42, 1, 2)
    booklet.validate_repo('FKS', 42, 1, 2)
    context = booklet.data
    renderer = StaticRenderer(Path(__file__).parents[1] / 'templates')
    statements = renderer.render(Path('problems.jtex'), context)
    for n in range(1, 5):
        assert f'Task{n}' in statements
    for template in ('solutions.jtex', 'solutions-full.jtex'):
        tex = renderer.render(Path(template), context)
        assert 'Task1' in tex and 'Task4' in tex
        assert 'Task2' not in tex and 'Task3' not in tex
        assert r'\setcounter{problem}{4}' in tex
        assert r'\setcounter{subsection}{3}' in tex
        assert tex.count(r'\protectedInput{\activeDirectory/solution.tex}') == 2
        assert tex.count(r'\protectedInput{\activeDirectory/problem.tex}') == (2 if 'full' in template else 0)
