/**
 * Editing a problem's meta from the audit grid: one cell, one key, one request, **one explicit
 * save**.
 *
 * The grid was already the right view -- a row per problem, grouped by volume, with the tags and
 * the three author roles beside each other -- and the only thing it could not do was write. This
 * is that, and it is deliberately not a form: filling in a thousand problems is bulk entry, so
 * the mouse is the slow path. A cell is focusable, typing into it opens it, **Enter writes it**
 * and steps to the same column one row down.
 *
 * **Nothing else writes. Not blur, not Tab, not switching volume, not closing the page.** The
 * first version of this committed on blur, on the reasoning that losing a keystroke to a stray
 * click is the thing a grid must never do -- which is true, and is an argument for not
 * *discarding* on blur, not for saving. A click lands wherever the eye went; it is not an
 * instruction to overwrite a file. So a cell that loses focus with text in it stays **open and
 * unsaved**: nothing is written and nothing is thrown away, the cell goes amber, and the page
 * says how many are outstanding. The only two things that resolve it are Enter and Escape, and
 * Escape asks twice.
 *
 * That rule is what the rest of this follows from. A redraw would take an open cell down with
 * it, so a redraw is a *close* and waits; the tab's own close is a `beforeunload`; and a save
 * the server **refuses** reopens the cell with what was typed, because the only value a resting
 * cell may show is one that is on disk.
 *
 * **Why a suggestion popup and not a `<datalist>`.** Both of these columns hold *several* values
 * in one cell, and a datalist matches the whole field -- having typed `kinematics ` it has
 * nothing to offer for the second tag. This filters on the token under the caret instead, which
 * is the only thing that makes the vocabulary reachable while typing rather than beforehand.
 *
 * And it is what the vocabulary is for. A tag outside `VALID_TAGS` is refused by the schema, so
 * offering the list turns a rejected save into a pick; a **name** is refused by nothing, and the
 * counts beside the suggestions are the whole defence against a second spelling of a person who
 * is already in the corpus 207 times.
 */
const MetaGrid = {
  //: tag -> gloss, and [{name, n}] ordered by how often each is already credited. `module` is
  //: what it was loaded for, so switching volumes inside one module does not fetch it again.
  vocabulary: { tags: {}, people: [], module: null },

  //: Cells holding text that is not on disk, and cells with a request in flight. The first is
  //: the user's business and is counted on screen; the second is only why a redraw waits.
  unsaved: new Set(),
  working: new Set(),
  //: Called with the unsaved count whenever it changes, and once when everything has settled.
  onchange: null,

  async load(module) {
    try {
      const body = await fetchJSON(`/api/audit/vocabulary/${module}`);
      this.vocabulary = { tags: body.tags || {}, people: body.people || [], module };
    } catch (e) {
      // A page that cannot offer suggestions is still a page that can edit, so this is a
      // degradation and not a failure: the schema is the gate either way.
      this.vocabulary = { tags: {}, people: [], module: null };
    }
  },

  tagSuggestions() {
    return Object.entries(this.vocabulary.tags)
      .map(([tag, gloss]) => ({ value: tag, note: gloss }));
  },

  peopleSuggestions() {
    return this.vocabulary.people.map((p) => ({ value: p.name, note: `${p.n}` }));
  },

  /** Membership of one of the two sets, announced only when it actually changes. */
  mark(set, cell, member) {
    const had = this[set].has(cell);
    if (member === had) return;
    if (member) this[set].add(cell); else this[set].delete(cell);
    this.onchange?.(this.unsaved.size, this.settled());
  },

  /** Nothing typed that is not written, and nothing in the air: the table may be replaced. */
  settled() {
    return this.unsaved.size === 0 && this.working.size === 0;
  },

  cells() {
    return [...this.unsaved];
  },

  /** Enter, for every outstanding cell at once. Returns how many would not parse. */
  saveAll() {
    let refused = 0;
    for (const cell of this.cells()) if (!cell.commit()) refused += 1;
    return refused;
  },

  discardAll() {
    for (const cell of this.cells()) cell.discard();
  },
};


/** Split a cell's text into values, dropping the empties a trailing separator leaves. */
function splitTokens(text, separator) {
  const parts = separator === "," ? text.split(",") : text.split(/\s+/);
  return parts.map((p) => p.trim()).filter(Boolean);
}

function joinTokens(values, separator) {
  return values.join(separator === "," ? ", " : " ");
}

/**
 * The span of the token the caret is in, so a suggestion replaces that one and not the field.
 */
function tokenAt(text, caret, separator) {
  const isBreak = (ch) => (separator === "," ? ch === "," : /\s/.test(ch));
  let start = caret;
  while (start > 0 && !isBreak(text[start - 1])) start -= 1;
  let end = caret;
  while (end < text.length && !isBreak(text[end])) end += 1;
  // The span is what a chosen suggestion is written over, so it must not include the space
  // after a comma -- `Kvík, Ja` would otherwise become `Kvík,Jaro`. Harmless once saved, since
  // the value is re-split and re-joined, and wrong on screen while it is being typed.
  while (start < end && /\s/.test(text[start])) start += 1;
  return { start, end, text: text.slice(start, end).trim() };
}

/**
 * One editable cell, and the four states it can be in.
 *
 * **resting** -- showing what the server last confirmed, which is the only thing it may show.
 * **open** -- an input, holding either that same text or something typed over it.
 * **unsaved** -- open, and the text differs. Amber, counted on the page, and not going anywhere.
 * **saving / saved / failed** -- what came back. A failure reopens the cell rather than leaving
 * the new value sitting in a red resting cell: the file still holds the old one, so that is what
 * a resting cell would be claiming.
 *
 * `save` is given the parsed value and returns a promise; the cell shows what came back rather
 * than assuming it worked, because the schema can refuse -- a tag outside the vocabulary is the
 * case this exists for, and the message is the schema's own.
 */
//: Which way each arrow walks the grid, as [rows, columns].
const ARROWS = {
  ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1],
};


function editableCell(options) {
  const {
    className, value, render, parse, separator, suggestions, save, placeholder, label,
  } = options;
  const td = node("td", `${className} editable`);
  td.tabIndex = 0;
  let current = value;              // what the server last confirmed
  let input = null;                 // the open editor, or null
  let popup = null;
  let armed = false;                // an Escape has warned; a second one discards

  const stored = () => render(current);
  const cell = { td, label, commit, discard, reveal };

  const show = () => {
    close();
    td.classList.remove("editing");
    td.textContent = "";
    const text = stored();
    if (text) {
      td.appendChild(node("span", "val", text));
      td.title = text;
    } else {
      td.appendChild(node("span", "unset", "—"));
      td.title = placeholder || "unrecorded";
      td.classList.add("absent");
    }
  };

  const mark = (cls, message) => {
    td.classList.remove("saving", "saved", "failed");
    if (cls) td.classList.add(cls);
    if (message) td.title = message;
  };

  const close = () => {
    popup?.close();
    popup = null;
    input = null;
    armed = false;
    td.classList.remove("dirty", "armed", "saving", "saved", "failed");
    MetaGrid.mark("unsaved", cell, false);
  };

  const touched = () => {
    const dirty = input !== null && input.value !== stored();
    td.classList.toggle("dirty", dirty);
    MetaGrid.mark("unsaved", cell, dirty);
  };

  /**
   * Open the editor. `seed` replaces the stored text -- a character typed at a resting cell, or
   * the text a refused save is handing back; `quiet` is that second case, where the caret has
   * long since moved on and yanking it back would be worse than the refusal.
   */
  const edit = (seed, quiet) => {
    if (input) return;
    // The prose columns clip, which is right for a row that must stay one line tall and wrong
    // for an open cell -- the completion list hangs below it and the input fills it.
    td.classList.add("editing");
    td.classList.remove("absent");
    td.textContent = "";
    input = node("input", "cell-input");
    input.value = seed === undefined ? stored() : seed;
    td.appendChild(input);
    popup = suggestions ? suggestionPopup(td, input, separator, suggestions) : null;
    input.addEventListener("input", () => {
      armed = false;
      td.classList.remove("armed");
      touched();
    });
    input.addEventListener("keydown", onKey);
    if (!quiet) {
      input.focus();
      if (seed === undefined) input.select();
      else input.setSelectionRange(input.value.length, input.value.length);
    }
    touched();
  };

  /**
   * Write it. The one thing in this file that does.
   *
   * **The focus does not wait for the request**, which is why this is not an await: Enter means
   * "done with this one, next", and a round trip between the keystroke and the caret arriving is
   * what makes a grid feel like a form. The cell marks itself from the answer whenever that
   * comes, on a row the caret has already left.
   */
  function commit() {
    if (!input) return true;
    let parsed;
    try {
      parsed = parse(input.value);
    } catch (e) {
      // The cell stays **open**, with what was typed still in it and the complaint in the
      // title. There is nothing to write and nothing to throw away.
      mark("failed", e.message);
      return false;
    }
    const typed = input.value;
    const previous = current;
    current = parsed;
    show();
    mark("saving");
    MetaGrid.mark("working", cell, true);
    save(parsed).then(() => {
      MetaGrid.mark("working", cell, false);
      mark("saved");
      // The tick fades, because a row of thirty permanent ticks says nothing; amber stays.
      setTimeout(() => td.classList.remove("saved"), 1200);
    }, (e) => {
      MetaGrid.mark("working", cell, false);
      // Nothing reached the file, so the resting cell must not go on claiming it did. Hand the
      // text back, unsaved and counted, and let the schema's own complaint sit on it.
      current = previous;
      edit(typed, true);
      mark("failed", e.message);
    });
    return true;
  }

  /** Throw the typing away and show what is on disk. Reached only by a second Escape. */
  function discard() {
    show();
  }

  /** Bring this cell into view and put the caret in it -- what the unsaved counter links to. */
  function reveal() {
    td.scrollIntoView({ block: "center", behavior: "smooth" });
    (input || td).focus();
  }

  const onKey = (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      // One Escape at a time: the popup first, then a warning, then the typing.
      if (popup?.showing()) { popup.dismiss(); return; }
      if (input.value !== stored() && !armed) {
        armed = true;
        td.classList.add("armed");
        mark("failed", "unsaved — Escape again to throw away what you typed");
        return;
      }
      discard();
      td.focus();
      return;
    }
    if (popup?.handleKey(e)) return;
    if (e.key === "Enter") {
      e.preventDefault();
      // Read the neighbour before committing: `show()` replaces this cell's contents, and
      // reading a sibling off a cell being rebuilt is the kind of ordering that works until it
      // does not.
      const next = step(td, 1, 0);
      if (!commit()) return;
      (next || td).focus();
    }
    // Tab is left to the browser. It moves the focus and writes nothing, which is the rule.
  };

  td.addEventListener("click", (e) => {
    if (e.target.tagName !== "INPUT") edit();
  });
  td.addEventListener("keydown", (e) => {
    // A keydown in the open input **bubbles to here**, and by the time it arrives `commit` has
    // already closed the editor -- so the `input` guard alone reads as "no cell is open" and
    // Enter reopened the cell it had just written, swallowing the step to the next row. The
    // target is what distinguishes the two, and it cannot go stale during the dispatch.
    if (input || e.target.tagName === "INPUT") return;
    if (e.key === "Enter" || e.key === "F2") {
      e.preventDefault();
      edit();
    } else if (ARROWS[e.key]) {
      // Only while the cell is resting. In an open one the arrows belong to the caret, and
      // the vertical pair to the completion list.
      e.preventDefault();
      moveTo(step(td, ...ARROWS[e.key]));
    } else if (e.key === "Backspace" || e.key === "Delete") {
      e.preventDefault();
      edit("");                           // open empty, which is how a key is removed
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      // Type straight at a resting cell, the way a spreadsheet does: otherwise bulk entry costs
      // an Enter to open and an Enter to save, and the open one carries no information.
      e.preventDefault();
      edit(e.key);
    }
  });

  show();
  return td;
}

/**
 * The next editable cell in a direction, or null at the edge.
 *
 * One function for both axes, because the only difference is which index moves. Down the column
 * is the axis bulk entry runs along -- the same key for forty problems -- and across the row is
 * the other thing a person actually does: the three author roles sit side by side and are
 * usually filled in together.
 *
 * **It walks past what it cannot edit rather than stopping at it.** A problem with no
 * `meta.yaml`, or none with an `authors:` block, puts a plain cell in the middle of a column,
 * and a column that dead-ends at one would make the keyboard useless exactly where the archive
 * is thinnest. Going sideways it is what lets one rule carry the caret from `difficulty` back to
 * `tags`: everything between them -- the status marks, the per-language file cells -- is read
 * only, and is skipped in one keypress rather than eleven.
 */
function step(td, rows, cols) {
  const row = td.parentElement;
  const all = Array.prototype.slice.call(row.parentElement.children);
  let r = all.indexOf(row);
  let c = Array.prototype.indexOf.call(row.children, td);
  for (;;) {
    r += rows;
    c += cols;
    if (r < 0 || r >= all.length) return null;
    const cells = all[r].children;
    if (c < 0 || c >= cells.length) return null;
    if (cells[c].classList.contains("editable")) return cells[c];
  }
}

function moveTo(target) {
  if (target) target.focus();
}

/**
 * The completion list under an open cell.
 *
 * It filters on the token the caret is in, so the second tag of a cell completes as readily as
 * the first, and it inserts over exactly that token.
 *
 * **Nothing is preselected**, and that is not a detail: with a highlighted first row, Enter
 * meant *take this suggestion* and never reached the cell, so the one key that writes could not
 * be pressed at all on a column that has a vocabulary. The list is a thing you step into with
 * an arrow key; until you do, Enter belongs to the cell.
 */
function suggestionPopup(td, input, separator, items) {
  const list = node("ul", "cell-suggest");
  let active = -1;
  let shown = [];
  let dismissed = false;
  td.appendChild(list);

  const close = () => list.remove();
  const showing = () => !list.hidden && shown.length > 0;

  const dismiss = () => {
    dismissed = true;
    list.hidden = true;
  };

  const insert = (choice) => {
    const span = tokenAt(input.value, input.selectionStart, separator);
    const before = input.value.slice(0, span.start);
    const after = input.value.slice(span.end);
    const glue = separator === "," ? ", " : " ";
    input.value = `${before}${choice}${after.trim() ? after : glue}`;
    input.selectionStart = input.selectionEnd = (before + choice + glue).length;
    input.dispatchEvent(new Event("input"));     // the cell counts itself unsaved
    refresh();
  };

  const refresh = () => {
    dismissed = false;
    const span = tokenAt(input.value, input.selectionStart, separator);
    const chosen = new Set(splitTokens(input.value, separator));
    const needle = span.text.toLowerCase();
    // Substring, so `mech` finds `rot-mech`, but **a prefix match ranks first**: one typed
    // letter otherwise puts `Marek` beside `Kvík` because both contain a `k`, and the order is
    // the only thing carrying the frequency this list is sorted by. Stable within each group,
    // so people stay in count order and tags in vocabulary order.
    const matching = items
      .filter((item) => !chosen.has(item.value) || item.value === span.text)
      .filter((item) => !needle || item.value.toLowerCase().includes(needle));
    const prefix = (item) => item.value.toLowerCase().startsWith(needle);
    shown = [...matching.filter(prefix), ...matching.filter((item) => !prefix(item))]
      .slice(0, 12);
    active = -1;
    list.textContent = "";
    shown.forEach((item) => {
      const li = node("li", "");
      li.appendChild(node("span", "s-val", item.value));
      if (item.note) li.appendChild(node("span", "s-note", item.note));
      li.addEventListener("mousedown", (e) => {
        e.preventDefault();                 // keep the caret in the input
        insert(item.value);
        input.focus();
      });
      list.appendChild(li);
    });
    list.hidden = !shown.length;
  };

  const move = (delta) => {
    if (!shown.length) return;
    active = (active + delta + shown.length) % shown.length;
    Array.prototype.forEach.call(list.children,
                                 (li, i) => li.classList.toggle("active", i === active));
  };

  input.addEventListener("input", refresh);
  input.addEventListener("click", refresh);
  // A list hanging over the rows below a cell nobody is in is just in the way. It comes back on
  // the next keystroke or click, which is when it is wanted again.
  input.addEventListener("blur", () => { list.hidden = true; });
  refresh();

  return {
    close,
    dismiss,
    showing,
    /** True when the popup consumed the key, so the cell's own handler stays out of the way. */
    handleKey(e) {
      if (dismissed && e.key !== "ArrowDown" && e.key !== "ArrowUp") return false;
      if (!shown.length) return false;
      if (e.key === "ArrowDown") { e.preventDefault(); dismissed = false; list.hidden = false; move(1); return true; }
      if (e.key === "ArrowUp") { e.preventDefault(); dismissed = false; list.hidden = false; move(-1); return true; }
      if (e.key === "Enter" && active >= 0 && !list.hidden) {
        e.preventDefault();
        insert(shown[active].value);
        return true;
      }
      return false;
    },
  };
}

/** POST one key of one unit's meta, and report the server's own message on a refusal. */
async function saveMetaKey(module, unit, path, value) {
  const body = await fetchJSON(`/api/meta/${module}/${unit}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, value }),
  });
  if (!body.ok) throw new Error(body.error || "refused");
  return body;
}
