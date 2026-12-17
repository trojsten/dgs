import sys
from pathlib import Path

import pytest

import publish_fks as fks
from publish_fks import git


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "source" / fks.FKS
    remote = tmp_path / "remote.git"
    output = tmp_path / "output" / fks.FKS / "42/2/1"
    fragments = tmp_path / "build" / fks.FKS / "42/2/1"
    monkeypatch.setattr(fks, "ROOT", tmp_path)
    monkeypatch.setattr(fks, "REPO", repo)
    monkeypatch.delenv("SEMINARE_TOKEN", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    git(tmp_path, "init", "--bare", remote)
    git(tmp_path, "init", "-b", "master", repo)
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "remote", "add", "origin", remote)
    task = repo / "42/2/1/01"
    task.mkdir(parents=True)
    (repo / "42/meta.yaml").write_text("categories: [[]]")
    (task.parent / "meta.yaml").write_text("deadline: 2026-03-01")
    (repo / "meta.yaml").write_text("language: sk")
    (task / "meta.yaml").write_text("title: Test\nsolution: ''\nevaluation: ''\npoints: {description: 9}\n")
    (task / "problem.md").write_text("Statement")
    (task / "solution.md").write_text("Unpublished solution")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "master")
    git(repo, "switch", "-c", "web")
    (task / "solution.md").write_text("Previous solution")
    (repo / "42/2/2").mkdir()
    (repo / "42/2/2/meta.yaml").write_text("another round")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "web")
    git(repo, "push", "origin", "master", "web")
    (task / "problem.md").write_text("local edits")
    (fragments / "01").mkdir(parents=True)
    (fragments / "01/problem.html").write_text('<img src="x.svg">')
    (fragments / "01/x.svg").write_text("<svg/>")
    (fragments / "01/solution.html").write_text("New solution")
    (fragments / "01/secret.png").write_bytes(b"private")
    output.mkdir(parents=True)
    (output / "01").mkdir()
    (output / "01/index.html").write_text("<html>Both texts</html>")
    (output / "problems.pdf").write_bytes(b"%PDF-1.4 statement")
    (output / "solutions.pdf").write_bytes(b"%PDF-1.4 solution")
    return repo, remote, fragments, output


def run(monkeypatch, *flags):
    monkeypatch.setattr(sys, "argv", ["publish_fks.py", "42", "2", "1", "--no-build", *flags])
    fks.main()


def test_center_captions(tmp_path):
    path = Path("01/solution.html")
    (tmp_path / path.parent).mkdir()
    (tmp_path / path).write_text(
        '<figcaption aria-hidden="true">Náčrt</figcaption>'
        "<figcaption>obrázok 1: <em>Graf</em></figcaption>"
        '<figcaption style="text-align: center;">Schéma</figcaption>'
    )
    pages, _ = fks.prepare_html(tmp_path, [path], "r42z3")
    assert pages[path] == (
        '<figcaption style="text-align: center;" aria-hidden="true">Náčrt</figcaption>'
        '<figcaption style="text-align: center;">obrázok 1: <em>Graf</em></figcaption>'
        '<figcaption style="text-align: center;">Schéma</figcaption>'
    )


def test_pandoc_highlighting_uses_fks_styles(tmp_path):
    path = Path("05/solution.html")
    (tmp_path / path.parent).mkdir()
    outside = '<p><span class="co">text</span> <code>x</code></p><pre><code>1</code></pre>'
    block = (
        '<div class="sourceCode" id="cb1"><pre class="sourceCode python"><code class="sourceCode python">'
        '<span id="cb1-1"><a href="#cb1-1"></a><span class="cf">if</span> x <span class="op">&lt;</span> '
        '<span class="dv">3</span>:</span>\n<span id="cb1-2">    <span class="co"># čaj</span></span>'
        "</code></pre></div>"
    )
    (tmp_path / path).write_text(outside + block + outside + block.replace("cb1", "cb2"))
    pages, _ = fks.prepare_html(tmp_path, [path], "r42z1")
    html = pages[path]
    assert html.count(outside) == 2
    assert html.count("codehilite") == 2
    for i in (1, 2):
        assert (
            f'<span id="cb{i}-1"><a href="#cb{i}-1"></a><span class="k">if</span> x <span class="o">&lt;</span> '
            f'<span class="mi">3</span>:</span>\n<span id="cb{i}-2">    <span class="c"># čaj</span></span>'
        ) in html


def test_preview_and_repeat_push(project, monkeypatch):
    repo, remote, _, _ = project
    before = git(remote, "rev-parse", "web")
    master = git(remote, "rev-parse", "master")
    run(monkeypatch, "--diff")
    assert git(remote, "rev-parse", "web") == before
    run(monkeypatch, "--push")
    commit = git(remote, "rev-parse", "web")
    assert git(remote, "rev-parse", "web^") == before
    html = git(remote, "show", "web:42/2/1/01/problem.html")
    assert 'src="/uploads/contest/fks/rounds/r42l1/1/x.svg"' in html
    assert "max-width: 100%" in html and "margin: auto" in html
    assert "Both texts" not in html
    assert git(remote, "show", "web:42/2/1/01/x.svg") == "<svg/>"
    assert git(remote, "show", "web:42/2/1/01/solution.md") == "Previous solution"
    assert git(remote, "show", "web:42/2/2/meta.yaml") == "another round"
    assert "secret.png" not in git(remote, "ls-tree", "-r", "web")
    run(monkeypatch, "--push")
    assert git(remote, "rev-parse", "web") == commit
    assert git(remote, "rev-parse", "master") == master
    assert git(repo, "rev-parse", "HEAD") == before
    assert (repo / "42/2/1/01/problem.md").read_text() == "local edits"
    assert len(git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("failure", ["empty", "template", "image", "pdf", "missing_pdf"])
def test_failed_checks_do_not_push(project, monkeypatch, failure):
    repo, remote, fragments, output = project
    flags = []
    if failure == "empty":
        (fragments / "01/problem.html").write_text("\n")
    if failure == "template":
        (fragments / "01/problem.html").write_text("<p>(§ value §)</p>")
    if failure == "image":
        (fragments / "01/x.svg").unlink()
    if failure in ("pdf", "missing_pdf"):
        flags.append("--pdf")
    if failure == "pdf":
        (output / "problems.pdf").write_bytes(b"bad")
    if failure == "missing_pdf":
        (output / "problems.pdf").unlink()
    before = git(remote, "rev-parse", "web")
    with pytest.raises(SystemExit, match="Chyba"):
        run(monkeypatch, "--push", *flags)
    assert git(remote, "rev-parse", "web") == before
    assert len(git(repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("value", [None, "", " \n"])
def test_missing_solutions(project, value):
    repo, _, _, _ = project
    source = repo / "42/2/1"
    solution = source / "01/solution.md"
    if value is None:
        solution.unlink()
    else:
        solution.write_text(value)
    assert fks.select_texts(source, ["problem", "solution"]) == [Path("01/problem.html")]
    with pytest.raises(ValueError, match="Žiadne neprázdne"):
        fks.select_texts(source, ["solution"])


def test_skip_solutions(project, monkeypatch):
    repo, remote, _, _ = project
    run(monkeypatch, "--both", "--skip-solutions", "01", "--push")
    assert git(remote, "show", "web:42/2/1/01/solution.md") == "Previous solution"
    assert "solution.html" not in git(remote, "ls-tree", "-r", "web")
    assert git(repo, "show", "master:42/2/1/01/solution.md") == "Unpublished solution"
    with pytest.raises(SystemExit, match="od 1 do 1"):
        run(monkeypatch, "--solutions", "--skip-solutions", "2")


def test_skip_multiple_solutions_in_pdf_build(project, monkeypatch):
    repo, remote, _, _ = project
    before = git(remote, "rev-parse", "web")
    with pytest.raises(SystemExit):
        run(monkeypatch, "--solutions", "--pdf", "--skip-solutions", "1", "--push")
    assert git(remote, "rev-parse", "web") == before

    def build(work, relative, texts, pdfs):
        source = work / "source" / fks.FKS / relative
        assert not (source / "01/solution.md").exists()
        assert (source / "02/solution.md").read_text() == "Second"
        assert not (source / "03/solution.md").exists()
        assert texts == [Path("02/solution.html")]
        assert pdfs == ["solutions.pdf"]
        fragments = work / "build" / fks.FKS / relative / "02"
        fragments.mkdir(parents=True)
        (fragments / "solution.html").write_text("Second")
        output = work / "output" / fks.FKS / relative
        output.mkdir(parents=True)
        (output / "solutions.pdf").write_bytes(b"%PDF-1.4 Second")

    git(repo, "switch", "master")
    (repo / "42/meta.yaml").write_text("categories: [[], [], []]")
    for number, name in [("02", "Second"), ("03", "Third")]:
        task = repo / "42/2/1" / number
        task.mkdir()
        (task / "solution.md").write_text(name)
        (task / "meta.yaml").write_text(f"title: {name}")
        (task / "problem.md").write_text("Question")
    git(repo, "add", "42/meta.yaml", "42/2/1/02", "42/2/1/03")
    git(repo, "commit", "-m", "add two problems")
    git(repo, "push", "origin", "master")
    git(repo, "switch", "web")
    git(repo, "checkout", "master", "--", "42/2/1/02/problem.md")
    git(repo, "commit", "-m", "second statement")
    git(repo, "push", "origin", "web")
    monkeypatch.setattr(fks, "build", build)
    monkeypatch.setattr(
        sys, "argv", ["publish_fks.py", "42", "2", "1", "--solutions", "--pdf", "--skip-solutions", "1", "3", "--push"]
    )
    fks.main()
    assert git(repo, "show", "master:42/2/1/01/solution.md") == "Unpublished solution"
    assert git(remote, "show", "web:42/2/1/01/solution.md") == "Previous solution"
    assert git(remote, "show", "web:42/2/1/02/solution.html") == "Second"
    assert "42/2/1/03" not in git(remote, "ls-tree", "-r", "--name-only", "web")
    assert git(remote, "show", "web:42/2/1/solutions.pdf") == "%PDF-1.4 Second"


def test_no_solutions_only_publishes_problem_pdf(project, monkeypatch, tmp_path):
    _, remote, _, _ = project
    writer = tmp_path / "writer"
    git(tmp_path, "clone", "-b", "master", remote, writer)
    (writer / "42/2/1/01/solution.md").write_text("")
    git(writer, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-am", "empty")
    git(writer, "push", "origin", "master")
    run(monkeypatch, "--both", "--pdf", "--push")
    assert "solutions.pdf" not in git(remote, "ls-tree", "-r", "web")
    assert "problems.pdf" in git(remote, "ls-tree", "-r", "web")
    assert git(remote, "show", "web:42/2/1/01/solution.md") == "Previous solution"


@pytest.mark.parametrize(
    "flags, names",
    [
        ([], []),
        (["--pdf"], ["problems.pdf"]),
        (["--solutions", "--pdf"], ["solutions.pdf"]),
        (["--both", "--pdf"], ["problems.pdf", "solutions.pdf"]),
    ],
)
def test_round_pdfs(project, monkeypatch, flags, names):
    _, remote, _, output = project
    before = git(remote, "rev-parse", "web")
    run(monkeypatch, *flags, "--diff")
    assert git(remote, "rev-parse", "web") == before
    run(monkeypatch, *flags, "--push")
    tree = git(remote, "ls-tree", "-r", "--name-only", "web").splitlines()
    assert [path for path in tree if path.endswith(".pdf")] == [f"42/2/1/{name}" for name in names]
    for name in names:
        assert git(remote, "rev-parse", f"web:42/2/1/{name}") == git(remote, "hash-object", output / name)


def test_pdf_only_change_and_repeat_push(project, monkeypatch):
    _, remote, _, output = project
    run(monkeypatch, "--both", "--pdf", "--push")
    before = git(remote, "rev-parse", "web")
    (output / "problems.pdf").write_bytes(b"%PDF-1.7\x00new")
    (output / "solutions.pdf").write_bytes(b"%PDF-1.7\x00private")
    run(monkeypatch, "--push")
    assert git(remote, "rev-parse", "web") == before
    run(monkeypatch, "--pdf", "--push")
    assert git(remote, "diff", "--name-only", before, "web") == "42/2/1/problems.pdf"
    run(monkeypatch, "--pdf", "--push")
    assert git(remote, "rev-parse", "web^") == before


def test_build_fetches_new_master_before_ninja(project, monkeypatch, tmp_path):
    repo, remote, _, _ = project
    writer = tmp_path / "writer"
    git(tmp_path, "clone", "-b", "master", remote, writer)
    (writer / "42/2/1/01/problem.md").write_text("New on remote")
    git(writer, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-am", "update")
    git(writer, "push", "origin", "master")
    assert git(repo, "rev-parse", "origin/master") != git(remote, "rev-parse", "master")

    for name in ("core", "modules", "tools", "assets", "pandoc.py", "standalone.py"):
        (tmp_path / name).symlink_to(Path(fks.__file__).parent / name)
    monkeypatch.setattr(sys, "argv", ["publish_fks.py", "42", "2", "1", "--push"])
    fks.main()
    assert git(remote, "show", "web:42/2/1/01/problem.html") == "<p>New on remote</p>"
    assert git(repo, "show", "master:42/2/1/01/problem.md") == "Statement"


def test_fetch_failure_stops_before_build(project, monkeypatch, tmp_path):
    repo, remote, _, _ = project
    before = git(remote, "rev-parse", "web")
    git(repo, "remote", "set-url", "origin", tmp_path / "offline.git")
    monkeypatch.setattr(fks, "build", lambda *args: pytest.fail("Built stale data"))
    monkeypatch.setattr(sys, "argv", ["publish_fks.py", "42", "2", "1", "--push"])
    with pytest.raises(SystemExit, match="fetch"):
        fks.main()
    assert git(remote, "rev-parse", "web") == before
