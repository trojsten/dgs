import argparse
import collections
import contextlib
import functools
import importlib
import io
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

# `descriptors`, not `modules`: the repo root holds a `modules/` namespace package, and whichever
# came first on sys.path would win.
import capabilities
from descriptors import (
    AUX_EXTENSIONS,
    RENDERABLE_AUX_EXTENSIONS,
    audited_modules,
    describe_source,
    discover_scopes,
    discover_units,
    load_modules,
    scope_depth,
)
import yaml
from flask import Flask, jsonify, render_template, request, send_file

REPO_ROOT = Path(__file__).resolve().parents[2]

# The audit library lives in `core/`, which is not on the path when this file is the entry point.
# And several `core` modules open their data by a repository-relative path -- `core/i18n` reads
# `core/i18n/default.yaml` at import time -- so the process has to run from the root, which is the
# convention everything else here follows: the build graph, `core.mdcheck`, and every subprocess
# this app already launches with `cwd=REPO_ROOT`.
sys.path.insert(0, str(REPO_ROOT))
os.chdir(REPO_ROOT)
from core import metaedit
from core.audit import audit as run_audit
from core.audit import build as audit_build
from core.audit import macros as audit_macros
from core.audit.model import REGISTRY, SEVERITIES
from core.audit.status import (
    STATES,
    TRANSLATED,
    TRANSLATION_STATES,
    shared_file_states,
)
from core.builder import reference, words
from core.builder.context.context import DuplicateKeyError
from core.builder.jinja import MarkdownJinjaRenderer
from core.builder.renderer import build_render_context, render_to_fixpoint
from tools.ninja import bootstrap
from core.i18n import languages as LOCALES


def language_name(code):
    """`uk` means nothing in a column head two characters wide; `Ukrainian (українська)` does."""
    locale = LOCALES.get(code)
    if locale is None:
        return code
    native = locale.data.get('native') or ''
    full = locale.full.capitalize()
    # `English (English)` says nothing twice
    return f'{full} ({native})' if native.casefold() != full.casefold() else full

# Last known-good preview PDFs. `double_xelatex` runs with `-halt-on-error`, so a failed compile
# can leave a truncated file in `output/`; serving a copy means a broken edit keeps showing the
# previous render beside the error log instead of a blank pane.
PDF_CACHE = REPO_ROOT / "build" / ".editor-preview"

# Stands in for the language in cache paths for modules that do not have one.
NO_LANGUAGE = "_"

LANG_RE = re.compile(r"^[a-z]{2,3}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b[()][A-Za-z0-9]")

BUILD_LOCK = threading.Lock()

MODULES = load_modules(REPO_ROOT)

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True


class BadRequest(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


@app.before_request
def refuse_a_foreign_origin():
    """
    A request carrying somebody else's `Origin` is a cross-site request, and this app has no
    session for one to ride on -- but it does not need one, because there is no login either:
    every route acts with the full authority of whoever started the server.

    So the browser's own rules are the whole of the defence, and they only work if we stay out
    of the way of them. Two halves, and the first matters more:

    - **Every route reads its body with a plain `get_json()`**, which requires
      `Content-Type: application/json`. That content type is not one of the three a *simple*
      request may carry, so a cross-origin POST of one is preflighted, and the preflight fails
      because nothing here answers `OPTIONS` with CORS headers. This used to be
      `get_json(force=True)`, which parses the body whatever the content type -- and `text/plain`
      *is* simple, so any page open in the same browser could `fetch` its way to
      `/api/evaluate` (which renders an attacker's string) or `/api/save` plus `/api/compile`
      (which writes a source file and compiles it). No reply needed; the write is the payload.
    - **This**, for what the first half cannot cover: a cross-site `<form>` post, which a
      browser does send an `Origin` for, and any future route that reads something other than
      JSON. A same-origin request from our own page sends no `Origin`, or sends ours.

      It does **not** cover a drive-by `GET` -- a top-level navigation or an `<img src>` sends
      no `Origin` at all, so it passes here. That is sound only as long as every `GET` route is
      read-only, which today they all are; a mutating one would need `Sec-Fetch-Site` or a
      token rather than this.

    `/api/font` is exempt because it is deliberately readable from anywhere -- the sandboxed
    preview iframe has an opaque origin -- and it only ever serves files out of `assets/fonts/`.
    """
    origin = request.headers.get("Origin")
    if origin is None or request.path.startswith("/api/font/"):
        return None
    allowed = {f"http://{request.host}", f"https://{request.host}"}
    if origin not in allowed:
        return jsonify({"error": f"cross-origin request from {origin} refused"}), 403
    return None


@app.errorhandler(BadRequest)
def handle_bad_request(e):
    return jsonify({"error": e.message}), 400


# --- resolving what the request is talking about ----------------------------

class Unit:
    """
    One editable thing, resolved and validated: which module, which directory, what it may hold.

    The unit path is checked by *membership* in the module's discovered set rather than by
    inspecting the string, which settles path traversal at the same time -- no glob ever yields
    a path outside the module's source root.
    """
    def __init__(self, module_name, unit, lang=None):
        self.module = MODULES.get(module_name)
        if self.module is None:
            raise BadRequest(f"Unknown module: {module_name!r}")

        self.kind = discover_units(self.module).get(unit)
        if self.kind is None:
            raise BadRequest(f"No such {self.module.label} unit: {unit!r}")

        self.name = unit
        self.path = self.module.root / unit
        self.languages = self.available_languages()
        self.lang = self.resolve_language(lang)

    def available_languages(self):
        if not self.module.languages:
            return []
        return sorted(
            child.name for child in self.path.iterdir()
            if child.is_dir() and any((child / f"{t}.md").is_file() for t in self.kind.translated)
        )

    def resolve_language(self, lang):
        if not self.module.languages:
            return None
        if lang is None:
            return self.languages[0] if self.languages else None
        if not LANG_RE.match(lang) or lang not in self.languages:
            raise BadRequest(f"Invalid or unavailable language: {lang!r}")
        return lang

    # -- files ---------------------------------------------------------------

    def is_aux(self, target):
        """An auxiliary file is named by path and extension; declared targets are bare names."""
        return target not in self.kind.targets

    def aux_path(self, target):
        """
        Resolve an auxiliary target. Unlike a declared target this is arbitrary text, so it is
        checked rather than trusted: inside the unit, and of an editable kind.
        """
        if not target or target.startswith("/") or ".." in target.split("/"):
            raise BadRequest(f"Invalid file: {target!r}")
        path = (self.path / target).resolve()
        if not path.is_relative_to(self.path.resolve()) or path.suffix not in AUX_EXTENSIONS:
            raise BadRequest(f"Not an editable auxiliary file: {target!r}")
        return path

    def source_path(self, target):
        if self.is_aux(target):
            return self.aux_path(target)
        if self.kind.is_translated(target):
            if not self.lang:
                raise BadRequest(f"{target} is translated, but no language is selected.")
            return self.path / self.lang / f"{target}.md"
        return self.path / f"{target}.md"

    def aux_files(self):
        """
        Every `.gp` and `.dat` the unit holds, at its own level and inside the language directory,
        named relative to the unit so `sk/data.dat` stays distinct from `data.dat`.
        """
        found = []
        directories = [self.path] + ([self.path / self.lang] if self.lang else [])
        for directory in directories:
            if directory.is_dir():
                found += sorted(
                    path.relative_to(self.path).as_posix()
                    for path in directory.iterdir()
                    if path.is_file() and path.suffix in AUX_EXTENSIONS
                )
        return found

    def existing_targets(self):
        """Every file the unit actually has, declared ones in the order the descriptor lists."""
        declared = [t for t in self.kind.targets
                    if (self.lang or not self.kind.is_translated(t))
                    and self.source_path(t).is_file()]
        return declared + self.aux_files()

    @property
    def meta_path(self):
        return self.path / "meta.yaml"

    @property
    def words_path(self):
        """
        This language's `words.yaml`, which may not exist yet.

        `core.builder.words.path_for` is the one rule -- keyed off the locale rather than off any
        file's own directory, because a shared `answer.md` sits at the unit root and is still
        rendered once per language.
        """
        return words.path_for(self.path, self.lang or "")

    def words_rows(self):
        """Every term against every language, for the view the single `words:` block used to be."""
        return words.rows(self.path) if self.path.is_dir() else {}

    # -- build targets -------------------------------------------------------

    def _format(self, template):
        parent = self.name.rsplit("/", 1)[0] if "/" in self.name else ""
        return template.format(unit=self.name, parent=parent,
                               language=self.lang or "", target="{target}")

    def render_target(self, target):
        """
        The build target that renders this file. A gnuplot script keeps its own name and
        extension
        (`render/<module>/%.gp`); a declared target is always `.md`.
        """
        if self.is_aux(target):
            return f"render/{self.module.name}/{self.name}/{target}"
        return self._format(self.kind.render).format(target=target)

    def render_path(self, target):
        return REPO_ROOT / self.render_target(target)

    def tex_target(self, target):
        """
        The build target that converts this file to TeX, or None when there is not one.

        An auxiliary file has none on purpose: a `.gp` becomes a figure through gnuplot, never a
        `.tex`, and `build/.../time.gp.tex` is a target the graph does not declare -- under make
        it reached the fall-through rule that printed `Incorrect fall-through rule called`,
        which is the shape of defect a generated graph makes impossible.
        """
        if self.is_aux(target) or not self.kind.tex:
            return None
        return self._format(self.kind.tex).format(target=target)

    def tex_path(self, target):
        target = self.tex_target(target)
        return REPO_ROOT / target if target else None

    def html_target(self, target):
        """
        The build target that converts this file to an HTML fragment, or None when there is not
        one. Auxiliary files are excluded for the reason `tex_target` excludes them: a `.gp`
        becomes a figure, never a page.
        """
        if self.is_aux(target) or not self.kind.html:
            return None
        return self._format(self.kind.html).format(target=target)

    def html_path(self, target):
        target = self.html_target(target)
        return REPO_ROOT / target if target else None

    def pictures_dir(self):
        """
        Where a relative `<img src>` in this unit's fragments resolves.

        A fragment says `![](x.svg)` because that is what the author wrote next to the problem,
        and the built drawing lands in the unit's own `build/` directory whatever the module --
        beside the problem for Náboj, whose fragments are a level deeper inside the language
        directory, and in the unit directory itself for the monolingual two. `page.py` copies
        the pictures next to the page instead, which is what makes a page self-contained; the
        HTML pane has no page, so it is pointed here.
        """
        return f"build/{self.module.name}/{self.name}/"

    def preview_target(self):
        if not self.kind.preview:
            return None
        return self._format(self.kind.preview)

    def cached_pdf(self):
        return PDF_CACHE / self.module.name / self.name / (self.lang or NO_LANGUAGE) / "preview.pdf"


def unit_from_body(body):
    return Unit(body.get("module"), body.get("unit"), body.get("lang"))


def read_if_exists(path):
    return path.read_text() if path.is_file() else None


# --- reading ----------------------------------------------------------------

#: The editor's own front-end files. Their newest mtime is the version the page asks for.
#: `audit.html` links its two unversioned, which is how a change to the audit page could reach a
#: browser that keeps showing the old one. Both pages are versioned off the newest of the set, so
#: one list serves both.
_ASSETS = ("style.css", "highlight.js", "app.js", "audit.css", "audit.js", "grid.js")


def asset_version() -> str:
    """
    A cache buster, so editing the front end is visible on a reload rather than on a hard one.

    Twice now a stale `app.js` has produced a blank HTML pane that looks exactly like a renderer
    fault: the browser kept the file it loaded at page load, and a rename inside `doHtml` meant
    the handler threw before it ever set the iframe. Nothing about that points at the cache.
    """
    newest = max((Path(app.static_folder, name).stat().st_mtime
                  for name in _ASSETS
                  if Path(app.static_folder, name).is_file()), default=0.0)
    return f"{newest:.0f}"


@app.get("/")
def index():
    return render_template("index.html", assets=asset_version())


def hidden_levels(module):
    """
    Path levels the picker should not offer, because the descriptor leaves no choice there.

    A level qualifies only if every unit kind pins it to a literal *and* they all pin it to the
    same one -- Náboj's `problems/`. Scholar also pins its third level, but to `handouts` in one
    kind and `homework` in another, so that one is a choice and stays. Neither is the same thing
    as a level that merely has one value today: seminar has repositories besides FKS, and hiding
    the competition because only FKS is checked out would give no hint that the others exist.
    """
    depths = {}
    for kind in module.kinds:
        segments = kind.glob.split("/")
        for depth, segment in enumerate(segments):
            literal = segment if depth in kind.fixed_levels else None
            depths.setdefault(depth, set()).add(literal)
    return sorted(depth for depth, values in depths.items()
                  if len(values) == 1 and None not in values)


@app.get("/api/capabilities")
def api_capabilities():
    """
    What this machine can do, and why the picker may be empty.

    One route for both pages: `/audit` needs the same answer, and "what is missing and how do I
    fix it" is one question whether the missing thing is xelatex or `source/naboj/phys`.
    """
    payload = capabilities.capabilities(REPO_ROOT, refresh=request.args.get("refresh") == "1")
    payload = dict(payload, source=describe_source(REPO_ROOT))
    return jsonify(payload)


@app.get("/api/reference")
def api_reference():
    """
    What an author may type: every filter, global, attribute and `meta.yaml` key, with an example.

    The same table `docs/filters.md` is generated from, so the hover and the document cannot
    disagree -- and `core/tests/test_reference.py` holds both to the code they describe. Sent
    whole and once: it is a few tens of kilobytes, it never changes while the server is up, and
    the alternative is a request per hover.
    """
    return jsonify(reference.as_json())


@app.get("/api/modules")
def api_modules():
    """
    Everything the front end needs to build its picker and to read a URL: the modules that exist
    and every unit in each. Sent whole because the client resolves a hash by finding the longest
    unit path that prefixes it, units being of different depths in different modules.
    """
    return jsonify([
        {
            "name": module.name,
            "label": module.label,
            "languages": module.languages,
            "units": sorted(discover_units(module)),
            # What each path level is, and which of them are not a choice at all.
            "levels": sorted({(i, name)
                              for kind in module.kinds
                              for i, name in enumerate(kind.levels)}),
            "hidden_levels": hidden_levels(module),
        }
        for module in sorted(MODULES.values(), key=lambda m: m.label)
    ])


@app.get("/api/unit/<module>/<path:unit>")
def api_unit(module, unit):
    resolved = Unit(module, unit, request.args.get("lang"))
    targets = resolved.existing_targets()
    return jsonify({
        "module": module,
        "unit": unit,
        "langs": resolved.languages,
        "lang": resolved.lang,
        "targets": targets,
        "has_meta": resolved.meta_path.is_file(),
        # So a reload can put the last compiled page straight back in the pane instead of an
        # empty placeholder: the PDF outlives the browser session, it is in the cache.
        "has_pdf": resolved.cached_pdf().is_file(),
        "has_preview": resolved.preview_target() is not None,
        # Whether the module has a TeX rule at all; whether *this* target does is a
        # per-file question the front end answers with `isAux`.
        "has_tex": bool(resolved.kind.tex),
        "meta_yaml": read_if_exists(resolved.meta_path),
        # The active language's words, and every language's at once. The first is editable and
        # the second is the thing the per-language files cost: `21/pool-jump` wrote one subscript
        # in two languages and another in the other two while the shared equation printed the
        # first, and four values on one line is what makes that visible.
        "words_yaml": read_if_exists(resolved.words_path),
        "words_rows": resolved.words_rows(),
        "files": {t: read_if_exists(resolved.source_path(t)) for t in targets},
    })


# --- running the build ------------------------------------------------------

def build_env():
    """
    How to invoke ninja, and in what environment.

    `uv run` is here only to put the project's interpreter on PATH, because the generated rules
    call a bare `python`. When uv is absent we call ninja directly and prepend the directory of
    the interpreter running this app -- in a venv that is exactly where both `python` and
    `ninja` live -- so an editor started from an activated venv works with no uv installed.
    """
    launcher = capabilities.capabilities(REPO_ROOT)["launcher"]
    env = None
    if launcher["path_prefix"]:
        env = dict(os.environ)
        env["PATH"] = launcher["path_prefix"] + os.pathsep + env.get("PATH", "")
    return launcher["argv"], env


#: `build.ninja` present before Ninja is asked to read it. Ninja regenerates the graph when it is
#: stale -- `tools/ninja/generate.py` is emitted as a `generator` rule depending on the
#: directories whose listings it was computed from -- so only its *absence* is ours to fix, and
#: `./dgs-build` fixes it the same way from a terminal.
ensure_graph = functools.partial(bootstrap.ensure_graph, REPO_ROOT, python=sys.executable)


def run_build(target, *, timeout=60):
    """
    Run the build and return the same dict `build_result` does -- or say why we could not.

    Without the guards, a machine with no ninja and no uv raises `FileNotFoundError` out of the
    route, Flask answers 500 with an HTML body, and the front end's `fetchJSON` reports a bare
    "HTTP 500", which tells nobody what to install.
    """
    argv, env = build_env()
    if (failed := ensure_graph(env=env)) is not None:
        return refusal(target, 'the build graph could not be generated',
                       f'`tools.ninja.generate` failed:\n\n{failed.stderr.strip()}\n')
    try:
        result = subprocess.run(
            [*argv, target], cwd=REPO_ROOT, capture_output=True, text=True,
            timeout=timeout, env=env,
        )
    except FileNotFoundError:
        return refusal(
            target, f"{argv[0]} is not installed",
            f"The editor builds through `{' '.join(argv)}`, and `{argv[0]}` is not on PATH.\n\n"
            f"See install.md, or run\n\n    uv run python tools/editor/capabilities.py\n")
    except subprocess.TimeoutExpired:
        return refusal(target, f"timed out after {timeout} s",
                       f"`ninja {target}` did not finish within {timeout} seconds.\n")
    return build_result(target, result)


# XeLaTeX runs with `-file-line-error`, so its errors arrive as `file.tex:12: message`.
LATEX_ERROR_RE = re.compile(r"^\.?/?\S+\.tex:(\d+):\s*(.+)$", re.MULTILINE)
# The renderer raises through to the top level, so an authoring mistake in meta.yaml or in a
# `(§ … §)` tag reaches us as the last line of a Python traceback.
PYTHON_ERROR_RE = re.compile(r"^(?:[\w.]+\.)?(\w*(?:Error|Exception)):\s*(.+)$", re.MULTILINE)
# `MissingVariablesError` interpolates the whole template into its message before naming the
# variables, so the part worth reading is the list at the very end, several lines down. Greedy
# `.*` skips the template to the last `: [...]`.
MISSING_VARS_RE = re.compile(r"MissingVariablesError: Missing variables in .*: (\[[^\[\]]*\])", re.DOTALL)


def elide(summary, limit=160):
    summary = " ".join(summary.split())
    return summary if len(summary) <= limit else summary[:limit - 1].rstrip() + "…"


def summarise_failure(text):
    """
    The one line worth reading, pulled out of a few hundred that are not.

    A bad meta.yaml buries `Missing keys: 'authors', 'tags'` under a pretty-printed schema and a
    twenty-frame traceback; a bad equation buries the TeX error under the package banner. Both
    stay in the log, but neither should have to be hunted for.
    """
    if missing := MISSING_VARS_RE.search(text):
        return elide(f"Missing variables: {missing.group(1)}")
    if latex := LATEX_ERROR_RE.search(text):
        return elide(f"line {latex.group(1)}: {latex.group(2)}")
    if python := list(PYTHON_ERROR_RE.finditer(text)):
        name, message = python[-1].groups()
        return elide(f"{name}: {message}")
    return None


def build_result(target, result):
    combined = ANSI_RE.sub("", result.stdout + result.stderr)
    return {
        "ok": result.returncode == 0,
        "returncode": result.returncode,
        "command": f"ninja {target}",
        "summary": None if result.returncode == 0 else summarise_failure(combined),
        "stdout": ANSI_RE.sub("", result.stdout),
        "stderr": ANSI_RE.sub("", result.stderr),
    }


def refusal(target, summary, explanation):
    """A failure of ours rather than the build's: no exit code, and a reason worth reading."""
    return {"ok": False, "returncode": None, "command": f"ninja {target}",
            "summary": summary, "stdout": explanation, "stderr": ""}


def tier_refusal(tier_id, target):
    """
    This machine cannot do that stage -- which is the same shape of answer as `refusal`, so the
    front end's "Cannot compile" path (`returncode === null`) renders it with no change.
    """
    tier = capabilities.tier(REPO_ROOT, tier_id)
    commands = "\n".join(f"    {line}" for line in tier.install)
    return refusal(
        target, f"{tier.label} is not available here",
        f"{tier.reason}.\n\n"
        + (f"To enable it:\n\n{commands}\n\n" if commands else "")
        + "See install.md, or run\n\n    uv run python tools/editor/capabilities.py\n")


def missing_meta_result(target, unit):
    """
    A unit with no `meta.yaml` is not in the build graph at all, so Ninja answers
    `unknown target`, naming the PDF rather than the file that is actually missing. (Make said
    `No rule to make target` for the same reason.) Say what is wrong instead -- an unconverted
    unit opens in the editor precisely so that a meta.yaml can be written for it.
    """
    return refusal(
        target, "meta.yaml does not exist",
        f"{unit.meta_path.relative_to(REPO_ROOT)} does not exist.\n\n"
        f"Every render rule needs it, so nothing can be built until it is written. "
        f"Fill in the meta.yaml pane and save.\n",
    )


def build(unit, build_target, *, timeout=60):
    if not unit.meta_path.is_file():
        return missing_meta_result(build_target, unit)
    return run_build(build_target, timeout=timeout)


# --- writing ----------------------------------------------------------------

def write_through(path, content: str) -> None:
    r"""
    Write a file, refusing to follow a symlink.

    Two different problems, one answer, and the second is the one that will actually be met.

    **A translation is often a symlink**, deliberately: 84 files under `source/` are, so that
    `28/john-doe/pl/solution.md` *is* `en/solution.md` and a translation nobody has written yet
    mirrors its master rather than keeping a stale copy. `Path.write_text` follows, so opening
    the Polish tab and saving silently rewrote the English source -- the exact failure CLAUDE.md
    warns bulk scripts about, reachable here with one keystroke and no warning at all.

    **And a path is content.** The repositories under `source/` are cloned from GitHub; a
    `meta.yaml` that arrives as a symlink to `~/.ssh/authorized_keys` is a file this function
    would otherwise fill with whatever the editor sent.

    Refusing by name is the whole fix. Breaking the link to write a real file would silently
    undo a deliberate mirror, which is worse than saying so.
    """
    if path.is_symlink():
        raise BadRequest(
            f"{path.name} is a symlink to {os.readlink(path)} -- refusing to write through it. "
            f"A mirrored translation is edited at its source, not through the link.")
    path.write_text(content)


def write_files(unit, files):
    """
    Write back every buffer the editor sent. All of a unit's files are open at once, so a save or
    a compile has to flush all the dirty ones -- compiling only the active tab would silently
    preview a mixture of edited and stale text.
    """
    if files.get("meta_yaml") is not None:
        write_through(unit.meta_path, files["meta_yaml"])

    # On the same unconditional footing as the meta, and for the same reason: a problem that has
    # no words yet is exactly the one somebody is adding words to, so refusing to create the file
    # would mean the editor could only edit words that already existed. Emptied, it is removed --
    # an empty `words.yaml` and no `words.yaml` mean the same thing to every reader, and leaving
    # one behind would make `languages()` claim a language that declares nothing.
    if (content := files.get("words_yaml")) is not None:
        if not unit.lang:
            raise BadRequest("Words are per language, and no language is selected.")
        if content.strip():
            unit.words_path.parent.mkdir(parents=True, exist_ok=True)
            write_through(unit.words_path, content)
        elif unit.words_path.is_file():
            unit.words_path.unlink()

    for target, content in (files.get("targets") or {}).items():
        source_path = unit.source_path(target)
        if not source_path.is_file():
            raise BadRequest(f"Refusing to create a new file: {target} does not exist")
        write_through(source_path, content)


# --- evaluating a fragment --------------------------------------------------

#: What to render in for a module that has no languages. `tools/ninja/generate.py`'s
#: `SCOPE_LANGUAGE` is the same decision made in the same place, and the two should not disagree
#: about what a monolingual module is written in.
DEFAULT_LANGUAGE = "sk"

#: How long an evaluated fragment may be before the popup gets an ellipsis instead. A `|disp` of
#: a twelve-row `aligned` is a legitimate answer and still not a tooltip.
EVALUATION_LIMIT = 1200

#: The last few render contexts, keyed by everything that goes into one. Building a context
#: evaluates every `derived:` expression, which is the only slow part of an evaluation, and the
#: hover asks for one fragment at a time off the same buffer -- so the second hover in a problem
#: should cost a Jinja render and nothing else. Small on purpose: the key holds the whole meta
#: text, so an edited buffer is simply a different context and the stale one falls off the end.
CONTEXT_CACHE = collections.OrderedDict()
CONTEXT_CACHE_SIZE = 8


def module_cli(module):
    """
    The module's own renderer CLI class, which is where `context_cls` and `equation_numbering`
    live. Found by the module's name, the way everything else about a module is -- nothing here
    names Náboj, seminar or scholar, and a fourth module needs no entry.
    """
    try:
        return importlib.import_module(f"modules.{module.name}.builder.renderer").CLIInterface
    except (ImportError, AttributeError) as e:
        raise BadRequest(f"{module.label} has no standalone renderer to evaluate against: {e}")


def evaluation_context(unit, target, meta_text, words_text=None):
    """
    The context a tag in this file would be rendered against, built from the buffer as it stands.

    `build_render_context` is the renderer's own, so what the popup shows and what the build
    writes come out of one definition. The meta is parsed from `meta_text` rather than read from
    disk because the whole point is to answer for the text on screen, which is usually unsaved --
    and `words_text` is the same bargain for the words pane, which a tag reaches as readily
    through an `eq:` entry as through the prose. A words buffer that does not parse yet falls
    back to the file: half-typed YAML is the normal state of a pane being edited, and a popup
    that goes blank on every keystroke is worse than one a save behind.
    """
    cli = module_cli(unit.module)
    language = unit.lang or DEFAULT_LANGUAGE
    filename = unit.source_path(target).name if target else ""
    key = (unit.module.name, unit.name, language, filename, meta_text, words_text)
    if key in CONTEXT_CACHE:
        CONTEXT_CACHE.move_to_end(key)
        return CONTEXT_CACHE[key]

    meta = cli.context_cls(str(unit.meta_path), unit.meta_path, text=meta_text)
    meta.add(id=unit.meta_path.parent.name)
    meta.validate()
    unit_words = None
    if words_text is not None:
        try:
            unit_words = words.load_string(words_text, where=unit.words_path)
        except (words.WordsFileError, DuplicateKeyError):
            unit_words = None
    context = build_render_context(
        meta, language, root=unit.path,
        labelled=cli.equation_numbering.get(filename, True),
        captioned=cli.figure_captions.get(filename, True),
        unit_words=unit_words)

    CONTEXT_CACHE[key] = context
    while len(CONTEXT_CACHE) > CONTEXT_CACHE_SIZE:
        CONTEXT_CACHE.popitem(last=False)
    return context


#: One Jinja environment per root. Building one registers 182 filters and 32 globals and costs
#: more than the render it is for, which is the whole of the difference between a popup that
#: appears and one you wait for.
RENDERERS = {}


def evaluate_fragment(fragment, context, root):
    """One fragment, rendered the way a file is -- two passes, display tags settled before each."""
    renderer = RENDERERS.get(root)
    if renderer is None:
        renderer = RENDERERS[root] = MarkdownJinjaRenderer(root=root)
    text = render_to_fixpoint(fragment, context.data, renderer=renderer).strip()
    if len(text) > EVALUATION_LIMIT:
        text = text[:EVALUATION_LIMIT] + " …"
    return text


@app.post("/api/evaluate")
def api_evaluate():
    """
    What some fragments of template evaluate to in this unit's context. Nothing is written.

    The editor asks this to show, in the reference popup, what the tag under the pointer actually
    produces here -- the number, the equation, the word -- rather than the generic example the
    reference table carries. So it is in-process and reads the buffers out of the request: a
    build target would write the file, take seconds, and answer for the last save.

    A fragment that fails is reported as a failure of its own; only a context that cannot be
    built at all fails the request, because that is one answer for every fragment and it is the
    answer -- a broken `derived:` expression is exactly what somebody hovering wants told.
    """
    body = request.get_json()
    unit = unit_from_body(body)
    target = body.get("target")
    if target:
        unit.source_path(target)        # validates
    fragments = body.get("fragments") or []
    if not isinstance(fragments, list) or not all(isinstance(f, str) for f in fragments):
        raise BadRequest("`fragments` must be a list of strings")

    meta_text = body.get("meta_yaml")
    if meta_text is None:
        if not unit.meta_path.is_file():
            return jsonify({"ok": False, "error": f"{unit.name} has no meta.yaml yet."})
        meta_text = unit.meta_path.read_text()

    try:
        context = evaluation_context(unit, target, meta_text, body.get("words_yaml"))
    except Exception as e:
        return jsonify({"ok": False, "error": one_line(e)})

    results = []
    for fragment in fragments:
        try:
            results.append({"ok": True, "text": evaluate_fragment(fragment, context, unit.path)})
        except Exception as e:
            results.append({"ok": False, "error": one_line(e)})
    return jsonify({"ok": True, "results": results})


def one_line(e):
    """
    An exception as the one line a tooltip has room for: its first, and what kind it was.

    The type matters -- `DerivedQuantityError` names the entry in its message and
    `MissingVariablesError` names the tag, but a bare `KeyError: 'magnitude'` says nothing at all
    without it.
    """
    # The renderer colours its own messages, and an escape sequence in a tooltip is a mojibake.
    first = ANSI_RE.sub("", str(e)).strip().split("\n")[0].strip()
    return f"{type(e).__name__}: {first}" if first else type(e).__name__


@app.post("/api/save")
def api_save():
    body = request.get_json()
    unit = unit_from_body(body)
    with BUILD_LOCK:
        write_files(unit, body.get("files") or {})
    return jsonify({"ok": True})


#: The keys the grid edits, and where a *new* one goes in a meta that has not got it. The anchors
#: follow the order the corpus already writes -- `authors:` then `tags:` then the content keys --
#: so a problem gaining a `difficulty:` gains it where a reader looks for it rather than at the
#: top of the file above the credits.
#:
#: It is an allowlist because this route is the grid's cell writer and nothing else. The whole
#: file stays editable through `/api/save`, which is where a change to an `eq:` entry belongs;
#: what an allowlist buys is that a mistyped path is refused by name here instead of reaching
#: `metaedit` as a plausible-looking key nobody meant.
GRID_KEYS = {
    ("tags",): ("authors",),
    ("authors", "idea"): (),
    ("authors", "problem"): (),
    ("authors", "solution"): (),
    ("difficulty",): ("authors", "tags"),
    ("similar",): ("authors", "tags", "difficulty"),
    ("requires",): ("authors", "tags", "difficulty", "similar"),
}


@app.post("/api/meta/<module>/<path:unit>")
def api_meta(module, unit):
    """
    Set **one key** of a unit's `meta.yaml`, textually, and say what it now holds.

    This is what makes the audit grid editable, and it is a separate route from `/api/save`
    because the two write for different reasons. A save flushes the buffers the editor has on
    screen, so it owns the whole file; this one is given a key and a value by a page that has
    never read the file, and has to leave every other byte of it exactly as it found it --
    including the comments, which 748 of the 1374 problem metas carry and several of which hold
    the argument for what they say. `core.metaedit` is the line edit, with a parse either side
    as the proof that nothing else moved.

    **Validated before it is written, by the module's own schema.** `cli.context_cls(...)` is
    the same class the renderer builds and `/api/evaluate` already borrows, so a tag outside
    `VALID_TAGS` or a non-integer difficulty is refused here with the schema's own message
    rather than discovered at the next build. The order is assign, validate, write: a refusal
    leaves the file untouched.
    """
    body = request.get_json()
    resolved = Unit(module, unit, body.get("lang"))
    key = tuple(body.get("path") or ())
    if key not in GRID_KEYS:
        raise BadRequest(f"{'.'.join(key) or '(empty)'} is not a key this route edits; "
                         f"the whole file is editable through /api/save.")
    if "value" not in body:
        raise BadRequest("`value` is required -- pass null to remove the key.")
    if not resolved.meta_path.is_file():
        raise BadRequest(f"{resolved.name} has no meta.yaml yet.")

    with BUILD_LOCK:
        text = resolved.meta_path.read_text()
        try:
            edited = metaedit.assign(text, key, body["value"], after=GRID_KEYS[key])
        except metaedit.MetaEditError as e:
            return jsonify({"ok": False, "error": str(e)})
        invalid, validated = meta_refusal(resolved, edited)
        if invalid is not None:
            return jsonify({"ok": False, "error": invalid})
        if edited != text:
            write_through(resolved.meta_path, edited)

    # Deliberately not the new file. The page sent the value and knows what it sent, and a meta
    # is up to five kilobytes of `eq:` -- answering with all of it on every cell would make the
    # response bigger than the whole table it is editing.
    return jsonify({"ok": True, "changed": edited != text, "validated": validated})


def meta_refusal(unit, text):
    """
    Why the module's schema refuses this meta, and whether a schema was consulted at all.

    A module with no standalone renderer has no schema to ask, and that is reported rather than
    treated as a pass: the structural gate -- `metaedit`'s parse either side of the line edit --
    still holds, so what is written is a well-formed document with one key changed, but nothing
    has checked that a tag is in the vocabulary. The response carries the flag so the page can
    say which of the two it got.
    """
    try:
        cli = module_cli(unit.module)
    except BadRequest:
        return None, False
    try:
        meta = cli.context_cls(str(unit.meta_path), unit.meta_path, text=text)
        meta.add(id=unit.meta_path.parent.name)
        # `Context.validate` pprints the data *and* the whole schema to stdout before raising,
        # under a `[FATAL]`. That is right for a build, where the exception ends the run and the
        # dump is all anybody gets; here the refusal is a routine answer to a mistyped cell and
        # travels back as the response, so the console copy is noise -- fifty lines of schema per
        # keystroke, saying `FATAL` about something nothing has failed at.
        with contextlib.redirect_stdout(io.StringIO()):
            meta.validate()
    except Exception as e:
        return schema_complaint(e), True
    return None, True


def schema_complaint(e):
    """
    The one line of a validation failure worth showing in a cell.

    `schema` builds its message outside in -- `Key 'tags' error:` first and the value that
    actually offended last -- so the first line, which is what `one_line` takes and what every
    other route here wants, is the one line that says nothing. `valid_tag('bounce') should
    evaluate to True` is jargon and it names `bounce`, which is the whole question.
    """
    autos = [line for line in (getattr(e, "autos", None) or []) if line]
    return elide(autos[-1], 200) if autos else one_line(e)


@app.post("/api/render")
def api_render():
    body = request.get_json()
    unit = unit_from_body(body)
    target = body.get("target")
    unit.source_path(target)        # validates
    if unit.is_aux(target) and Path(target).suffix not in RENDERABLE_AUX_EXTENSIONS:
        raise BadRequest(f"{target} is copied verbatim, not rendered -- nothing to preview.")

    with BUILD_LOCK:
        write_files(unit, body.get("files") or {})
        build_target = unit.render_target(target)
        response = build(unit, build_target)
        # The path as well as the text, for the reason `/api/html` returns `html_target`: when
        # the build succeeds and the file is not there, only the path tells you whether the edge
        # wrote somewhere else or did not write at all.
        response["render_target"] = build_target
        response["rendered_md"] = (
            read_if_exists(unit.render_path(target)) if response["ok"] else None
        )
    return jsonify(response)


@app.post("/api/tex")
def api_tex():
    """
    The TeX pandoc produces for one file.

    Its build target takes the rendered Markdown as its prerequisite, so asking for TeX
    exercises the Markdown stage in the same call -- and `build()` keeps the
    `missing_meta_result` answer for a unit that has no meta.yaml yet.
    """
    body = request.get_json()
    unit = unit_from_body(body)
    target = body.get("target")
    unit.source_path(target)        # validates
    build_target = unit.tex_target(target)

    with BUILD_LOCK:
        write_files(unit, body.get("files") or {})
        if build_target is None:
            response = refusal(
                "(none)", "no TeX for this file",
                f"{target} is not converted to TeX -- an auxiliary file becomes a figure, "
                f"and {unit.module.label} may declare no TeX rule.\n")
        elif not capabilities.tier(REPO_ROOT, "tex").ok:
            response = tier_refusal("tex", build_target)
        else:
            response = build(unit, build_target)
        response["tex"] = (
            read_if_exists(unit.tex_path(target)) if response["ok"] else None
        )
    return jsonify(response)


@app.post("/api/html")
def api_html():
    """
    The HTML fragment pandoc produces for one file -- what the web gets.

    Worth having beside the TeX tab rather than folded into it: the two writers disagree, and
    where they disagree the web is the half nobody looks at. Maths is the obvious case -- the TeX
    goes to xelatex while the HTML carries `\\(…\\)` for a browser to typeset -- and a list or a
    table that pandoc renders differently shows up here and nowhere else.

    Like the TeX target it takes the rendered Markdown as its prerequisite, so one call exercises
    the Jinja stage too. It needs no `tex` tier: pandoc alone is enough, which is the whole point
    of the fragment and is why a machine with no TeX stack can still check the web output.
    """
    body = request.get_json()
    unit = unit_from_body(body)
    target = body.get("target")
    unit.source_path(target)        # validates
    build_target = unit.html_target(target)

    with BUILD_LOCK:
        write_files(unit, body.get("files") or {})
        if build_target is None:
            response = refusal(
                "(none)", "no HTML for this file",
                f"{target} is not converted to HTML -- an auxiliary file becomes a figure, "
                f"and {unit.module.label} may declare no render rule.\n")
        elif not capabilities.tier(REPO_ROOT, "markdown").ok:
            response = tier_refusal("markdown", build_target)
        else:
            response = build(unit, build_target)
        response["html"] = (
            read_if_exists(unit.html_path(target)) if response["ok"] else None
        )
        # Where the fragment lives, and where its pictures do -- which for Náboj is not the
        # same directory, since a fragment sits inside the language and a drawing beside the
        # problem. Named here rather than reconstructed in the front end, which would be a
        # second copy of two path rules.
        response["html_target"] = build_target
        response["html_base"] = unit.pictures_dir()
    return jsonify(response)


@app.post("/api/compile")
def api_compile():
    """Write every buffer, then build whichever document previews this unit."""
    body = request.get_json()
    unit = unit_from_body(body)
    build_target = unit.preview_target()

    with BUILD_LOCK:
        write_files(unit, body.get("files") or {})

        if build_target is not None and not capabilities.tier(REPO_ROOT, "pdf").ok:
            response = tier_refusal("pdf", build_target)
        elif build_target is None:
            response = refusal(
                "(none)", "no preview for this module",
                f"{unit.module.label} declares no preview document in "
                f"modules/{unit.module.name}/editor.yaml, so there is nothing to compile.\n",
            )
        else:
            # A whole handout or round takes longer than a single problem.
            response = build(unit, build_target, timeout=600)
            built = REPO_ROOT / build_target
            if response["ok"] and built.is_file():
                cached = unit.cached_pdf()
                cached.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(built, cached)

        response["has_pdf"] = unit.cached_pdf().is_file()
    return jsonify(response)


@app.get("/api/pdf/<module>/<path:unit>")
def api_pdf(module, unit):
    resolved = Unit(module, unit, request.args.get("lang"))
    cached = resolved.cached_pdf()
    if not cached.is_file():
        raise BadRequest("Nothing compiled yet for this unit.")
    response = send_file(cached, mimetype="application/pdf")
    response.headers["Cache-Control"] = "no-store"
    return response


# --- style checker ----------------------------------------------------------

VIOLATION_RE = re.compile(r"^File (?P<file>.+) line (?P<line>\d+): (?P<message>.+)$")


def parse_mdcheck_output(stdout):
    lines = stdout.splitlines()
    violations = []
    i = 0
    while i < len(lines):
        m = VIOLATION_RE.match(lines[i])
        if m and i + 2 < len(lines):
            marker = lines[i + 2]
            column = marker.index("^") if "^" in marker else None
            violations.append({
                "line": int(m.group("line")),
                "column": column,
                "message": m.group("message"),
                "source_line": lines[i + 1],
            })
            i += 3
        else:
            i += 1
    return violations


@app.get("/api/build/<path:relative>")
def api_build(relative):
    """
    One file out of `build/`, so the HTML pane's pictures resolve.

    The twin of `api_output` below, and it is needed because a fragment is an intermediate: it
    lives in `build/` beside the drawings it names, where a page lives in `output/` with its
    pictures copied in. Serving it the same way keeps the pane honest -- a picture that does
    not resolve here has not been built, and the pane should show that rather than hide it.

    Path-checked rather than trusted, exactly as `api_output` is.
    """
    root = (REPO_ROOT / "build").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise BadRequest(f"No such build file: {relative}")
    return send_file(path)


@app.get("/api/output/<path:relative>")
def api_output(relative):
    """
    One file out of `output/`, so the HTML pane's pictures resolve.

    The fragment references them relatively -- `<img src="x.svg">`, a sibling -- so the iframe is
    given a `<base>` under this route and the browser asks for them the way the web would. That
    is the point: a picture that does not resolve here does not resolve on the web either, and
    the pane should show that rather than hide it.

    Path-checked rather than trusted, the way `aux_path` is: resolved, and required to stay
    inside `output/`.
    """
    root = (REPO_ROOT / "output").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise BadRequest(f"No such output file: {relative}")
    return send_file(path)


@app.get("/api/font/<path:relative>")
def api_font(relative):
    r"""
    One font file out of `assets/fonts/`, so the HTML pane can set its text in Minion.

    The booklet's own face, from the directory `core/latex/fonts.tex` points `\setmainfont` at --
    the preview is for judging a page, and a page set in the browser's default serif is a
    different page. Path-checked the way `api_output` is.
    """
    root = (REPO_ROOT / "assets" / "fonts").resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise BadRequest(f"No such font: {relative}")
    # The pane's document is sandboxed *without* `allow-same-origin`, so it sits on an opaque
    # origin -- and `@font-face` is always a CORS fetch. The request therefore arrives with
    # `Origin: null` and, with no header to allow it, the face is rejected. That failure is
    # silent in every direction: no console error the pane can show, no missing glyphs, just
    # Georgia instead of Minion. It is also exactly the difference the pane exists to show --
    # Minion is the narrower face, so every line breaks somewhere else. Measured on one
    # solution: 774 px of column in the fallback against 693 in Minion.
    #
    # `max_age` because these files never change and the pane asks for four of them on every
    # preview; the default `no-cache` revalidated all four each time.
    response = send_file(path, max_age=86400)
    response.headers["Access-Control-Allow-Origin"] = "*"
    return response


@app.post("/api/lint")
def api_lint():
    body = request.get_json()
    unit = unit_from_body(body)
    target = body.get("target")
    unit.source_path(target)        # validates
    if unit.is_aux(target):
        raise BadRequest("The style checker only reads Markdown.")

    render_path = unit.render_path(target)
    if not render_path.is_file():
        raise BadRequest("Render the file before linting it.")

    with BUILD_LOCK:
        result = subprocess.run(
            ["uv", "run", "python", "-m", "core.mdcheck",
             render_path.relative_to(REPO_ROOT).as_posix(), "-v"],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=60,
        )

    stdout = ANSI_RE.sub("", result.stdout)
    return jsonify({
        "ok": result.returncode == 0,
        "violations": parse_mdcheck_output(stdout),
        "stdout": stdout,
        "stderr": ANSI_RE.sub("", result.stderr),
        "returncode": result.returncode,
    })


# --- audit ------------------------------------------------------------------

def module_files(module):
    """
    What a unit of this module may hold, split the way its build rules split it: translated files
    live inside `<language>/`, shared ones beside the unit. The descriptor mirrors the graph's two
    file families, and `core/tests/test_audit.py` fails if the mirror stops matching.
    """
    translated, shared = [], []
    for kind in module.kinds:
        for name in kind.targets:
            bucket = translated if name in kind.translated else shared
            if f'{name}.md' not in bucket:
                bucket.append(f'{name}.md')
    return translated, shared


def run_scope_audit(module, scope, units):
    """`run_audit` with the module's own file families, which is how every route should call it."""
    translated, shared = module_files(module)
    return run_audit(module.root, module.name, scope, units,
                     translated_files=translated, shared_files=shared)


def scope_units(module_name, scope):
    """The units in a scope, or a 400 if there is no such scope or it is not audited."""
    module = MODULES.get(module_name)
    if module is None:
        raise BadRequest(f"Unknown module: {module_name!r}")
    if not module.audit:
        # The checks are Náboj's conventions; running them over a module that does not share them
        # reports the difference as a defect. `audit: true` in the module's editor.yaml opts in.
        raise BadRequest(f"{module.label} is not audited")
    units = discover_scopes(module).get(scope)
    if units is None:
        raise BadRequest(f"No such {module.label} scope: {scope!r}")
    return module, units


def finding_json(f):
    return {"check": f.check, "severity": f.severity, "message": f.message,
            "unit": f.unit, "problem": f.unit_name, "where": f.where, "line": f.line}


def stats_json(stats):
    return {
        "problems": stats.problems,
        "metas_present": stats.metas_present,
        "authors": [{"name": name, **dict(roles), "total": sum(roles.values())}
                    for name, roles in stats.people],
        "authors_missing": stats.authors_missing,
        "tags": stats.tags.most_common(),
        "untagged": stats.untagged,
        "languages": {lang: dict(counts) for lang, counts in sorted(stats.languages.items())},
        "language_list": stats.language_list,
        "language_names": {lang: language_name(lang) for lang in stats.language_list},
        "file_kinds": stats.file_kinds,
        "shared": dict(stats.shared),
        "shared_kinds": stats.shared_kinds,
        "templating": dict(stats.templating),
    }


@app.get("/api/audit/vocabulary/<module>")
def api_audit_vocabulary(module):
    """
    What a grid cell may be filled *with*: the tag vocabulary, and the people already credited.

    Both exist to stop the same mistake, which is inventing a value that is nearly one that
    exists. A tag outside the vocabulary is refused by the schema, so offering the list turns a
    rejected save into a pick; a **name** is refused by nothing at all, and the corpus has
    already had three spellings of one person proposed in an afternoon. So the names come with
    their counts and the page orders by them: `Kvík` at 149 is the spelling, `Kvik` at 1 is a
    typo, and nothing but the two numbers side by side says so.

    It is a module-wide pass and reads every meta the module has -- about 1374 for Náboj, a
    fraction of a second, once per page load. Scoping it to the open volume would defeat it:
    the spelling to match is whatever the *other* volumes use.
    """
    resolved = MODULES.get(module)
    if resolved is None:
        raise BadRequest(f"Unknown module: {module!r}")

    people = collections.Counter()
    metas = 0
    for unit in discover_units(resolved):
        meta_path = resolved.root / unit / "meta.yaml"
        if not meta_path.is_file():
            continue
        try:
            data = yaml.safe_load(meta_path.read_text()) or {}
        except yaml.YAMLError:
            continue
        metas += 1
        authors = data.get("authors")
        if isinstance(authors, dict):
            for named in authors.values():
                if isinstance(named, list):
                    people.update(name for name in named if isinstance(name, str))

    try:
        vocabulary = dict(getattr(module_cli(resolved).context_cls, "tag_vocabulary", {}) or {})
    except BadRequest:
        vocabulary = {}

    return jsonify({
        "module": module,
        "metas": metas,
        # tag -> what it means, which is worth carrying: `oscillation` against `pendulum` and
        # `electricity` against `circuit` are umbrella-and-narrower pairs, and the gloss is the
        # only thing that says which is which at the moment somebody is choosing one.
        "tags": vocabulary,
        "people": [{"name": name, "n": n} for name, n in people.most_common()],
    })


@app.get("/audit")
def audit_index():
    return render_template("audit.html", assets=asset_version())


@app.get("/api/audit/checks")
def api_audit_checks():
    """The registry, so the page can label and group findings without hard-coding any of it."""
    return jsonify({
        "severities": list(SEVERITIES),
        "states": list(STATES),
        "checks": [{"id": c.id, "severity": c.severity, "title": c.title,
                    "modules": list(c.modules)} for c in REGISTRY.values()],
    })


@app.get("/api/audit/overview")
def api_audit_overview():
    """
    One row per scope across every module. Recomputed on every request: a source-only pass over the
    whole repository is about a second, so there is nothing to cache and nothing to invalidate.
    """
    rows = []
    for module in audited_modules(MODULES):
        for scope, units in sorted(discover_scopes(module).items()):
            report = run_scope_audit(module, scope, units)
            rows.append({
                "module": module.name,
                "module_label": module.label,
                "scope": scope,
                "problems": report.stats.problems,
                "metas_present": report.stats.metas_present,
                "authors_missing": report.stats.authors_missing,
                "authors": len(report.stats.authors),
                "tags": len(report.stats.tags),
                "untagged": report.stats.untagged,
                "languages": report.stats.language_list,
                "severity": report.by_severity(),
                "checks": report.by_check(),
                "status": report.status_summary(),
                "cached_build": build_cache_summary(module.name, scope),
            })
    return jsonify(rows)


@app.get("/api/audit/scope/<module>/<path:scope>")
def api_audit_scope(module, scope):
    resolved, units = scope_units(module, scope)
    report = run_scope_audit(resolved, scope, units)
    return jsonify({
        "module": module,
        "module_label": resolved.label,
        "scope": scope,
        "scope_depth": scope_depth(resolved),
        "units": [
            {
                "unit": unit.path,
                "problem": unit.name,
                # position in the volume meta's `problems:` list; None when it does not name the
                # problem, which means the build never reaches it
                "order": unit.order,
                "languages": unit.languages,
                "has_meta": unit.meta_raw is not None,
                "tags": (unit.meta or {}).get("tags") or [],
                "authors": (unit.meta or {}).get("authors")
                           if isinstance((unit.meta or {}).get("authors"), dict) else None,
                # Editorial metadata the grid writes back. `difficulty` is 1 of 1374 today and
                # is what a textbook ordering would need, so the column exists to be filled.
                "difficulty": (unit.meta or {}).get("difficulty"),
                "templating": {block: len((unit.meta or {}).get(block) or {})
                               for block in ("values", "derived", "eq")},
                "files": {lang: sorted(files) for lang, files in unit.translated.items()},
                # term -> language -> text, assembled back out of the per-language `words.yaml`
                # files. This is the one thing splitting the old `words:` block cost, and the
                # reason to rebuild it: `21/pool-jump` named one subscript in two languages and
                # another in the other two while the shared equation printed the first, and the
                # mismatch is visible on a line and invisible across four files.
                "words": words.invert(unit.words),
                "word_errors": unit.word_errors,
                "shared": sorted(unit.shared),
                # per shared file, what state it is in -- these have no verdict, see status.py
                "shared_state": shared_file_states(unit, report.sources.shared_files),
                # "how far along is this", one verdict per kind -- see `core/audit/status.py`
                "status": {kind: {"state": s.state, "summary": s.summary, "detail": s.detail}
                           for kind, s in report.statuses.get(unit.path, {}).items()},
            }
            for unit in report.sources.unit_list
        ],
        "status_summary": report.status_summary(),
        "states": list(STATES),
        # what a unit may hold, from the module's build rules by way of its descriptor, narrowed to
        # what this volume actually has -- a column per file, per language for the translated ones
        "translated_files": list(report.sources.present_translated()),
        "shared_files": list(report.sources.present_shared()),
        "required_files": list(TRANSLATED),
        "translation_states": list(TRANSLATION_STATES),
        "findings": [finding_json(f) for f in report.findings],
        "stats": stats_json(report.stats),
        "build": read_build_cache(module, scope),
        "macros": read_macro_cache(),
    })


def read_build_cache(module, scope):
    """The last build-check run for a scope, with whether the sources have moved since."""
    payload = audit_build.read_cache(REPO_ROOT, module, scope)
    if payload is None:
        return None
    resolved = MODULES.get(module)
    if resolved is not None:
        units = discover_scopes(resolved).get(scope) or []
        current = run_scope_audit(resolved, scope, units).sources.fingerprint()
        payload["stale"] = current != payload.get("fingerprint")
    return payload


def read_macro_cache():
    """
    The last macro sweep, with whether anything has moved since.

    Repository-wide rather than per scope: the question is which names TeX knows, and that does
    not vary by volume. The findings it produces are placed per scope by
    `core.audit.checks.macro_undefined`, which reads this same cache.
    """
    payload = audit_macros.read_cache(REPO_ROOT)
    if payload is None:
        return None
    payload["stale"] = bool(audit_macros.is_stale(REPO_ROOT))
    return payload


def build_cache_summary(module, scope):
    """Just enough of the cache for an overview row: how it went and when."""
    payload = audit_build.read_cache(REPO_ROOT, module, scope)
    if payload is None:
        return None
    return {"ok": payload.get("ok"), "total": payload.get("total"),
            "ran_at": payload.get("ran_at")}


@app.post("/api/audit/build/<module>/<path:scope>")
def api_audit_build(module, scope):
    """
    Run the build checks for one scope. Minutes, not milliseconds -- 28 targets for volume 24 --
    so the page asks for this explicitly and the answer is cached.
    """
    pdf = capabilities.tier(REPO_ROOT, "pdf")
    if not pdf.ok:
        return jsonify({"ran": False, "reason": pdf.reason, "install": list(pdf.install)})
    resolved, units = scope_units(module, scope)
    sources = run_scope_audit(resolved, scope, units).sources

    def run(build_target, timeout):
        with BUILD_LOCK:
            result = run_build(build_target, timeout=timeout)
        return {"returncode": result["returncode"],
                "log": (result["stdout"] or "") + (result["stderr"] or "")}

    payload = audit_build.audit_build(REPO_ROOT, resolved.root, module, scope,
                                      fingerprint=sources.fingerprint(), run=run)
    payload["stale"] = False
    return jsonify(payload)


@app.post("/api/audit/macros")
def api_audit_macros():
    """
    Ask TeX which control words in the whole tree nothing defines. One xelatex run, a second or two.

    Not per scope, and not part of the source-only pass: `\\Diff` either exists or it does not, and
    only TeX can say. `core.audit.checks.macro_undefined` turns the answer into findings.
    """
    # The `latex` tier, not `pdf`: the sweep writes its own probe document and hands it straight
    # to xelatex, so pandoc is irrelevant to it.
    latex = capabilities.tier(REPO_ROOT, "latex")
    if not latex.ok:
        # 200, not 4xx: audit.js reads this through `fetchJSON`, which turns any non-2xx into an
        # opaque "HTTP 500" and throws away the reason -- which is the only useful part.
        return jsonify({"ran": False, "reason": latex.reason, "install": list(latex.install)})
    with BUILD_LOCK:
        return jsonify(audit_macros.sweep(REPO_ROOT))


def warn_if_not_loopback(host: str) -> None:
    """
    Say out loud what binding a non-loopback address means here.

    There is no login, no token and no per-user anything: every route acts with the authority of
    whoever started the server, `/api/save` writes into the source tree and `/api/compile` runs
    the build. That is the right design for a single-person tool on its own machine and it is
    not a thing to put on a network by accident.

    It is not always a mistake, which is why this warns rather than refuses. Inside a container
    the *only* address a published port can reach is the container's external one, so
    `dgs-container editor` passes `--host 0.0.0.0` deliberately and pins the publish to the
    host's own loopback with `-p 127.0.0.1:<port>:5000`. That is safe and supported. What this
    catches is the other case -- somebody typing `--host 0.0.0.0` on a workstation, or running
    the image with a port published to the world.
    """
    import ipaddress
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        if host in ('localhost', ''):
            return
    print(f"dgs-editor: serving on {host} -- there is no authentication, so anyone who can reach "
          f"this port can edit the sources and run builds.\n"
          f"            Inside a container that is expected; publish the port to 127.0.0.1 only, "
          f"as `dgs-container editor` does.", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="Local DGS problem source/render editor")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--debug", action="store_true")
    # The reloader is on whether or not `--debug` is, and that is the point: without it the
    # server keeps serving the code it was started with, and every answer it gives is from then.
    # The audit is where this bites, because its answers look current and are not -- a session
    # that fixed `reference-dangling` went on reading **131** findings off the `/audit` page for
    # hours, against **0** when the same check was run in-process. A stale finding is worse than
    # no finding: somebody goes and looks for a defect that is not there.
    #
    # Separate from `--debug`, which also turns on Werkzeug's interactive debugger -- a console
    # on the machine, and not something to switch on by accident just to pick up an edit.
    parser.add_argument("--no-reload", action="store_true",
                        help="do not restart when the source changes (the server then serves "
                             "the code it was started with, including in /audit)")
    args = parser.parse_args()
    warn_if_not_loopback(args.host)
    app.run(host=args.host, port=args.port, debug=args.debug,
            use_reloader=not args.no_reload)


if __name__ == "__main__":
    main()
