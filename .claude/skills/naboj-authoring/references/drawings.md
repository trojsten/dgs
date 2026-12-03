# Drawing a figure

A Náboj figure is a technical drawing, not an illustration: exact positions carry the physics,
and so does **weight**. This file is the weight rule and the few things that follow from it.

## The rule: an object is heavier than a helper line

**Anything the problem is physically about is drawn heavier than anything drawn to explain it.**
A ladder, a block, a rope, a vessel wall, the rim of a wheel — those are things a contestant
could point at, and the line is all anyone can see of them. A force, a velocity, a dimension
arrow, an angle mark, a centre line, a projection dropped to an axis — those are imaginary.
They are drawn *over* the picture to say something about it, and they must not out-weigh it.

Three weights, as multiples of the figure's own median stroke:

| | | what it is |
|---|---|---|
| **object** | 1.25 | a thing in the problem; the line is its edge |
| **helper** | 0.55 | an arrow, a dimension, an angle arc, a construction line, an axis |
| **face** | 0.33 | a line that draws nothing: a repeat of an edge already there, or texture |

**Tangible is what decides the first one, and a tint does not change it.** A block, a floor, a
wall, a plate, a ball, a plank, a wedge, the water in a beaker — a contestant could put a finger
on each, so each is an object and its edge is an object's line. Filling it in a tint says what it
is made of; it does not demote its boundary. Black is ink and white is a knock-out — neither is a
body — so **draw a body in a tint**, and draw its edge at an object's weight.

That leaves **face** for a line that genuinely adds nothing, which is a narrower set than it
sounds and is worth knowing by its three cases:

- **an edge that repeats one already drawn.** `phys/01/square-offcut` tints the offcut, and every
  side of that region is the plate's own outline or its arc, both already objects.
- **a crop.** A pond is bounded by its surface and by wherever the drawing stops;
  `phys/01/plank-on-stone` draws the surface as an object and takes the other three sides down to
  a face, so the tint ends without claiming a tank.
- **texture inside a body**, and a shape filled in solid ink, where the fill *is* the mark — a
  stroke round a black particle only makes it bigger.

Getting this backwards is not cosmetic: volume `01` was drawn with every tint at a face, so its
floors, blocks and rollers were a third of the weight of the dimension lines measuring them.
**35 of its 42 filled shapes are tangible**, and the sweep that fixed it is one default in the
kit plus seven exceptions.

**Do not take the hierarchy from the old booklets.** They frequently have it backwards, and
emphatically: `phys/06/30` draws its five force arrows **four times** heavier than the ladder
they act on, and `phys/06/12` draws its ramp heavier than every construction line in the figure.
That is the defect this rule is written against, not a precedent.

## The weights are printed sizes, and the ratios are how they were measured

A figure is scaled to whatever `height:` its `pictures:` entry gives it, so a point size written
into the drawing means nothing on its own. Measured over all 263 drawings of volumes 20–27 that
carry both a `height:` and a `viewBox`, the house's practice reduces to one of two forms — the
same measurement said twice:

```
as a ratio of the long side     stroke = long / 226        label = long / 17.6
as it lands on the page         stroke = 0.263 mm          label = 9.5 pt
```

They agree because those volumes' drawings are all about one size: a median long side near
59 mm, where `59/226` is 0.261 mm. Consistency check: the house's median label is about 12.5
stroke-widths tall, and `226/17.6 = 12.8`.

**Write the printed form, not the ratio.** The ratio is only equivalent for a drawing at the
house's own size, and it makes the printed size depend on the drawing's *shape*: a flat
`height: 46mm` over portrait and landscape alike puts `long / 17.6` on paper at anything from
6.7 pt to 12.9 pt, which is what volume 01 was built with until it was measured. Half the
figures were then labelled below reading size, `plane-overhead`'s `30°` among them.

So: **a label is set at the booklet's body size, 12 pt, whatever the drawing's size** — an angle
a reader has to squint at is not a drawing that works — and the stroke at the house's 0.263 mm,
times 1.25, 0.55 and 0.33 for the three classes. That makes the box and the label circular, a
12 pt label taking a larger share of a smaller drawing, so converge them: a dozen passes of
*box from labels, label from box* settle it, the fraction being well under one.

**And it is what lets a figure be small.** Under the ratio the only way to a legible label is a
large drawing; under a printed size the drawing is as small as its content allows and the type
in it is unchanged. A figure is an aside in a column of text — fit it to about 46 mm of height
and 88 mm of width, and give more only to one that genuinely cannot place its labels otherwise.

**Re-tune the labels after any such change.** A label placed to clear a line at 7 pt does not
clear it at 12, and nothing reports the collision: eleven of volume 01's forty-two had to move,
mostly angle labels onto their own arc's bisector.

For comparison, the ancient booklets sit at **423** and **6.4** — hairlines under lettering
nearly as large as the thing it labels. That is why a figure recovered from `02`–`19` is restyled
rather than copied.

## No label is drawn over a line, and an angle sits inside its arc

**A label over a line is unreadable at any size**, and it is the failure that re-appears every
time the type changes: a label placed to clear a line at 7 pt does not clear it at 12. So it is
worth checking mechanically rather than by eye. The check is a box against a polyline — the
glyph's *ink* box, where a run of lowercase stops at the x-height, a cap or a digit reaches the
cap height and only a descender goes below the baseline. Measuring the em box instead reports
half the figures, because a label sitting a comfortable gap above a dimension line still has em
box under it. `phys/01` was swept this way: 17 collisions, 13 of them invisible until measured,
and one of them a shadowed loop variable that was drawing a whole sub-figure at a 46th of its
size.

**An angle's measure goes inside the arc it describes**, on the bisector, and *centred outside*
on the same bisector when the sector has no room. Inside is the reading with no ambiguity — a
label in the sector belongs to that sector and to nothing else — and it is impossible exactly
when the angle is narrow or the arc small, which is when a hand-placed label ends up over one of
the two arms.

It cannot be decided while the figure is being written, because whether a 12 pt label fits a
sector is a question about the emitted size and the box has not converged yet. So the drawing
records the angle and the emitter lays it out: the label goes at the sector's centroid radius if
the sector is wider than the label there and deep enough to clear the arc, and otherwise at the
arc's radius plus the label box's own half-extent along the bisector. Nine angles in `phys/01`
are placed that way and the rule picks inside for six of them.

## A figure asserts the physics, and a statement's figure asks the question

Weight, size and collisions are all checkable mechanically. What is left is the part only
reading catches, and `phys/01` shipped three of them past every gate in this file:

- **Where two bodies meet, the drawing says how.** `plank-on-stone`'s stone was drawn with a
  flat top, so the rod rested along a segment — and a rod on a ledge balances differently from
  a rod on a point, which is the balance its solution writes. A single support is drawn as a
  single point of contact. A hatch is the same kind of statement one level down: it says which
  side of the line the material is on.
- **A ray does not turn round at a surface.** `fibre-index` had light arriving at the end face
  from above the axis and leaving it below — and since that face's normal *is* the fibre's
  axis, the refracted ray stays on the side it came in by, only closer to the normal. The
  angle the statement names is then not the angle in the picture.
- **A statement's figure carries the question and not the answer.** `square-offcut` asks where
  the centroid of a shape is and its figure marked the centroid, with the two dimensions that
  are the answer. Construction points, named intermediate quantities and the answer's own
  dimensions belong to the **solution's** figure; the statement's gets the shape and whatever
  the question is asked in — here the two axes its coordinates are measured along.

The booklet is evidence about all three, and in `01` it was right about all three where the
redrawing was wrong: its stone is a jagged peak, its ray rises throughout, and it prints two
drawings for `square-offcut` where the redrawing printed one. **Read the figure against the
statement, then against the scan** — a figure can be prettier than the booklet's and say
something the problem does not.

## Other things a figure owes

- **Arrowheads are Inkscape's `Arrow1M`** — the swallowtail volumes 20–27 use 213 times against
  17 of anything else. A head belongs to its shaft: same direction, attached at the point the
  line stops.
- **Every index on one drawing takes one size and one drop.** The booklets are not consistent
  about it (`phys/06/18` sets one `1` 29 % taller than another on the same figure) and the house
  never is. Script size is about 0.59 of the base here, not LaTeX's 0.7.
- **Labels are set in Minion Pro**, which is what the house sets them in and what the prose is
  set in.
- **A drawing's file name describes what it draws**, not the problem: `fragmentácia`,
  `distances`, `mechanizmus`. See `CLAUDE.md`, *A figure is a meta entry*.
- **A letter subscript that abbreviates a prose word is a `words.yaml` entry and a tag**, not
  ink: `F_vz` for *vztlak* must be `(§ words.buoyancy §)` in the `.svg`, or the drawing is
  monolingual. SVG text does not reflow, so size the placeholder for the widest value.

**Nothing in the audit checks any of this.** It is a drawing convention, and the only thing that
enforces it is reading the figure beside one from volumes 20–27.
