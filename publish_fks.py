#!/usr/bin/env -S uv run --locked python
"""Build and publish one FKS round without switching the user's checkout."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote

import yaml

from core.html import page

ROOT = Path(__file__).resolve().parent
FKS = Path("seminar/FKS")
REPO = ROOT / "source" / FKS

# fks.sk loads Pygments CSS scoped to .codehilite. Keep Pandoc's line anchors
# and escaped code, translating only the token classes inside highlighted blocks.
PANDOC_BLOCK = re.compile(r'<pre\s+class="sourceCode\b[^>]*>\s*<code\b[^>]*>.*?</code>\s*</pre>', re.DOTALL)
PYGMENTS_CLASSES = {
    "al": "err",
    "an": "nd",
    "at": "na",
    "bn": "m",
    "bu": "nb",
    "cf": "k",
    "ch": "sc",
    "cn": "kc",
    "co": "c",
    "cv": "c",
    "do": "sd",
    "dt": "kt",
    "dv": "mi",
    "er": "err",
    "ex": "nx",
    "fl": "mf",
    "fu": "nf",
    "im": "kn",
    "in": "c",
    "kw": "k",
    "op": "o",
    "ot": "k",
    "pp": "cp",
    "sc": "se",
    "ss": "s",
    "st": "s",
    "va": "nv",
    "vs": "s",
    "wa": "c",
}


def web_code(match):
    block = match.group().replace('class="sourceCode', 'class="codehilite sourceCode', 1)
    return re.sub(
        r'<span class="([a-z]{2})">',
        lambda token: f'<span class="{PYGMENTS_CLASSES.get(token[1], token[1])}">',
        block,
    )


def git(repo, *args):
    return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()


@contextmanager
def checkout(path, ref):
    git(REPO, "worktree", "add", "--quiet", "--detach", path, ref)
    try:
        yield path
    finally:
        git(REPO, "worktree", "remove", "--force", path)


def select_texts(source, kinds, skip_solutions=()):
    # The seminar builder uses the volume's categories to count problems.
    meta = yaml.safe_load((source.parents[1] / "meta.yaml").read_text())
    categories = meta.get("categories") if isinstance(meta, dict) else None
    if not isinstance(categories, list) or not categories or not source.is_dir():
        raise ValueError(f"Kolo {source} neexistuje alebo nemá úlohy.")
    if any(n < 1 or n > len(categories) for n in skip_solutions):
        raise ValueError(f"Čísla vynechaných úloh musia byť od 1 do {len(categories)}.")
    texts = []
    for n in range(1, len(categories) + 1):
        for kind in kinds:
            path = Path(f"{n:02d}/{kind}.md")
            if kind == "solution" and (n in skip_solutions or not (source / path).is_file()):
                print(f"Vynechávam vzorák {path}.")
                continue
            if not (source / path).read_text().strip():
                if kind == "problem":
                    raise ValueError(f"Prázdny zdroj {path}. Kolo nie je kompletné.")
                print(f"Preskakujem prázdny vzorák {path}.")
                continue
            texts.append(path.with_suffix(".html"))
    if not texts:
        raise ValueError("Žiadne neprázdne texty na publikovanie.")
    return texts


def ninja(work, *targets):
    # The runner daemon would outlive the temporary checkout.
    subprocess.run(["ninja", "-j4", *targets], cwd=work, check=True, env={**os.environ, "DGS_NO_DAEMON": "1"})


def build(work, relative, texts, pdfs):
    for name in ("assets", "core", "modules", "tools", "pandoc.py", "standalone.py"):
        (work / name).symlink_to(ROOT / name)
    # Prefer this checkout's class even when TEXMFHOME points to an older DGS.
    (work / "dgs.cls").symlink_to("core/latex/dgs.cls")
    subprocess.run(
        [sys.executable, "-m", "tools.ninja.generate", "--scope", f"seminar:FKS/{relative}"], cwd=work, check=True
    )
    fragments = Path("build") / FKS / relative
    output = Path("output") / FKS / relative
    ninja(work, *(fragments / text for text in texts), *(output / pdf for pdf in pdfs))
    if pdfs:
        for text in texts:
            tex = work / fragments / text.with_suffix(".tex")
            if not tex.read_text().strip():
                raise ValueError(f"Prázdny výstup pre PDF {tex}")


def image_name(match):
    name = unquote(match["src"])
    if not re.fullmatch(r"[\w.-]+\.(?:png|jpg|svg)", name):
        raise ValueError(f"Neplatný názov obrázka: {name}")
    return name


def web_image(match, task, slug):
    name = image_name(match)
    url = f"/uploads/contest/fks/rounds/{slug}/{int(task.name)}/{quote(name)}"
    attrs = match["before"] + match["after"]
    style = page.RE_STYLE.search(attrs)
    size = page.size(style["style"] if style else "", task / name)
    attrs = page.RE_STYLE.sub("", attrs).rstrip().removesuffix("/").rstrip()
    return f'<img src="{url}"{attrs} style="{size}; max-width: 100%; display: block; margin: auto;">'


def prepare_html(fragments, texts, slug, *, work=None):
    # A standalone index.html contains both texts and a whole document. Sync
    # needs just the selected fragments and the assets those fragments use.
    pages = {}
    images = set()
    for path in texts:
        html = (fragments / path).read_text()
        if not html.strip():
            raise ValueError(f"Prázdne HTML {path}")
        if "(§" in html or "§)" in html:
            raise ValueError(f"V {path} zostala nespracovaná premenná šablóny.")
        for match in page.RE_IMG_WHOLE.finditer(html):
            images.add(path.parent / image_name(match))
        pages[path] = re.sub(
            r"<figcaption\b(?![^>]*\sstyle\s*=)",
            '<figcaption style="text-align: center;"',
            PANDOC_BLOCK.sub(web_code, html),
        )

    if images and work is not None:
        ninja(work, *(fragments.relative_to(work) / image for image in sorted(images)))
    for path, html in pages.items():
        pages[path] = page.RE_IMG_WHOLE.sub(
            lambda match, task=fragments / path.parent: web_image(match, task, slug), html
        )
    return pages, sorted(images)


def stage(web, relative, source, fragments, pages, images, pdfs):
    target = web / relative
    if any(p.is_symlink() for p in (web / relative.parts[0], target.parent, target)):
        raise ValueError("Cesta ku kolu na webe obsahuje symbolický odkaz.")
    target.mkdir(parents=True, exist_ok=True)
    # Sync reads the deadline from the round and the title and points from each task.
    files = {Path("meta.yaml"): source / "meta.yaml"}
    for path in pages:
        task = target / path.parent
        if task.is_symlink():
            raise ValueError(f"Symbolický odkaz namiesto adresára úlohy {task}")
        task.mkdir(exist_ok=True)
        if path.with_name("problem.html") not in pages and not any(
            (task / name).is_file() for name in ("problem.html", "problem.md")
        ):
            raise ValueError(f"Úloha {path.parent} na webe nemá zadanie. Najprv publikuj zadania.")
        meta = path.with_name("meta.yaml")
        files[meta] = source / meta
    for image in images:
        if not (fragments / image).stat().st_size:
            raise ValueError(f"Prázdny obrázok {image}")
        files[image] = fragments / image
    for pdf in pdfs:
        with pdf.open("rb") as file:
            if file.read(5) != b"%PDF-":
                raise ValueError(f"Neplatné PDF {pdf.name}")
        files[Path(pdf.name)] = pdf
    for path, src in files.items():
        (target / path).unlink(missing_ok=True)
        shutil.copyfile(src, target / path)
    for path, html in pages.items():
        (target / path).unlink(missing_ok=True)
        (target / path).write_text(html)
        (target / path.with_suffix(".md")).unlink(missing_ok=True)
    git(web, "add", "-A", "--", relative)


def publish(args, work):
    if Path(git(REPO, "rev-parse", "--show-toplevel")) != REPO:
        raise ValueError(f"Chýba samostatný Git repozitár {REPO}.")
    git(
        REPO,
        "fetch",
        "--atomic",
        "--no-tags",
        "origin",
        "master:refs/remotes/origin/master",
        "web:refs/remotes/origin/web",
    )

    relative = Path(f"{args.volume}/{args.semester}/{args.round}")
    slug = f"r{args.volume}{'z' if args.semester == 1 else 'l'}{args.round}"
    root = ROOT if args.no_build else work
    fragments = root / "build" / FKS / relative
    output = root / "output" / FKS / relative
    kinds = args.kinds

    with checkout(work / "source" / FKS, "origin/master") as master, checkout(work / "web", "origin/web") as web:
        revision = git(master, "rev-parse", "--short", "HEAD")
        print(
            f"FKS {relative} ({slug}), master {revision}, web {git(web, 'rev-parse', '--short', 'HEAD')}",
            flush=True,
        )
        source = master / relative
        texts = select_texts(source, kinds, args.skip_solutions)
        pdfs = [f"{kind}s.pdf" for kind in kinds if args.pdf and any(t.stem == kind for t in texts)]
        if "solutions.pdf" in pdfs:
            # Only the temporary checkout is used to assemble the PDF.
            for n in args.skip_solutions:
                (source / f"{n:02d}/solution.md").unlink(missing_ok=True)
        if args.no_build:
            print(f"Používam lokálne súbory v {root} bez kontroly aktuálnosti.")
        else:
            build(work, relative, texts, pdfs)
        pages, images = prepare_html(fragments, texts, slug, work=None if args.no_build else work)
        stage(web, relative, source, fragments, pages, images, [output / name for name in pdfs])
        changes = git(web, "diff", "--cached", "--stat")
        print(changes or "Vybrané súbory sú už aktuálne.")
        if changes and args.diff:
            print(git(web, "diff", "--cached"))
        if not args.push:
            print("Náhľad. Na publikovanie pridaj --push.")
            return
        if changes:
            message = f"FKS {relative}: {', '.join(kinds)} ({revision})"
            print(git(web, "commit", "-m", message))
            git(web, "push", "origin", "HEAD:refs/heads/web")
            print("Zmeny sú v origin/web. Synchronizáciu zabezpečuje GitHub Actions (Sync).")


def main():
    parser = argparse.ArgumentParser(
        description="Zostaví jedno kolo FKS z origin/master. Predvolene iba náhľad zadaní."
    )
    parser.add_argument("volume", type=int, help="ročník od 41")
    parser.add_argument("semester", type=int, choices=[1, 2], help="1 zimná, 2 letná časť")
    parser.add_argument("round", type=int, choices=[1, 2, 3], help="kolo")
    parser.set_defaults(kinds=["problem"])
    kinds = parser.add_mutually_exclusive_group()
    kinds.add_argument("--solutions", dest="kinds", action="store_const", const=["solution"], help="iba vzoráky")
    kinds.add_argument(
        "--both", dest="kinds", action="store_const", const=["problem", "solution"], help="zadania aj vzoráky"
    )
    parser.add_argument("--pdf", action="store_true", help="pridať do vetvy web aj PDF vybraných častí kola")
    parser.add_argument(
        "--skip-solutions",
        type=int,
        nargs="+",
        default=[],
        metavar="N",
        help="vynechať vzoráky zvolených úloh z HTML aj PDF, napr. --skip-solutions 5 7",
    )
    parser.add_argument(
        "--no-build", action="store_true", help="použiť lokálne HTML a obrázky z build/ a PDF z output/"
    )
    parser.add_argument("--diff", action="store_true", help="vypísať aj celý git diff")
    parser.add_argument("--push", action="store_true", help="odoslať zmeny do origin/web a spustiť Sync")
    args = parser.parse_args()
    if args.volume < 41:
        parser.error("GitHub Actions synchronizuje až ročníky od 41.")
    if args.skip_solutions and "solution" not in args.kinds:
        parser.error("--skip-solutions vyžaduje --solutions alebo --both.")
    if args.skip_solutions and args.pdf and args.no_build:
        parser.error("Na vynechanie vybraných vzorákov v PDF treba zostaviť nové PDF. Vynechaj --no-build.")
    try:
        with TemporaryDirectory(prefix="fks-") as tmp:
            publish(args, Path(tmp))
    except (OSError, ValueError, subprocess.CalledProcessError, yaml.YAMLError) as exc:
        sys.exit(f"Chyba: {exc}")


if __name__ == "__main__":
    main()
