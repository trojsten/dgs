/**
 * The audit page: every volume at a glance, then one volume in detail.
 *
 * No framework and no build step, like `app.js` beside it. The overview is recomputed server-side
 * on every request because a source-only pass over the whole repository costs about a second, so
 * there is nothing here that caches or invalidates.
 */
//: Mirrored from `core/audit/model.py` and `core/audit/status.py`. The server sends these too, and
//: they win when it does -- but hard-coding the defaults means a page served by an older process
//: still renders instead of throwing on the first row it draws.
const DEFAULT_SEVERITIES = ["error", "warning", "info"];
const DEFAULT_STATES = ["broken", "missing", "partial", "ok", "none"];

const state = {
  checks: {},          // id -> {severity, title}
  severities: DEFAULT_SEVERITIES,
  states: DEFAULT_STATES,   // status states, worst first
  overview: [],
  scope: null,         // {module, scope} currently open
  detail: null,        // the last /api/audit/scope response
  caps: null,          // what this machine can do, from /api/capabilities
  hideInfo: true,
  //: 'meta' follows the volume meta's `problems:` list -- the running order, easiest first, and
  //: what the builder iterates. 'alpha' is for finding one problem by name.
  order: "meta",
};

const el = (id) => document.getElementById(id);

async function fetchJSON(url, opts) {
  const res = await fetch(url, opts);
  const body = await res.json();
  if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
  return body;
}

function setStatus(text, cls) {
  const s = el("status");
  s.textContent = text;
  s.className = cls || "";
}

function node(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/* A `th` whose label is an abbreviation, carrying its expansion. The <abbr> holds the title rather
   than the cell, so the dotted underline marks exactly the word that needs explaining. */
function headCell(cls, label, help) {
  const th = node("th", cls);
  if (help) {
    const a = node("abbr", "", label);
    a.title = help;
    th.appendChild(a);
  } else {
    th.textContent = label;
  }
  return th;
}

/** A cell whose value is only worth showing when it is not zero. */
function count(value, cls) {
  const td = node("td", `num ${cls ?? ""}`);
  td.textContent = value ? String(value) : "";
  return td;
}

function ago(seconds) {
  if (!seconds) return "";
  const delta = Date.now() / 1000 - seconds;
  if (delta < 90) return "just now";
  if (delta < 3600) return `${Math.round(delta / 60)} min ago`;
  if (delta < 86400) return `${Math.round(delta / 3600)} h ago`;
  return `${Math.round(delta / 86400)} d ago`;
}

// --- overview ---------------------------------------------------------------

/**
 * The four things that take a volume from converted-on-paper to finished. Named here in the order
 * they are worth reading, with a short column head: the verdict is in the colour and the tooltip.
 */
//: kind, the abbreviation shown in a narrow column, and what that column actually asks.
const STATUS_KINDS = [
  ["translations", "trans",
   "Does every language this volume uses have each file, non-empty \u2014 or a deliberate symlink "
   + "to another language?"],
  ["equations", "eq",
   "Does each display equation live once in meta.yaml's `eq:` and get referenced, instead of being "
   + "written out again in every language?"],
  ["pictures", "pics",
   "Does every figure the Markdown references exist, and is every picture file present actually "
   + "referenced?"],
  ["values", "vals",
   "Do the numbers live in meta.yaml's `values:` and reach the prose through (\u00a7 \u2026 \u00a7), "
   + "rather than being typed into the sentence?"],
];

const SEVERITY_HELP = {
  error: "Something is wrong and will bite: a build failure, a dangling reference, a unit siunitx "
       + "will refuse.",
  warning: "A convention broken, or a difference between languages worth a look.",
  info: "Recorded, not a complaint \u2014 a deliberate symlink, say. Hidden by default.",
};

const BUILD_HELP = "Targets that compiled the last time build checks were run here, and how long "
                 + "ago that was. Blank means never run.";

/* One mark per translated file. The letter says which file, the colour and shape say what state
   it is in, so a nine-language row still fits and still reads. `symlink` is not a fault: an
   unwritten translation mirrors its master rather than keeping a stale copy. */
const TRANSLATION_MARK = {
  ok: { glyph: "\u2713", cls: "tr-ok", word: "written" },
  symlink: { glyph: "\u2192", cls: "tr-symlink", word: "mirrors another language" },
  empty: { glyph: "\u2205", cls: "tr-empty", word: "file exists but is empty" },
  missing: { glyph: "\u00b7", cls: "tr-missing", word: "no such file" },
  nodir: { glyph: "\u2014", cls: "tr-missing", word: "no directory for this language" },
};

const TRANSLATION_LEGEND =
  "\u2713 written \u00b7 \u2192en mirrors that language \u00b7 \u2205 exists but empty "
  + "\u00b7 \u00b7 absent \u00b7 \u2014 no directory for this language";

/* Column heads, two or three characters wide because there are up to four of them per language.
   `problem.md` is P and `solution.md` is S; anything else takes an initial per hyphenated part, so
   `answer-extra.md` is `ae` and `answer-interval.md` is `ai` -- distinct from each other and from
   the capitals, which a bare first letter would not be. */
function fileMark(name, required) {
  const stem = name.replace(/\.md$/, "");
  if (required) return stem.charAt(0).toUpperCase();
  return stem.split("-").map((part) => part.charAt(0)).join("").toLowerCase();
}

/* The shared family has three columns and no repetition, so it can afford words: `answer.md`,
   `answer-also.md` and `answer-interval.md` read as `answer`, `also`, `interval`. `a aa ai` was
   shorter and told nobody anything. */
function sharedMark(name) {
  const stem = name.replace(/\.md$/, "");
  return stem.includes("-") ? stem.slice(stem.indexOf("-") + 1) : stem;
}

function fileState(entry, fallback) {
  const state = entry?.state ?? fallback;
  const mark = TRANSLATION_MARK[state] ?? TRANSLATION_MARK.missing;
  const td = node("td", `filestate ${mark.cls}`, mark.glyph);
  // which language a mirror points at, in the cell rather than only in the tooltip: "→en" answers
  // the question the arrow raises, and a hover per cell is a poor way to read a column
  if (state === "symlink" && entry?.language) {
    td.appendChild(node("span", "trans-target", entry.language));
  }
  td.title = entry?.note || mark.word;
  return td;
}

/* The problem meta's `authors` mapping, in its own order. One column each rather than one column
   of everybody: the three roles are separately unrecorded, and a problem crediting an idea but no
   solution is a different state from one crediting nobody. `?` is a real value here -- it means
   "not classified" -- so it is shown, not swallowed. */
const AUTHOR_ROLES = [
  ["idea", "authors.idea \u2014 who thought of the problem."],
  ["problem", "authors.problem \u2014 who wrote the statement."],
  ["solution", "authors.solution \u2014 who wrote the solution."],
];

const MARK_LEGEND = "\u2713 ok \u00b7 \u25d1 partial \u00b7 \u2717 missing or broken "
                  + "\u00b7 \u00b7 nothing to do";

/** A short mark per state -- the colour carries the meaning, this keeps it legible without it. */
const STATE_MARK = {
  ok: "\u2713",        // check
  partial: "\u25d1",   // half-filled circle
  missing: "\u2717",   // cross
  broken: "\u2717",
  none: "\u00b7",      // middle dot: nothing to do, not a complaint
};

function statusCell(status) {
  const td = node("td", "num status");
  if (!status) return td;
  td.classList.add(`state-${status.state}`);
  td.textContent = STATE_MARK[status.state] ?? "?";
  td.title = `${status.state}: ${status.summary}`;
  return td;
}

//: label, cell class, how to read the value out of a row, and what the column means.
const OVERVIEW_COLUMNS = [
  ["volume", "", (r) => r.module_label + " " + r.scope,
   "The competition and volume. Click the row to open it."],
  ["problems", "num", (r) => r.problems,
   "Problem directories found under this volume."],
  ["metas", "num", (r) => r.metas_present === r.problems ? "" : `${r.metas_present}/${r.problems}`,
   "Problems with a meta.yaml, shown only when some have none."],
  ["no author", "num", (r) => r.authors_missing,
   "Problems that have an `authors:` block but name nobody in it. An unrecorded author stays "
   + "empty on purpose \u2014 this counts how many are still waiting."],
  ["people", "num", (r) => r.authors,
   "Distinct people credited, across idea, problem and solution. `?` is not counted: it means "
   + "\u201cnot classified\u201d, not a person."],
  ["tags", "num", (r) => r.tags,
   "Distinct tags used in this volume."],
  ["untagged", "num", (r) => r.untagged,
   "Problems carrying no tags at all."],
  ["languages", "num", (r) => r.languages.length,
   "Language directories present anywhere in this volume."],
];

function renderOverview() {
  const table = el("overview-table");
  table.innerHTML = "";

  const head = table.insertRow();
  for (const [label, cls, , help] of OVERVIEW_COLUMNS) head.appendChild(headCell(cls, label, help));
  for (const severity of state.severities) {
    if (severity === "info" && state.hideInfo) continue;
    head.appendChild(headCell(`num sev-${severity}`, severity, SEVERITY_HELP[severity]));
  }
  head.appendChild(headCell(
    "status-strip", "progress",
    "Four verdicts per volume, worst problem wins: "
    + STATUS_KINDS.map(([, label]) => label).join(", ") + ". " + MARK_LEGEND + "."));
  head.appendChild(headCell("", "build", BUILD_HELP));

  for (const row of state.overview) {
    try {
      overviewRow(table, row);
    } catch (e) {
      // A row that cannot be drawn is worth one broken row, not an empty page with no explanation
      console.error("audit: could not draw", row.module, row.scope, e);
      const tr = table.insertRow();
      const td = node("td", "sev-error", `${row.module}/${row.scope}: ${e.message}`);
      td.colSpan = 12;
      tr.appendChild(td);
    }
  }
}

function overviewRow(table, row) {
  {
    const tr = table.insertRow();
    tr.className = "clickable";
    if (state.scope && state.scope.module === row.module && state.scope.scope === row.scope) {
      tr.classList.add("selected");
    }
    tr.addEventListener("click", () => openScope(row.module, row.scope));

    for (const [, cls, get] of OVERVIEW_COLUMNS) {
      const value = get(row);
      tr.appendChild(node("td", cls, value === 0 ? "" : String(value)));
    }
    for (const severity of state.severities) {
      if (severity === "info" && state.hideInfo) continue;
      tr.appendChild(count(row.severity[severity], `sev-${severity}`));
    }

    // Four marks, one per kind, coloured by the worst problem in the volume: the same verdicts the
    // detail table shows per problem, collapsed to something readable in a list of 38.
    const strip = node("td", "status-strip");
    for (const [kind, label] of STATUS_KINDS) {
      const summary = row.status?.[kind];
      if (!summary) continue;
      const mark = node("span", `state-${summary.worst}`, STATE_MARK[summary.worst] ?? "?");
      const counts = state.states
        .filter((s) => summary.counts[s])
        .map((s) => `${summary.counts[s]} ${s}`)
        .join(", ");
      mark.title = `${kind}: ${counts}`;
      strip.appendChild(mark);
    }
    tr.appendChild(strip);

    const build = row.cached_build;
    const cell = node("td", "build-cell");
    if (build) {
      const ok = build.ok === build.total;
      cell.appendChild(node("span", ok ? "pill ok" : "pill bad",
                            `${build.ok}/${build.total}`));
      cell.appendChild(node("span", "hint", " " + ago(build.ran_at)));
    }
    tr.appendChild(cell);
  }
}


// --- one volume -------------------------------------------------------------

async function openScope(module, scope) {
  // Leaving the volume would take the open cells with it, and they hold the only copy of what
  // was typed. Nothing is written and nothing is dropped: the page says so and stays put.
  if (MetaGrid.unsaved.size && !(state.scope?.module === module && state.scope?.scope === scope)) {
    setStatus(`${unsavedWord(MetaGrid.unsaved.size)} in ${state.scope.scope} \u2014 `
              + "save or discard before leaving the volume", "error");
    const hash = `#${state.scope.module}/${state.scope.scope}`;
    if (location.hash !== hash) history.replaceState(null, "", hash);
    return;
  }
  state.scope = { module, scope };
  // so the page can be linked to and survives a reload
  const hash = `#${module}/${scope}`;
  if (location.hash !== hash) history.replaceState(null, "", hash);
  el("detail-title").textContent = `${module} / ${scope}`;
  el("build-btn").disabled = el("build-btn").dataset.unavailable === "1";
  el("detail-body").innerHTML = "";
  el("detail-body").appendChild(node("p", "placeholder", "Reading…"));
  renderOverview();
  try {
    // The vocabulary is a module-wide pass and the scope is one volume, so they go together
    // rather than in series -- and the vocabulary is the slower of the two.
    const [detail] = await Promise.all([
      fetchJSON(`/api/audit/scope/${module}/${scope}`),
      MetaGrid.vocabulary.module === module ? Promise.resolve() : MetaGrid.load(module),
    ]);
    state.detail = detail;
    renderDetail();
    setStatus("");
  } catch (e) {
    console.error(e);
    setStatus(`${module}/${scope}: ${e.message}`, "error");
    el("detail-body").innerHTML = "";
    el("detail-body").appendChild(node("p", "placeholder sev-error", e.message));
  }
}

function visibleFindings() {
  return (state.detail.findings ?? [])
    .filter((f) => !(state.hideInfo && f.severity === "info"));
}

/**
 * Redrawing the table takes every open cell down with it, so it is a *close* and obeys the same
 * rule as every other close: it waits. The redraw is remembered rather than dropped, and runs
 * by itself the moment the last cell settles -- which is also why it waits on a request in
 * flight and not only on unsaved text, since a row rebuilt mid-save would show the old value
 * and then never hear the answer.
 */
let pendingRedraw = false;

function renderDetail() {
  if (!MetaGrid.settled()) {
    pendingRedraw = true;
    if (MetaGrid.unsaved.size) {
      setStatus(`${unsavedWord(MetaGrid.unsaved.size)} \u2014 the table will redraw once `
                + "they are saved or discarded", "error");
    }
    return;
  }
  pendingRedraw = false;
  const body = el("detail-body");
  body.innerHTML = "";
  const d = state.detail;

  renderBuildState(d.build);
  renderMacroState(d.macros);
  body.appendChild(statsPanels(d.stats));
  body.appendChild(problemTable(d));
  body.appendChild(wordTable(d));
  body.appendChild(findingList());
}

/* Every translated word in the scope, one row per term, one column per language.

   A problem's words live one file per language, in `<problem>/<lang>/words.yaml`, which is
   where the prose they belong to lives. What that costs is the single view the old `words:`
   block gave for free, and this is it put back -- `21/pool-jump` wrote the twin's density as
   `\rho_s` in Slovak and Czech and `\rho_t` in English and Hungarian, while the shared `eq:`
   entry all four rendered printed `\rho_s`, so the English booklet introduced one symbol and
   then solved with another. Four values on one line is what makes that visible. */
function wordTable(d) {
  const units = d.units.filter((u) => Object.keys(u.words ?? {}).length
                                      || Object.keys(u.word_errors ?? {}).length);
  const terms = units.reduce((n, u) => n + Object.keys(u.words).length, 0);
  const p = panel("Translated words",
                  units.length
                    ? `${terms} term${terms === 1 ? "" : "s"} in ${units.length} problem`
                      + `${units.length === 1 ? "" : "s"}`
                    : "none in this volume");
  if (!units.length) return p;

  /* The scope's languages, not each problem's: a column that stops halfway down the table reads
     as a gap in the data rather than in the problem, and a language missing a word is exactly
     what this is for. */
  const langs = [...new Set(units.flatMap(
    (u) => Object.values(u.words).flatMap((row) => Object.keys(row))))].sort();

  const table = node("table", "words");
  const head = table.createTHead().insertRow();
  head.appendChild(node("th", "", "problem"));
  head.appendChild(node("th", "", "term"));
  for (const lang of langs) head.appendChild(node("th", "", lang));

  const tbody = table.createTBody();
  for (const unit of units) {
    const names = Object.keys(unit.words);
    names.forEach((term, i) => {
      const row = tbody.insertRow();
      if (i === 0) row.classList.add("first");
      const where = node("td", "unit");
      if (i === 0) {
        const link = node("a", "", unit.problem);
        link.href = `/#${d.module}/${unit.unit}`;
        where.appendChild(link);
      }
      row.appendChild(where);
      row.appendChild(node("td", "term", term));
      for (const lang of langs) {
        const text = unit.words[term][lang];
        /* An em dash rather than an empty cell: a gap has to read as a gap. Whether it is a
           defect is `word-missing`'s call -- a language that never asks for the word does not
           need it, which is `21/troll-science`, translated in four of its six languages. */
        row.appendChild(node("td", text === undefined ? "absent" : "",
                             text === undefined ? "\u2014" : text));
      }
    });
    for (const [lang, problem] of Object.entries(unit.word_errors ?? {})) {
      const row = tbody.insertRow();
      row.appendChild(node("td", "unit", names.length ? "" : unit.problem));
      const cell = node("td", "broken", `${lang}/words.yaml: ${problem}`);
      cell.colSpan = langs.length + 1;
      row.appendChild(cell);
    }
  }
  p.appendChild(table);
  return p;
}

function renderBuildState(build) {
  const span = el("build-state");
  if (!build) { span.textContent = "never built"; span.className = "hint"; return; }
  const ok = build.ok === build.total;
  span.className = build.stale ? "hint warn" : "hint";
  span.textContent = `${build.ok}/${build.total} targets ${ok ? "built" : "built"}`
    + ` · ${ago(build.ran_at)}`
    + (build.stale ? " · sources have changed since" : "");
}

function renderMacroState(macros) {
  const span = el("macro-state");
  if (!macros) { span.textContent = "macros not swept"; span.className = "hint"; return; }
  const n = macros.undefined.length;
  span.className = macros.stale || n ? "hint warn" : "hint";
  span.textContent = `${n} undefined ${n === 1 ? "macro" : "macros"}`
    + ` · ${ago(macros.ran_at)}`
    + (macros.stale ? " · sources have changed since" : "");
}

/** The four statistics panels: authors, tags, languages, templating. */
function statsPanels(stats) {
  const wrap = node("div", "panels");

  const authors = panel("Authors", `${stats.authors.length} people`
    + (stats.authors_missing ? `, ${stats.authors_missing} problems record nobody` : ""));
  if (stats.authors.length) {
    const t = node("table", "grid compact");
    const head = t.insertRow();
    for (const h of ["", "idea", "problem", "solution"]) head.appendChild(node("th", "num", h));
    for (const person of stats.authors) {
      const tr = t.insertRow();
      tr.appendChild(node("td", "", person.name));
      for (const role of ["idea", "problem", "solution"]) {
        tr.appendChild(count(person[role] ?? 0));
      }
    }
    authors.appendChild(t);
  }
  wrap.appendChild(authors);

  const tags = panel("Tags", `${stats.tags.length} distinct`
    + (stats.untagged ? `, ${stats.untagged} untagged` : ""));
  if (stats.tags.length) {
    const most = stats.tags[0][1];
    const list = node("div", "bars");
    for (const [tag, n] of stats.tags) {
      const row = node("div", "bar-row");
      row.appendChild(node("span", "bar-label", tag));
      const track = node("span", "bar-track");
      const fill = node("span", "bar-fill");
      fill.style.width = `${Math.round((n / most) * 100)}%`;
      track.appendChild(fill);
      row.appendChild(track);
      row.appendChild(node("span", "bar-count", String(n)));
      list.appendChild(row);
    }
    tags.appendChild(list);
  }
  wrap.appendChild(tags);

  const langs = panel("Files by language", "");
  if (stats.language_list.length) {
    const t = node("table", "grid compact");
    const head = t.insertRow();
    head.appendChild(node("th", "", ""));
    for (const kind of stats.file_kinds) {
      head.appendChild(node("th", "num", kind.replace(/\.md$/, "")));
    }
    for (const lang of stats.language_list) {
      const tr = t.insertRow();
      tr.appendChild(node("td", "", lang));
      for (const kind of stats.file_kinds) {
        tr.appendChild(count(stats.languages[lang]?.[kind] ?? 0));
      }
    }
    langs.appendChild(t);
  }
  if (Object.keys(stats.shared ?? {}).length) {
    // Files beside the unit rather than in a language directory -- `answer.md` and its variants.
    // Listed apart from the matrix because they belong to no language.
    const shared = node("table", "grid compact");
    const head = shared.insertRow();
    head.appendChild(node("th", "", "shared"));
    head.appendChild(node("th", "num", ""));
    for (const kind of stats.shared_kinds) {
      const tr = shared.insertRow();
      tr.appendChild(node("td", "", kind.replace(/\.md$/, "")));
      tr.appendChild(node("td", "num", String(stats.shared[kind])));
    }
    langs.appendChild(shared);
  }
  wrap.appendChild(langs);

  const progress = panel("Progress", "");
  if (state.detail?.status_summary) {
    const t = node("table", "grid compact");
    const head = t.insertRow();
    head.appendChild(node("th", "", ""));
    for (const s of state.states) head.appendChild(node("th", `num state-${s}`, s));
    for (const [kind] of STATUS_KINDS) {
      const summary = state.detail.status_summary[kind];
      if (!summary) continue;
      const tr = t.insertRow();
      tr.appendChild(node("td", "", kind));
      for (const s of state.states) {
        const cell = count(summary.counts[s] ?? 0, `state-${s}`);
        tr.appendChild(cell);
      }
    }
    progress.appendChild(t);
  }
  wrap.appendChild(progress);

  const tmpl = panel("Templating", "");
  const t = node("table", "grid compact");
  for (const block of ["values", "derived", "eq"]) {
    const tr = t.insertRow();
    tr.appendChild(node("td", "", block));
    tr.appendChild(node("td", "num", String(stats.templating[block] ?? 0)));
    tr.appendChild(node("td", "hint",
                        `${stats.templating[block + "_entries"] ?? 0} entries`));
  }
  tmpl.appendChild(t);
  wrap.appendChild(tmpl);

  return wrap;
}

function panel(title, subtitle, control) {
  const p = node("section", "panel");
  const h = node("div", "panel-head");
  h.appendChild(node("strong", "", title));
  if (subtitle) h.appendChild(node("span", "hint", subtitle));
  if (control) {
    h.appendChild(node("span", "spacer"));
    h.appendChild(control);
  }
  p.appendChild(h);
  return p;
}

/* The order toggle. The volume meta's list is the competition's own running order, so it is the
   default; the alphabet is what you want when you know the name and not the number. */
function orderControl() {
  const wrap = node("span", "order-control");
  wrap.appendChild(node("span", "hint", "order"));
  const select = node("select", "");
  for (const [value, label, help] of [
    ["meta", "as in meta.yaml", "The volume's `problems:` list \u2014 the running order, and what "
                               + "the builder iterates."],
    ["alpha", "alphabetical", "By problem id."],
  ]) {
    const opt = node("option", "", label);
    opt.value = value;
    opt.title = help;
    if (state.order === value) opt.selected = true;
    select.appendChild(opt);
  }
  select.addEventListener("change", () => {
    state.order = select.value;
    renderDetail();
  });
  wrap.appendChild(select);
  return wrap;
}

/* Units come from the server in meta order, with anything the meta omits last. Sorting here rather
   than re-fetching: the order is a view of the same data, not a different question to ask. */
function orderedUnits(d) {
  const units = [...d.units];
  if (state.order === "alpha") units.sort((a, b) => a.problem.localeCompare(b.problem));
  return units;
}

/** The big table: one row per problem. */
/* One header cell spanning a group of file columns, with the group's own name above them. */
function groupHead(label, span, help) {
  const th = headCell("group", label, help);
  th.colSpan = span;
  return th;
}

function spanningHead(cls, label, help) {
  const th = headCell(cls, label, help);
  th.rowSpan = 2;
  return th;
}

/* The header is two rows: a language (or `beside the problem`) spanning its files, and one cell per
   file underneath. Everything else spans both rows. */
function translationHeader(t, d) {
  const files = d.translated_files ?? [];
  const shared = d.shared_files ?? [];
  const top = t.insertRow();
  const sub = t.insertRow();

  top.appendChild(spanningHead("num", "#",
                               "Position in the volume meta's `problems:` list, which is the order "
                               + "the problems are set in. Blank means the list does not name it."));
  top.appendChild(spanningHead("", "id",
                               "The problem's directory name. Click it to open the editor."));
  top.appendChild(spanningHead("tags", "tags",
                               "Tags from the meta, against the vocabulary. Arrows move, typing "
                               + "edits; Enter is the only thing that writes, Escape twice throws "
                               + "the typing away, and anything else leaves the cell open."));
  for (const [role, help] of AUTHOR_ROLES) top.appendChild(spanningHead("author", role, help));
  top.appendChild(spanningHead("num diff", "diff",
                               "`difficulty:` \u2014 an integer, and the metadata a textbook "
                               + "ordering needs. 1 of the 1374 metas carries one. Blank to "
                               + "remove it."));
  for (const [kind, label, help] of STATUS_KINDS) {
    top.appendChild(spanningHead("num status", label, `${kind} \u2014 ${help} ${MARK_LEGEND}.`));
  }

  for (const lang of d.stats.language_list) {
    const name = d.stats.language_names?.[lang] ?? lang;
    top.appendChild(groupHead(lang, files.length,
                              `${name}. One column per file. ${TRANSLATION_LEGEND}.`));
    for (const f of files) {
      sub.appendChild(headCell("filestate", fileMark(f, (d.required_files ?? []).includes(f)),
                               `${lang}/${f}`));
    }
  }
  if (shared.length) {
    top.appendChild(groupHead("common", shared.length,
                              "The non-translatable family -- `targets` minus `translated`: one file per problem, shared by "
                              + "every language, so there is nothing to translate and nothing "
                              + `missing when a problem has none. ${TRANSLATION_LEGEND}.`));
    for (const f of shared) {
      sub.appendChild(headCell("filestate sharedstate", sharedMark(f),
                               `${f} \u2014 one per problem, common to every language.`));
    }
  }

  top.appendChild(spanningHead("", "findings", "What the checks reported for this problem."));
}

/* What this problem has in one language, file by file: which files are written, which are
   empty, which are missing, and which mirror another language. The verdict in the `trans` column
   is the same data collapsed to one mark; these columns are the ones that say why. */
function translationCells(tr, d, unit, lang) {
  const info = unit.status?.translations?.detail?.languages?.[lang];
  for (const name of d.translated_files ?? []) {
    // no `files` at all means the language directory is absent: every cell says so, rather than
    // one dash standing in for four different questions
    const entry = info?.files ? info.files[name] : null;
    const td = fileState(entry, info && !info.files ? "nodir" : "missing");
    td.title = `${lang}/${name} \u2014 ${td.title}`;
    tr.appendChild(td);
  }
}

function sharedCells(tr, d, unit) {
  for (const name of d.shared_files ?? []) {
    const td = fileState(unit.shared_state?.[name], "missing");
    td.className += " sharedstate";
    td.title = `${name} \u2014 ${td.title}`;
    tr.appendChild(td);
  }
}


/**
 * One editable meta cell, or a plain one where there is nothing to edit.
 *
 * The value is written back into `state.detail` on success, so that a re-render -- a sort, a
 * filter, the next build check -- shows what was typed rather than what the last scope fetch
 * said. Refetching the scope after every keystroke would be the alternative and would cost a
 * full source pass per cell.
 */
function metaCell(d, unit, path, options) {
  if (!unit.has_meta) {
    const td = node("td", `${options.className} absent`);
    td.title = "no meta.yaml";
    return td;
  }
  const scalar = options.scalar;
  return editableCell({
    label: `${unit.problem} ${path.join(".")}`,
    className: options.className,
    value: options.value,
    placeholder: options.placeholder,
    separator: options.separator,
    suggestions: options.suggestions,
    render: (v) => (scalar ? (v === null || v === undefined ? "" : String(v))
                           : joinTokens(v, options.separator)),
    parse: (text) => {
      if (!scalar) return splitTokens(text, options.separator);
      if (!text.trim()) return null;        // blank removes the key, which is what absent means
      if (!/^\d+$/.test(text.trim())) throw new Error("a difficulty is a whole number");
      return parseInt(text.trim(), 10);
    },
    save: async (value) => {
      await saveMetaKey(d.module, unit.unit, path, value);
      if (path.length === 1) unit[path[0]] = value;
      else unit[path[0]][path[1]] = value;
    },
  });
}


function problemTable(d) {
  const byUnit = {};
  for (const f of visibleFindings()) {
    if (f.unit) (byUnit[f.unit] ??= []).push(f);
  }

  const section = panel("Problems", `${d.units.length}`, orderControl());
  const t = node("table", "grid files");
  translationHeader(t, d);

  for (const unit of orderedUnits(d)) {
    const tr = t.insertRow();

    // The competition number, and a visible mark when the volume meta does not list the problem at
    // all -- that one is not in the competition, however complete its sources look.
    if (unit.order === null || unit.order === undefined) {
      const nocell = node("td", "num absent", "\u2014");
      nocell.title = "not listed in the volume meta, so it is never built";
      tr.appendChild(nocell);
      tr.classList.add("unlisted");
    } else {
      tr.appendChild(node("td", "num", String(unit.order + 1)));
    }

    const first = node("td", "");
    // the whole point of living in the same app: click through to the problem in the editor
    const link = node("a", "", unit.problem);
    link.href = `/#${d.module}/${unit.unit}`;
    link.title = "open in the editor";
    first.appendChild(link);
    tr.appendChild(first);

    tr.appendChild(metaCell(d, unit, ["tags"], {
      className: "tags", separator: " ", suggestions: MetaGrid.tagSuggestions(),
      value: unit.tags ?? [], placeholder: "no tags",
    }));

    for (const [role] of AUTHOR_ROLES) {
      // A problem with no `authors:` mapping at all is a different thing from one recording
      // nobody, and only the first cannot be edited here -- `/api/meta` will not invent the
      // block, because a meta missing it is missing more than a name.
      if (!unit.authors) {
        const td = node("td", "author absent", unit.has_meta ? "\u2014" : "");
        td.title = unit.has_meta ? "no `authors` mapping in the meta" : "no meta.yaml";
        tr.appendChild(td);
        continue;
      }
      tr.appendChild(metaCell(d, unit, ["authors", role], {
        className: "author", separator: ",", suggestions: MetaGrid.peopleSuggestions(),
        value: unit.authors[role] ?? [],
        placeholder: `authors.${role} is empty \u2014 unrecorded, which is the honest value`,
      }));
    }

    tr.appendChild(metaCell(d, unit, ["difficulty"], {
      className: "num diff", value: unit.difficulty ?? null, scalar: true,
      placeholder: "no difficulty recorded",
    }));

    for (const [kind] of STATUS_KINDS) tr.appendChild(statusCell(unit.status?.[kind]));

    for (const lang of d.stats.language_list) translationCells(tr, d, unit, lang);
    sharedCells(tr, d, unit);

    const cell = node("td", "findings-cell");
    for (const f of byUnit[unit.unit] ?? []) {
      const pill = node("span", `pill sev-${f.severity}`, f.check);
      pill.title = `${f.where ? f.where + " — " : ""}${f.message}`;
      cell.appendChild(pill);
    }
    tr.appendChild(cell);
  }
  section.appendChild(t);
  return section;
}

/** Findings grouped by check, so a whole class can be read at once. */
function findingList() {
  const findings = visibleFindings();
  const grouped = {};
  for (const f of findings) (grouped[f.check] ??= []).push(f);

  const order = Object.keys(grouped).sort((a, b) => {
    const sa = state.severities.indexOf(state.checks[a]?.severity ?? "info");
    const sb = state.severities.indexOf(state.checks[b]?.severity ?? "info");
    return sa - sb || grouped[b].length - grouped[a].length;
  });

  const section = panel("Findings", `${findings.length}`);
  if (!findings.length) {
    section.appendChild(node("p", "hint", "Nothing to report."));
    return section;
  }
  for (const check of order) {
    const group = grouped[check];
    const details = node("details", "finding-group");
    const summary = node("summary", "");
    summary.appendChild(node("span", `pill sev-${group[0].severity}`, check));
    summary.appendChild(node("span", "", ` ${state.checks[check]?.title ?? ""}`));
    summary.appendChild(node("span", "hint", ` · ${group.length}`));
    details.appendChild(summary);
    const list = node("ul", "finding-items");
    for (const f of group) {
      const li = node("li", "");
      if (f.problem) li.appendChild(node("strong", "", f.problem + " "));
      if (f.where) li.appendChild(node("span", "hint", f.where + (f.line ? `:${f.line}` : "") + " "));
      li.appendChild(node("span", "", f.message));
      list.appendChild(li);
    }
    details.appendChild(list);
    section.appendChild(details);
  }
  return section;
}

// --- build checks -----------------------------------------------------------

async function runBuildChecks() {
  if (!state.scope) return;
  const { module, scope } = state.scope;
  el("build-btn").disabled = true;
  setStatus("building — this takes minutes", "busy");
  try {
    const build = await fetchJSON(`/api/audit/build/${module}/${scope}`, { method: "POST" });
    if (build.ran === false) {
      setStatus(build.reason, "error");
      return;
    }
    state.detail.build = build;
    renderBuildState(build);
    renderDetail();
    await loadOverview();
    setStatus(`${build.ok}/${build.total} targets built in ${build.duration}s`,
              build.ok === build.total ? "ok" : "error");
  } catch (e) {
    setStatus(e.message, "error");
  } finally {
    el("build-btn").disabled = el("build-btn").dataset.unavailable === "1";
  }
}

/**
 * The macro sweep: one xelatex run over every control word in the tree.
 *
 * Repository-wide, so it needs no scope and the button is live before a volume is picked. The
 * findings land in the ordinary list once the page reloads, because `macro-undefined` is a normal
 * source-only check that happens to read this cache.
 */
async function runMacroSweep() {
  el("macro-btn").disabled = true;
  setStatus("asking TeX about every macro in the tree", "busy");
  try {
    const macros = await fetchJSON("/api/audit/macros", { method: "POST" });
    if (macros.ran === false) {
      // The sweep needs xelatex, dgs.cls and MinionPro.sty. It deliberately writes no cache when
      // it cannot run, so there is nothing to render -- say why instead.
      setStatus(macros.reason, "error");
      return;
    }
    if (state.detail) state.detail.macros = macros;
    renderMacroState({ ...macros, stale: false });
    if (state.scope) await openScope(state.scope.module, state.scope.scope);
    const n = macros.undefined.length;
    setStatus(`${macros.asked} macros asked, ${n} undefined`, n ? "error" : "ok");
  } catch (e) {
    setStatus(e.message, "error");
  } finally {
    el("macro-btn").disabled = el("macro-btn").dataset.unavailable === "1";
  }
}

// --- layout -----------------------------------------------------------------

const OVERVIEW_HEIGHT_KEY = "dgs-audit-overview-height";

/**
 * The gutter between the volume list and the detail. Same shape as the editor's resizers: the CSS
 * custom property is the single source of truth, shared by the grid template and the drag, and the
 * last size is remembered so the page opens the way you left it.
 */
function wireResizer() {
  const resizer = el("audit-resizer");
  const grid = el("audit-main");
  let dragging = false;

  const saved = localStorage.getItem(OVERVIEW_HEIGHT_KEY);
  if (saved) grid.style.setProperty("--overview-height", saved);

  resizer.addEventListener("mousedown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    e.preventDefault();
  });
  document.addEventListener("mousemove", (e) => {
    if (!dragging) return;
    const rect = grid.getBoundingClientRect();
    const height = Math.min(Math.max(e.clientY - rect.top, 80), rect.height - 120);
    grid.style.setProperty("--overview-height", `${height}px`);
  });
  document.addEventListener("mouseup", () => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
    localStorage.setItem(OVERVIEW_HEIGHT_KEY,
                         grid.style.getPropertyValue("--overview-height"));
  });
}

// --- boot -------------------------------------------------------------------

async function loadOverview() {
  const rows = await fetchJSON("/api/audit/overview");
  state.overview = rows;
  renderOverview();
}

/**
 * Show every error somewhere a person will see it.
 *
 * Without this an exception anywhere leaves the page looking merely inert -- the table draws, or
 * does not, and clicking achieves nothing with no hint as to why. A tool that fails silently costs
 * more to diagnose than it ever saved.
 */
function wireErrorReporting() {
  window.addEventListener("error", (e) => {
    setStatus(`script error: ${e.message}`, "error");
    console.error(e.error ?? e.message);
  });
  window.addEventListener("unhandledrejection", (e) => {
    setStatus(`failed: ${e.reason?.message ?? e.reason}`, "error");
    console.error(e.reason);
  });
}

/**
 * Both buttons here shell out: the build checks go all the way to a PDF, and the macro
 * sweep needs xelatex. The source-only checks -- which is every other thing on this page -- need
 * no toolchain at all, so the page stays fully useful on a machine that can do neither.
 */
async function applyCapabilities() {
  let caps = null;
  try {
    caps = await fetchJSON("/api/capabilities");
  } catch {
    return;                      // a probe failure must not stop the audit page loading
  }
  state.caps = caps;
  const pdf = (caps.tiers ?? []).find((tier) => tier.id === "pdf");
  if (pdf && !pdf.ok) {
    for (const id of ["build-btn", "macro-btn"]) {
      const button = el(id);
      if (!button) continue;
      button.disabled = true;
      button.title = `${pdf.reason}. See install.md.`;
      button.dataset.unavailable = "1";
    }
  }
}

// --- unsaved cells ----------------------------------------------------------

function unsavedWord(n) {
  return n === 1 ? "1 unsaved cell" : `${n} unsaved cells`;
}

/**
 * The band that appears when a cell is holding text that is not on disk.
 *
 * It exists because the grid deliberately does **not** write when a cell loses focus, which
 * means an unsaved cell can be three screens up. So the count is always on screen, it names the
 * first one, and the two things that resolve it -- write them, throw them away -- are buttons
 * saying how many they will act on. Nothing here writes on its own.
 */
function wireUnsaved() {
  const bar = el("unsaved");
  const count = el("unsaved-count");

  MetaGrid.onchange = (n, settled) => {
    bar.hidden = n === 0;
    if (n) {
      const first = MetaGrid.cells()[0];
      count.textContent = `${unsavedWord(n)}${first ? ` \u2014 first: ${first.label}` : ""}`;
      el("unsaved-save").textContent = n === 1 ? "Save it" : `Save all ${n}`;
    }
    // A redraw that was asked for while a cell was open runs as soon as the last one settles.
    if (settled && pendingRedraw) setTimeout(renderDetail, 0);
  };

  el("unsaved-go").addEventListener("click", () => MetaGrid.cells()[0]?.reveal());
  el("unsaved-save").addEventListener("click", () => {
    const n = MetaGrid.unsaved.size;
    const refused = MetaGrid.saveAll();
    setStatus(refused ? `${refused} of ${n} would not parse and are still open`
                      : `${n} saved`, refused ? "error" : "ok");
  });
  el("unsaved-discard").addEventListener("click", () => {
    const n = MetaGrid.unsaved.size;
    MetaGrid.discardAll();
    setStatus(`${unsavedWord(n)} thrown away`, "");
  });

  // The last close there is. The browser writes the wording, and will only ask at all if the
  // page has been interacted with -- which, by construction, it has.
  window.addEventListener("beforeunload", (e) => {
    if (!MetaGrid.unsaved.size) return;
    e.preventDefault();
    e.returnValue = "";
  });
}

async function boot() {
  wireErrorReporting();
  wireResizer();
  wireUnsaved();
  el("refresh-btn").addEventListener("click", () => refresh());
  await applyCapabilities();
  el("build-btn").addEventListener("click", runBuildChecks);
  el("macro-btn").addEventListener("click", runMacroSweep);
  el("hide-info").addEventListener("change", (e) => {
    state.hideInfo = e.target.checked;
    renderOverview();
    if (state.detail) renderDetail();
  });
  window.addEventListener("hashchange", openFromHash);
  await refresh();
}

async function refresh() {
  setStatus("reading…", "busy");
  try {
    const meta = await fetchJSON("/api/audit/checks");
    state.severities = meta.severities ?? DEFAULT_SEVERITIES;
    state.states = meta.states ?? DEFAULT_STATES;
    state.checks = Object.fromEntries(meta.checks.map((c) => [c.id, c]));
    await loadOverview();
    setStatus("");
    await openFromHash();
  } catch (e) {
    setStatus(e.message, "error");
  }
}

/** `#naboj/phys/28` opens that volume, so a page can be linked to and reloaded. */
async function openFromHash() {
  const hash = decodeURIComponent(location.hash.replace(/^#/, ""));
  if (!hash) return;
  const row = state.overview.find((r) => hash === `${r.module}/${r.scope}`);
  if (row) await openScope(row.module, row.scope);
}

boot();
