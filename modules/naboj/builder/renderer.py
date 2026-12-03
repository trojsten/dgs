#!/usr/bin/env python
import logging
from abc import ABC

from enschema import And, Schema
from enschema import Optional as Opt

from core.builder import renderer

log = logging.getLogger('dgs')


#: Every tag a problem may carry, with what it means. Grouped by area, and complete: it covers all
#: 363 tag uses in volumes 25 to 29, which between them hold the whole vocabulary.
#:
#: This list used to name 14 tags while 62 were in use, because `valid_tag` never actually ran --
#: enschema does not check the elements of `list[And(str, valid_tag)]` -- so nothing stopped a new
#: spelling from being invented. Twelve pairs had drifted apart that way and have been merged:
#: `mathematics`/`math`, `moment-inertia`/`moi` (now spelled `moment-of-inertia`),
#: `sound`/`acoustics`,
#: `unit-conversions`/`units`, `thermo`/`thermodynamics`, `tricky`/`trick`,
#: `archimedes`/`buoyancy`, `cog`/`com`, `snell`/`refraction`, `liquids`/`hydrodynamics`,
#: `paaa`/`oblique-throw`, and `electicity`, a typo for `electricity`.
VALID_TAGS: dict[str, str] = {
    # -- kinematics ------------------------------------------------------------------------------
    'kinematics': 'motion, in general',
    'uam': 'uniformly accelerated motion',
    'oblique-throw': 'a body thrown at an angle in a homogeneous gravitational field',
    'free-fall': 'released from rest and falling',
    'jerk': 'jerk, the time derivative of acceleration',

    # -- mechanics -------------------------------------------------------------------------------
    'statics': 'bodies in equilibrium',
    'dynamics': 'forces and the motion they cause',
    'energy': 'conservation of energy, work',
    'momentum': 'conservation of momentum, collisions, recoil',
    'com': 'centre of mass',
    'springs': 'springs and elasticity',
    'friction': 'friction between surfaces',
    'gforce': 'apparent weight, centrifugal and centripetal effects',
    # `oscillation` is the umbrella -- anything periodic about an equilibrium -- and `pendulum`
    # is the narrower one, the same way `circuit` sits under `electricity`. Before this existed
    # `pendulum` was doing both jobs, which is why a floating cube bobbing (`15/bobbing`), a mass
    # on a spring (`16/cut-spring`) and a disc rocking in a pit (`14/disc-in-pit`) were all
    # pendulums; they are not, and they are not pendulums now.
    'oscillation': 'periodic motion about an equilibrium',
    'pendulum': 'pendulums',
    'pulleys': 'pulleys',
    'drag': 'resistance of a medium to motion through it',

    # -- rotation --------------------------------------------------------------------------------
    'rot-mech': 'rotational mechanics',
    'moment-of-inertia': 'moment of inertia',

    # -- fluids ----------------------------------------------------------------------------------
    'buoyancy': 'buoyancy',
    'hydrostatics': 'liquids at rest',
    'hydrodynamics': 'liquids in motion',
    # Its absence had three different stand-ins doing the same job and disagreeing: a soap film
    # was `springs` because it pulls like one, a bubble was `gases` because of what is inside it,
    # and a charged bubble was `electrostatics`. It is none of those; it is the surface.
    'surface-tension': 'surface energy, capillarity, and the pressure across a curved film',

    # -- thermal ---------------------------------------------------------------------------------
    'thermodynamics': 'thermodynamics',
    'calorimetry': 'heat exchange, specific and latent heat',
    'gases': 'the ideal gas and its state equation',
    'thermo-process': 'a named process: isothermal, adiabatic and the rest',
    'mixing': 'mixing substances at different temperatures or concentrations',
    'blackbody': 'thermal radiation, the Stefan-Boltzmann law',

    # -- electromagnetism ------------------------------------------------------------------------
    # `electricity` is the umbrella -- electrostatics, electrodynamics, all of it -- and `circuit`
    # is the narrower one, about Kirchhoff's laws and the like. They may overlap.
    'electricity': 'electric phenomena of any kind',
    'circuit': "circuits, Kirchhoff's laws",
    'resistance': 'resistance and resistor networks',
    'electrostatics': 'charges at rest',
    'elmag': 'magnetism and electromagnetic induction',

    # -- optics and waves ------------------------------------------------------------------------
    'optics': 'light, mirrors, lenses',
    'refraction': 'refraction at an interface',
    # Dispersion only. It used to carry thermal radiation too, which is now `blackbody`.
    'spectrum': 'dispersion, light split into its components',
    'acoustics': 'sound',

    # -- gravity and astronomy -------------------------------------------------------------------
    'gravity': 'gravitational fields and forces',
    'orbital-mechanics': 'orbits',
    'relativity': 'special or general relativity',

    # -- modern ----------------------------------------------------------------------------------
    'nuclear': 'nuclear physics',

    # == chemistry ===============================================================================
    # Chemistry Náboj had no vocabulary at all: every problem in volumes 01 to 04 carried either
    # no `tags:` key or the placeholder `['?']`. These cover all 144 of them. Physics tags are
    # shared where they already say the right thing -- `gases` for the state equation, `nuclear`
    # for decay, `calorimetry`, `mixing`, `buoyancy`, `geometry`, `math`, `units` -- so this block
    # adds only what chemistry needs and physics has no word for.

    # -- chemistry: the sub-disciplines, as a chemist would name them -----------------------------
    # Coarse, and deliberately so: they answer "which course is this from", which is the first
    # thing anyone browsing the archive wants, and they are the only tags that apply to a problem
    # whose actual content is a structure drawing.
    'inorganic': 'inorganic chemistry',
    'organic': 'organic chemistry',
    'analytical': 'analytical chemistry -- determining what and how much',
    'physical-chemistry': 'physical chemistry',
    'biochemistry': 'the chemistry of living things',

    # -- chemistry: how much of what -------------------------------------------------------------
    'stoichiometry': 'balancing an equation, or reasoning from its coefficients',
    'molar-mass': 'molar and relative atomic masses',
    'formula': 'deducing a formula from composition, mass loss or analysis',
    'yield': 'how much product a reaction actually gives',
    'concentration': 'the concentration of a solution, and converting between ways of stating it',

    # -- chemistry: solutions and equilibria -----------------------------------------------------
    'acid-base': 'acids, bases, pH and neutralisation',
    'buffer': 'a solution that resists a change of pH',
    'equilibrium': 'chemical equilibrium and its constant',
    'solubility': 'dissolving, saturation, and the solubility product',
    'redox': 'oxidation and reduction',
    'electrochemistry': 'electrolysis, cells, and electric current driving chemistry',
    'complex': 'coordination compounds and other host-guest binding',

    # -- chemistry: rates and energy -------------------------------------------------------------
    'kinetics': 'how fast a reaction goes',
    'thermochemistry': 'the heat a reaction takes or gives, and bond energies',
    'colligative': 'a property set by how many particles are dissolved, not by which',

    # -- chemistry: structure --------------------------------------------------------------------
    'atomic-structure': 'electron configuration, orbitals, quantum numbers',
    'crystallography': 'unit cells and lattices, and what they imply about density',
    'periodic-table': 'the table itself -- symbols, groups, trends',
    'isotopes': 'isotopes and isotopic composition',
    'stereochemistry': 'chirality, enantiomers, diastereomers, geometric isomers',
    'isomerism': 'counting isomers, or telling them apart',
    'structure-elucidation': 'deducing an unknown structure from the evidence',
    'synthesis': 'a synthetic route, and what it gives at each step',
    'mechanism': 'how a reaction proceeds, step by step',
    'radical': 'radical reactions',

    # -- chemistry: the methods themselves -------------------------------------------------------
    'titration': 'volumetric analysis -- titrating to an endpoint',
    'gravimetry': 'weighing before and after to find out what something is',
    'spectroscopy': 'absorbance and emission, the Beer-Lambert law',
    'nmr': 'nuclear magnetic resonance spectra',
    'chromatography': 'separating a mixture by how fast its parts travel',
    'qualitative': 'identifying a substance by what it does, not by measuring it',
    'lab-technique': 'the difficulty is in the practical procedure',
    'lab-safety': 'hazards, pictograms, and handling',

    # -- method rather than topic ----------------------------------------------------------------
    'geometry': 'the difficulty is geometric',
    'math': 'the difficulty is mathematical',
    'units': 'units, dimensions and conversions between them',
    'trigonometry': 'trigonometric identities do the work',
    'spherical-geometry': 'geometry on the surface of a sphere',
    'fractal': 'self-similarity, an infinite series of ever smaller copies',
    # Both say the same thing about a problem: a given has to be *taken off the page*, because no
    # word or symbol in the statement carries it. That matters to anyone picking problems --
    # neither survives being read aloud, quoted in a plain-text list, or set for a competitor who
    # cannot see the drawing.
    #
    # **A drawing that merely shows the arrangement does not earn either**, however much it helps
    # and however little the words say: a circuit, a pulley system, a mechanical sketch is the
    # ordinary notation of its subject, and reading which part joins which is not a measurement.
    # `01/resistor-hexagon` gives its whole network in a drawing and is not tagged; its neighbour
    # `01/ruler-centroid` is, because the plate it asks you to balance exists nowhere else and you
    # must take its proportions off the page. The two sit next to each other and are the test.
    #
    # They do not overlap: a plotted curve is `from-graph`, anything else measured is
    # `from-picture`.
    'from-picture': 'a measurement has to be taken off the drawing -- a shape, a proportion, a '
                    'position on a grid, a count -- that no word or symbol gives. Not a circuit '
                    'or a layout the drawing merely shows',
    'from-graph': 'a plotted curve has to be read -- values off its axes, a slope, an area',

    # -- flavour, not physics --------------------------------------------------------------------
    # These describe what kind of problem it is, and several are load-bearing: `incorrect` in
    # particular is a warning, not a topic.
    'creative': 'requires out-of-the-box thinking',
    'elegant': 'short but interesting',
    'trick': 'a neat trick solves it easily, though the result is serious',
    # Not merely an easy problem. The test is whether something *collapses*: a given goes unused,
    # or the answer refuses the question, or it is a constant the statement already handed you.
    # `26/hairy`, `27/takeoff` and `25/ascent` each carried this tag and lost it -- a hair-growth
    # rate into a day, m/s^2 into km/h^2, an ascent minus an elevation. Every one is a real
    # calculation, however short, and nothing in any of them collapses.
    'troll': 'a complex or outright scary statement that boils down to something very simple, '
             'usually answering 0 or 1. Not just an easy problem: something must collapse',
    'silly': 'something silly in the story; the physics is sound',
    'unreal': 'the physics does not model the real world, but is still computable as stated',
    'truth-or-dare': 'a list of statements to be judged true or false',
    'ordering': 'a list of items to be sorted, the answer being the order itself',
    # Both are shapes a problem takes, not subjects it is about, which is why they sit here with
    # `truth-or-dare` rather than among the chemistry topics that happen to use them most.
    'puzzle': 'a grid, crossword, word search or cipher wrapped around the chemistry',
    'matching': 'two lists to be paired up',
    'incorrect': 'the problem is wrong. Kept as it stands because it was used this way years ago '
                 '-- do not "fix" it',
}


def valid_tag(tag: str) -> bool:
    return tag in VALID_TAGS


class NabojStandaloneContext(renderer.StandaloneContext):
    #: The tag vocabulary, on the class so that a tool can *offer* it rather than only be refused
    #: by it. `tools/editor`'s grid fills a `tags:` cell from this, and the editor names no module
    #: -- it asks the module's own context class, the way it already asks for `context_cls`
    #: itself. The schema below is the same dict, as the predicate `valid_tag`.
    #:
    #: Named `tag_vocabulary` and not `tags`, although it is the vocabulary of the `tags:` key:
    #: an instance's `tags` is *this problem's* tags, and one word meaning both the set of legal
    #: values and one problem's choice from it is a confusion waiting for whoever adds the next
    #: attribute here.
    tag_vocabulary = VALID_TAGS
    _schema = renderer.StandaloneContext._schema | Schema({
        # Who did what, by role: `idea` is whoever thought of the problem, `problem`
        # whoever wrote the statement, `solution` whoever wrote up the solution. All three
        # are optional, so a problem records only what is known -- absent and empty both
        # mean unrecorded. Note the volume-level `authors` in `contexts/hierarchy.py` is a
        # different thing, listing people across the whole volume.
        'authors': {
            Opt('idea'): [str],
            Opt('problem'): [str],
            Opt('solution'): [str],
        },
        'tags': [And(str, valid_tag)],
        # Editorial metadata a handful of problems carry. Nothing reads these yet, but the schema
        # admits no unknown key, so without them three problems fail to render at all rather than
        # merely being unannotated: `26/liquid-crane` (`difficulty`), `27/antifreeze` (`physics`,
        # `math`) and `27/half-g` (`similar`). `difficulty` and the `physics`/`math` pair look like
        # one idea before and after being split in two; `similar` points at a related problem id.
        # `tools/editor`'s audit page reads this: a list of check ids the problem opts out of,
        # for findings that are the point of the problem rather than a defect. `23/bats` and
        # `28/john-doe` have invented units on purpose; `23/grammar-nazi` is misspelled on purpose.
        Opt('audit'): {Opt('ignore'): [str]},
        Opt('difficulty'): int,
        Opt('physics'): int,
        Opt('math'): int,
        Opt('similar'): [str],
        # The problems this one's solution actually leans on, by id -- `napkin2` requires
        # `napkin1`, `thief-pro` requires `thief`. Not the same thing as `similar`, which is a
        # reader's suggestion and costs nothing if ignored: a `requires` is a dependency, so a
        # document holding this problem and not that one prints `??` where the crossref was.
        #
        # **It exists because position does not survive reuse.** The prose used to say "the
        # previous problem", which is a fact about one booklet and is false the moment the
        # problem is picked into a selection, a themed booklet or another volume -- and false
        # already in two places, since `napkin2` is problem 25 and calls problem 14 "previous".
        # `core/audit`'s `positional-reference` reports the shape; this is where the fix lands,
        # with the crossref pointing at the required problem's own label.
        #
        # An id and not a path, deliberately: a problem may be required across volumes, and
        # writing the volume in would be the same mistake one level up. That makes it the first
        # key in the corpus to assume ids are unique across a competition, which they are not
        # quite today -- `phys/takeoff` and `chem/spektrofoto` each name two different problems.
        Opt('requires'): [str],
    })


class CLIInterface(renderer.CLIInterface, ABC):
    """
    Jinja CLI interface
    """
    description = "dgs Jinja Náboj convertor"
    context_cls = NabojStandaloneContext

    #: Every file a Náboj problem may hold, and whether its equations are numbered.
    #:
    #: **A statement never numbers its equations and never labels them.** The number would be a
    #: cross-reference to the solution, which a contestant does not have in front of them during
    #: the competition, and a label nobody may point at is a number in the margin for nothing.
    #: A solution's equations are referenced by `[-@eq:…]` and need theirs.
    #:
    #: The answer files are listed although none of them carries a display today: they are part
    #: of the taxonomy, so the decision is recorded rather than left to the default, and
    #: `test_renderer` pins these keys to the module descriptor's two file lists so that a file
    #: added to the module cannot slip through without one.
    #:
    #: This is Náboj's rule and it is declared here rather than in core, for the reason
    #: `editor.yaml` and the audit's `audit: true` are per module: another module's files mean
    #: different things. Scholar's `text.md` is a lecture, where numbering an equation is right.
    equation_numbering = {
        'problem.md': False,
        'problem-extra.md': False,
        'solution.md': True,
        'answer.md': True,
        'answer-extra.md': True,
        'answer-also.md': True,
        'answer-interval.md': True,
    }

    #: Every file a Náboj problem may hold, and whether its figures carry a caption.
    #:
    #: The same taxonomy, because a caption is to a figure what a label is to an equation: it is
    #: what makes pandoc emit a `figure`, and so what gives the drawing a number that a
    #: `[-@fig:…]` can reach. **Only a solution captions**, and the other two say no for two
    #: different reasons.
    #:
    #: **A statement never captions its figures**, so they are never numbered -- and nobody
    #: wanted them to be, since of the 169 figure labels written in statements across the
    #: repository not one is referenced from anywhere.
    #:
    #: **Nor does an answer**, which is the same argument as `answer-literal`'s: an answer is a
    #: value, not a step in a derivation, and a drawing there *is* the answer rather than an
    #: illustration of it. Captioning it bought a number nothing references and an `Obrázok N.M:`
    #: with nothing after the colon, because 47 of the 49 answer figures pass no caption at all;
    #: and because the counter is per problem, a problem whose solution and answer both drew got
    #: two different figures both printed as `Obrázok 23.1`.
    #:
    #: **A solution always does**, including where the caption is empty. That is the half that
    #: buys something: a figure captioned in one language and not another is numbered in one
    #: booklet and not another, which is how `18/firework-bee/en` came to print `??` where its
    #: `sk` and `cs` siblings are fine.
    figure_captions = {
        'problem.md': False,
        'problem-extra.md': False,
        'solution.md': True,
        'answer.md': False,
        'answer-extra.md': False,
        'answer-also.md': False,
        'answer-interval.md': False,
    }


if __name__ == "__main__":
    CLIInterface().run()
