"""The needle plot's data and its axis.

Both were `mutint_stats.util` functions until this became its own component. Nothing about
them changed in the move except the two paragraphs of docstring that described where they
lived; they read core's models through `mutint_sample`, as any plugin's derivation does.
"""

from collections import Counter

from django.db.models import Count

from mutint_common.glyphs import (
    BAR_CATEGORIES, GLYPHS, PARALLELOGRAM, bar_category, glyph_for, size_change,
)
from mutint_experiment.ordering import sample_order
from mutint_sample.models import Mutation
from mutint_sample.util import get_evolved_call_queryset, get_ordered_sample_dict

#: The order `filter_mutation_calls` returns rows in. Kept here so the computed needle
#: plot is element-for-element what the stored one was, rather than the same points shuffled.
ROW_ORDER = sample_order("sample__")

#: The GenomeDiff record by its path in `supplemental_data`; `size_change` reads two keys of it.
_RECORD = "mutation__supplemental_data__%s__%s" % (Mutation.COMPONENT, Mutation.GENOME_DIFF)

#: The parallelogram is the one glyph drawn in two colors: a multibase substitution takes the
#: small indels' and a gene conversion or integration the structural one. So it is two kinds
#: here, each with its own words.
MULTIBASE = "multibase"


def _kinds():
    """`{kind: {key, glyph, color, words}}` in legend order: core's glyphs, each in the color
    of the count plots' category it belongs to."""
    colors = {key: color for key, _, _, color in BAR_CATEGORIES}
    kinds = {}
    for glyph, words in GLYPHS:
        if glyph == PARALLELOGRAM:
            kinds[MULTIBASE] = {"key": MULTIBASE, "glyph": glyph,
                                "color": colors[bar_category(glyph, "SUB")],
                                "words": "Multibase substitution"}
            words = "Gene conversion or integration"
        kinds[glyph] = {"key": glyph, "glyph": glyph,
                        "color": colors[bar_category(glyph)], "words": words}
    return kinds


KINDS = _kinds()


def needle_legend(data):
    """The kinds present in `get_needle_plot_data`'s answer, in legend order, each with its
    glyph, color, words and number of calls `n`. The page draws the legend from it and the
    script takes every needle head's shape and color from it, so the two cannot differ."""
    counts = Counter(point["category"] for point in data)
    return [dict(kind, n=counts[key]) for key, kind in KINDS.items() if counts[key]]


def needle_plot_axis(experiment_id, contig=None):
    """Which sequence the needle plot draws, how long it is, and what else it could draw.

    The plot had **no idea what genome it was describing**. Its axis was a hardcoded
    `maxCoord: 5000000` in `muts_needle_plot.js` -- roughly E. coli, and wrong for anything
    else -- and `get_needle_plot_data` emitted a bare `coord` with no `seq_id`, so on a
    multi-contig reference every contig's positions were plotted on top of each other on one
    axis. Both failed silently: the plot rendered, it was simply not about this genome.

    One sequence at a time is the honest fix. The alternative -- laying contigs end to end on a
    concatenated axis -- needs offsets the reader cannot see and turns every coordinate into
    one that matches nothing in the tables.

    **Which one is the reader's to choose**, and that half was missing: one contig was
    hardcoded as the answer rather than as the default, so a plasmid's mutations were on no
    page in the product. `contig` is what the reader asked for, and an unrecognized one falls
    back to the default rather than drawing an empty plot -- the same posture
    `breseq_table._selected_sample` takes with a sample id that its own filters exclude.

    Returns `{contig, length, contigs}`. `contigs` is every sequence the plot could draw,
    longest first, each carrying its own `count` and `length` -- the list the picker is built
    from, and the reason there is no separate count of it to disagree with.

    **The default is the longest sequence, not the busiest.** Those are usually the same and
    the difference matters when they are not: the chromosome is what somebody opening an
    experiment means by "the genome", while a small plasmid under strong selection can
    outnumber it and would then be what the page opened on. Length is a property of the
    reference; a mutation count is a property of this experiment's data, and it moves.

    **A sequence with no mutations is offered too.** It draws an empty axis, which is an
    answer -- the reader asked what is on the plasmid and the plot says nothing is. Left out,
    it is indistinguishable from a sequence the reference does not have. Its entry carries
    `count` 0, so the menu says which is which without a sentence beside it.

    `length` is None only when the experiment has no stored reference, and the plot then falls
    back to the largest coordinate it was given, which is still a better axis than a constant.
    That is also the one case where the sequences are not known independently of the
    mutations, so the list is what the mutations name and the busiest is the default.
    """
    from mutint_sample.models import ReferenceSequences

    counts = {row["mutation__seq_id"]: row["n"]
              for row in (get_evolved_call_queryset(experiment_id)
                          .values("mutation__seq_id")
                          .annotate(n=Count("id")))
              if row["mutation__seq_id"]}

    lengths = {}
    try:
        reference = ReferenceSequences.objects.get(experiment_id=experiment_id)
    except ReferenceSequences.DoesNotExist:
        reference = None
    if reference:
        for entry in reference.seq_ids or []:
            lengths[entry.get("id")] = entry.get("length")

    # The reference says what sequences there are; the mutations can only add to that, and a
    # contig named by a mutation but absent from the reference is a state worth still being
    # able to plot rather than one to drop silently.
    names = set(lengths) | set(counts)

    contigs = [{"id": name,
                "count": counts.get(name, 0),
                "length": lengths.get(name)}
               # Longest first, so the chromosome leads and the plasmids follow it. With no
               # stored reference every length is None and this degrades to busiest first,
               # which is the most the data alone can say. The name is the final tie-break, or
               # two equal contigs swap places between page loads and the default becomes
               # whichever the database felt like.
               for name in sorted(names, key=lambda n: (-(lengths.get(n) or 0),
                                                        -counts.get(n, 0), n))]

    ids = [entry["id"] for entry in contigs]
    chosen = contig if contig in ids else (ids[0] if ids else None)

    return {"contig": chosen,
            "length": lengths.get(chosen),
            "contigs": contigs}


def get_needle_plot_data(experiment_id, contig=None):
    """`{coord, category, value}` per mutation call, computed now. `category` is a key of
    `KINDS`: the mutation's glyph, with multibase substitutions told apart. `mutation`,
    `sample` and `frequency` are what the box over a needle looks up in `needle_details`.

    **Nothing is stored.** `StaticData` held this as a JSON blob kept current through the
    `static_data` rebuilder, and it was the oldest cache on the page -- precomputed at import
    since long before the rebuild registry existed. Reading three columns as tuples instead of
    instantiating the rows costs 0.05s on the largest experiment in the dev database, 52 139
    calls, against 3.38s for the model-instance path above.

    That number is what removes the failure mode the `ensure_fresh` here existed for. `/stats`
    renders this *and* `get_experiment_summary` from the same mutations, and while both were
    stored they could disagree in the same viewport -- one refreshed, the other stale. Neither
    is stored now and both read `get_mutation_call_queryset`, so they cannot.

    Ordered, and deliberately: the plot does not care, but "the same points in a different
    order" is a difference a reader would have to rule out by hand every time this is compared
    against the reference implementation, and the sort is free at this size.

    **Unfiltered.** It applied the shared experiment filter until that filter became a
    per-reader one, and `/stats` is not one of the pages that honours it -- this is a summary of
    what the experiment holds, like the dashboard, rather than a table you are reading through.
    """
    queryset = get_evolved_call_queryset(experiment_id)
    if contig:
        # Scoped to one contig, because `coord` carries no sequence name and two contigs'
        # positions on one axis is a plot of nothing. See `needle_plot_axis`.
        queryset = queryset.filter(mutation__seq_id=contig)
    rows = queryset.order_by(*ROW_ORDER).values_list(
        "mutation__start_position", "mutation__mutation_type", "mutation__snp_type",
        "mutation__mutation_category", _RECORD + "__size", _RECORD + "__new_seq",
        "mutation_id", "sample_id", "frequency",
    ).iterator(chunk_size=2000)

    data = []
    for (position, mutation_type, snp_type, category, size, new_seq,
         mutation, sample, frequency) in rows:
        glyph = glyph_for(mutation_type, snp_type, category,
                          size_change({"size": size, "new_seq": new_seq}))
        kind = MULTIBASE if mutation_type == "SUB" and glyph == PARALLELOGRAM else glyph
        data.append({'coord': str(position), 'category': kind, 'value': 1,
                     'mutation': mutation, 'sample': sample,
                     'frequency': None if frequency is None else float(frequency)})
    return data


#: The types whose length is an extent on the reference, as mutint-genome has them.
_SPAN_TYPES = frozenset(("DEL", "AMP", "INV", "CON"))

#: A large deletion names every gene it removes, up to thousands of characters of them.
_MAX_TEXT = 160


def _short(text):
    text = text or ""
    return text if len(text) <= _MAX_TEXT else text[:_MAX_TEXT].rstrip(", ") + "…"


def needle_details(experiment_id, data):
    """What the box over a needle says, for the calls in `get_needle_plot_data`'s answer:
    `{"mutations": {id: {...}}, "samples": {id: label}}`. The fields are the ones
    mutint-genome's box shows. Kept apart from the points because a mutation is described
    once however many samples carry it."""
    mutations = {}
    rows = Mutation.objects.filter(id__in={point["mutation"] for point in data}).values_list(
        "id", "mutation_type", "sequence_change", "seq_id", "start_position", "end_position",
        "feature_length", "gene", "product")
    for pk, kind, change, seq_id, start, end, length, gene, product in rows.iterator(chunk_size=2000):
        if end is None and kind in _SPAN_TYPES and length:
            end = start + length - 1
        mutations[pk] = {"type": kind, "change": _short(change), "seq_id": seq_id or "",
                         "start": start, "end": max(start, end or start),
                         "gene": _short(gene), "product": _short(product)}
    carrying = {point["sample"] for point in data}
    samples = {pk: sample.label for pk, sample in get_ordered_sample_dict(experiment_id).items()
               if pk in carrying}
    return {"mutations": mutations, "samples": samples}
