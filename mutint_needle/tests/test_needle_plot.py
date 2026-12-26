"""The needle plot's data, computed rather than stored.

Moved here with the code when the plot became its own component. Core cannot run these -- the
plot is not installed there -- so they run under an assembled project, `./mutint test
mutint_needle`, as every plugin's do.

`/stats` draws one needle per mutation call at `{coord, category, value}`. That list was
held in `StaticData` as a JSON blob, precomputed at import since long before there was a
rebuild registry, and it is now built by the request that renders it -- from three columns as
tuples rather than from every call as a model instance.

Two things are worth pinning and neither was tested before:

  * **the filter reaches it**, both halves. The frequency cutoff is SQL and the ignored-gene
    list is a set-subset test walked per row, and the plot has to agree with the count tables
    beside it on the same page or the page contradicts itself;
  * **the order is the sample order**, which is what makes the computed list comparable to
    the stored one it replaced rather than merely equivalent as a set.
"""

import shutil
import tempfile

from django.contrib.auth.models import User
from django.test import TestCase, override_settings

from mutint_common.constants import REQUEST_EXPERIMENT_ID
from mutint_experiment.models import (
    Experiment, Population,
)
from mutint_import import breseq_folder
from mutint_import.tests import breseq_fixture
from mutint_sample.tests.second_caller import SecondCallerMixin
from mutint_sample.models import (ReferenceSequences, Mutation, MutationCall,
                              Sample)
from mutint_needle.util import KINDS, get_needle_plot_data, needle_details, needle_legend, needle_plot_axis


class NeedlePlotTestCase(TestCase):
    """Its own fixture, deliberately.

    Subclassing `SummaryTestCase` would inherit its tests and run every one of them a second
    time under this name -- which has happened twice in this repo and is silent, because the
    duplicates pass.
    """

    def setUp(self):
        self.user = User.objects.create(username="needle", email="n@e.com", is_active=True)
        self.client.force_login(self.user)
        created = self.client.post(
            "/project/create/", {"name": "P", "experiment": "E"}).json()
        self.experiment = Experiment.objects.get(pk=created["experiment_id"])

        from mutint_import.gd_import import prepare_experiment_by_id
        self.context = prepare_experiment_by_id(self.experiment.id)

        self.first = self._sample(ale=1, flask=100)
        self.second = self._sample(ale=2, flask=100)

    def _sample(self, ale, flask):
        ale_row, _ = Population.objects.get_or_create(
            experiment=self.experiment, name=ale)
        return Sample.objects.create(
            population=ale_row, time_point=flask, name="1-1", is_clonal=True,
            source_name="%d-%d-1-1" % (ale, flask))

    def _mutation(self, mutation_type, position, gene):
        return Mutation.objects.create(
            experiment=self.experiment, mutation_type=mutation_type, start_position=position,
            sequence_change="A>T", protein_change="", gene=gene)

    def _observe(self, sample, mutation, frequency="1.0000"):
        return MutationCall.objects.create(
            sample=sample, mutation=mutation,
            present=True, frequency=frequency)

    def _filter(self, **fields):
        """The reader's filter, as a value rather than a stored row.

        This used to call `ensure_default_experiment_filter` and then `update()` an
        `AleExperimentFilter`, because an experiment created through the UI had no row until
        something rebuilt one. There is no row: a filter is a value the caller passes in.
        """
        from mutint_filter.view_filter import ViewFilter

        return ViewFilter.parse(min_freq=fields.get("min_cutoff"),
                                max_freq=fields.get("max_cutoff"),
                                genes=fields.get("ignored_genes"))

    def _needles(self):
        """What is drawn; the ids beside it are `needle_details`'s, tested on their own."""
        return [{key: point[key] for key in ("coord", "category", "value")}
                for point in get_needle_plot_data(self.experiment.id)]

    # ---- the shape -------------------------------------------------------------------
    def test_one_needle_per_call(self):
        """Per call, not per mutation: a mutation seen in two samples is two
        needles, which is what makes the plot's height mean anything."""
        shared = self._mutation("SNP", 150, gene="thrA")
        self._observe(self.first, shared)
        self._observe(self.second, shared)

        self.assertEqual([{'coord': '150', 'category': 'square', 'value': 1},
                          {'coord': '150', 'category': 'square', 'value': 1}],
                         self._needles())

    def test_the_coordinate_is_a_string(self):
        """`coord` is rendered into JavaScript by the template. It has always been a string
        and the plot's axis handling depends on it."""
        self._observe(self.first, self._mutation("DEL", 4321, gene="araB"))

        self.assertEqual([{'coord': '4321', 'category': 'triangle', 'value': 1}], self._needles())

    def test_a_multibase_substitution_is_not_a_gene_conversion(self):
        """Both are parallelograms; the color and the words are what tell them apart. A SUB
        that changes the length is an insertion or a deletion, which needs its record."""
        def sub(position, size, new_seq):
            mutation = self._mutation("SUB", position, gene="thrA")
            mutation.supplemental_data = Mutation.genome_diff_container(
                {"size": size, "new_seq": new_seq})
            mutation.save()
            return mutation

        for mutation in (sub(100, "2", "AC"), sub(200, "5", "A"),
                         self._mutation("CON", 300, gene="thrA")):
            self._observe(self.first, mutation)

        needles = self._needles()
        self.assertEqual({"100": "multibase", "200": "triangle", "300": "parallelogram"},
                         {n["coord"]: n["category"] for n in needles})
        self.assertNotEqual(KINDS["multibase"]["color"], KINDS["parallelogram"]["color"])
        # Only what is there, in the glyphs' order.
        self.assertEqual([("triangle", 1), ("multibase", 1), ("parallelogram", 1)],
                         [(e["key"], e["n"]) for e in needle_legend(needles)])

    def test_every_needle_can_be_described(self):
        """The box looks both ids up in the details, and a miss would be an empty box."""
        deletion = self._mutation("DEL", 100, gene="x" * 5000)
        Mutation.objects.filter(pk=deletion.pk).update(end_position=None, feature_length=50)
        self._observe(self.first, deletion, frequency="0.2500")
        self._observe(self.second, deletion)

        data = get_needle_plot_data(self.experiment.id)
        details = needle_details(self.experiment.id, data)

        self.assertEqual([0.25, 1.0], [point["frequency"] for point in data])
        self.assertEqual({self.first.id, self.second.id}, set(details["samples"]))
        mutation = details["mutations"][deletion.pk]
        self.assertEqual((100, 149), (mutation["start"], mutation["end"]))
        self.assertLess(len(mutation["gene"]), 200)

    def test_the_order_is_the_sample_order(self):
        """ALE 1's needle before ALE 2's, whatever order the rows were created in."""
        self._observe(self.second, self._mutation("INS", 900, gene="lacZ"))
        self._observe(self.first, self._mutation("MOB", 100, gene="thrA"))

        self.assertEqual(['100', '900'], [n['coord'] for n in self._needles()])

    def test_an_experiment_with_no_mutations_draws_nothing(self):
        self.assertEqual([], self._needles())

    # ---- the filter deliberately does not reach it -----------------------------------
    def test_it_is_not_filtered(self):
        """**`/stats` shows what the experiment holds, not what you are reading through.**

        It applied the shared experiment filter until that filter became a per-reader one, and
        the Overview and the needle plot are summaries of a dataset in the way the dashboard
        is -- so they were left out. Three tests stood here pinning that a frequency cutoff and
        an ignored-gene list reached this plot; they described a filter that no longer has a
        stored value to come from, and this is the property that replaced them.
        """
        self._observe(self.first, self._mutation("SNP", 150, gene="rrlA"), frequency="0.0100")
        self._observe(self.first, self._mutation("SNP", 250, gene="thrA"))

        self.assertEqual(['150', '250'], sorted(n['coord'] for n in self._needles()),
                         "the needle plot has started filtering")

    def test_it_takes_no_filter_argument(self):
        """Structural rather than incidental: there is no way to hand this one."""
        import inspect

        self.assertNotIn("view_filter",
                         inspect.signature(get_needle_plot_data).parameters)

    # ---- nothing is stored -----------------------------------------------------------
    def test_it_reflects_a_new_call_immediately(self):
        """`StaticData` was rebuilt through the 'static_data' rebuilder, so a new call
        appeared only once something marked it stale. There is no such window now, and that
        is the behavior the rebuilder was traded for."""
        self._observe(self.first, self._mutation("SNP", 150, gene="thrA"))
        self.assertEqual(1, len(self._needles()))

        self._observe(self.second, self._mutation("SNP", 250, gene="thrA"))
        self.assertEqual(2, len(self._needles()))


class NeedlePlotAxisTestCase(TestCase):
    """Which sequence the plot is about, and how long it is.

    The axis was a hardcoded `maxCoord: 5000000` -- roughly E. coli, wrong for anything else --
    while the points carried no sequence name, so a multi-contig reference drew every contig on
    top of itself. Both rendered a perfectly ordinary-looking plot of the wrong genome.
    """

    def setUp(self):
        self.user = User.objects.create(username="axis", email="a@e.com", is_active=True)
        self.drop = tempfile.mkdtemp()
        self.store = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.drop, True)
        self.addCleanup(shutil.rmtree, self.store, True)
        patcher = override_settings(MUTINT_STORE_DIR=self.store)
        patcher.enable()
        self.addCleanup(patcher.disable)

        breseq_fixture.write_sample(self.drop, "s1")
        breseq_folder.import_breseq_folders(
            self.drop, project_name="P", experiment_name="e", owner_name="axis")
        self.experiment = Sample.objects.get().experiment

    def test_the_length_comes_from_the_stored_reference(self):
        axis = needle_plot_axis(self.experiment.id)
        reference = ReferenceSequences.objects.get(experiment=self.experiment)
        entry = next(e for e in reference.seq_ids if e["id"] == axis["contig"])
        self.assertEqual(entry["length"], axis["length"])
        self.assertNotEqual(5000000, axis["length"])

    def test_it_names_the_contig_the_mutations_are_on(self):
        axis = needle_plot_axis(self.experiment.id)
        self.assertEqual(
            set(Mutation.objects.values_list("seq_id", flat=True)),
            {axis["contig"]})
        self.assertEqual([axis["contig"]], [e["id"] for e in axis["contigs"]])

    def test_the_data_is_scoped_to_that_contig(self):
        """Two contigs' positions on one unlabeled axis is a plot of nothing."""
        self.assertEqual([], get_needle_plot_data(self.experiment.id, contig="other"))
        self.assertTrue(get_needle_plot_data(
            self.experiment.id, contig=needle_plot_axis(self.experiment.id)["contig"]))

    def test_no_reference_leaves_the_length_unknown_rather_than_guessed(self):
        """The page then falls back to the data's own extent, which is still truer than a
        constant -- an experiment imported from bare .gd files has no reference at all."""
        ReferenceSequences.objects.filter(experiment=self.experiment).delete()
        axis = needle_plot_axis(self.experiment.id)
        self.assertIsNone(axis["length"])
        self.assertIsNotNone(axis["contig"])

    def test_an_experiment_with_no_mutations_still_names_its_reference_sequence(self):
        """The sequences come from the reference, so they are known whether or not anything
        was found on them -- and an empty axis over the right genome is an answer."""
        MutationCall.objects.all().delete()
        axis = needle_plot_axis(self.experiment.id)
        self.assertIsNotNone(axis["contig"])
        self.assertEqual([0], [e["count"] for e in axis["contigs"]])

    def test_with_neither_a_reference_nor_mutations_there_is_nothing_to_name(self):
        MutationCall.objects.all().delete()
        ReferenceSequences.objects.filter(experiment=self.experiment).delete()
        axis = needle_plot_axis(self.experiment.id)
        self.assertIsNone(axis["contig"])
        self.assertEqual([], axis["contigs"])


class ContigPickerTestCase(TestCase):
    """A multi-contig reference offers every one of its sequences, longest first.

    The plot draws one sequence, and that sequence used to be decided for the reader: the
    contig with the most calls was hardcoded as the answer rather than as the default,
    so a plasmid's mutations were on no page in the product at all. The page said which contig
    it was drawing, which made the omission visible without making it fixable.

    Two rules meet here and are tested apart, because a fixture where they agree would pass
    under either: the *list* is every sequence the reference has, mutations or none, and the
    *default* is the longest of them rather than the busiest.
    """

    #: Deliberately more mutations on the short sequence than on the long one: the default is
    #: the longest, and a fixture where the two rules agree would pass under either.
    GD_TEXT = ("#=GENOME_DIFF\t1.0\n"
               "#=REFSEQ\ttest_ref\n"
               "SNP\t1\t.\tchrom\t100\tA\tgene_name=thrA\tfrequency=1\n"
               "SNP\t2\t.\tplasmid\t40\tT\tgene_name=bla\tfrequency=1\n"
               "DEL\t3\t.\tplasmid\t60\t5\tgene_name=tet\tfrequency=0.5\n")

    def setUp(self):
        self.user = User.objects.create(username="picker", email="p@e.com", is_active=True)
        self.drop = tempfile.mkdtemp()
        self.store = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.drop, True)
        self.addCleanup(shutil.rmtree, self.store, True)
        patcher = override_settings(MUTINT_STORE_DIR=self.store)
        patcher.enable()
        self.addCleanup(patcher.disable)

        breseq_fixture.write_sample(
            self.drop, "s1",
            sequences=[("chrom", breseq_fixture.SEQUENCE_A),
                       ("plasmid", breseq_fixture.SEQUENCE_B)],
            gd_text=self.GD_TEXT)
        breseq_folder.import_breseq_folders(
            self.drop, project_name="P", experiment_name="e", owner_name="picker")
        self.experiment = Sample.objects.get().experiment

    def test_every_sequence_is_offered_longest_first(self):
        axis = needle_plot_axis(self.experiment.id)

        self.assertEqual([("chrom", 1), ("plasmid", 2)],
                         [(e["id"], e["count"]) for e in axis["contigs"]])

    def test_the_default_is_the_longest_sequence_not_the_busiest(self):
        """The chromosome is what somebody opening an experiment means by "the genome". A
        small plasmid under strong selection can carry more mutations than it, and the page
        opening on the plasmid would be a surprise about the reference dressed up as a fact
        about the data. Length is a property of the reference; a count moves with the data."""
        axis = needle_plot_axis(self.experiment.id)

        self.assertEqual("chrom", axis["contig"])
        self.assertEqual(2, max(e["count"] for e in axis["contigs"]),
                         "the busiest sequence is the one not chosen")
        self.assertEqual(1, dict(
            (e["id"], e["count"]) for e in axis["contigs"])[axis["contig"]])

    def test_each_offered_contig_carries_its_own_length(self):
        """The axis has to change with the contig, or a 4.6 Mb chromosome's scale is used to
        draw a plasmid and every mutation lands in the leftmost pixel -- which is the fault
        the hardcoded 5 Mb axis had, one level down."""
        axis = needle_plot_axis(self.experiment.id)

        lengths = {e["id"]: e["length"] for e in axis["contigs"]}
        self.assertEqual(len(breseq_fixture.SEQUENCE_A), lengths["chrom"])
        self.assertEqual(len(breseq_fixture.SEQUENCE_B), lengths["plasmid"])

    def test_choosing_a_contig_moves_the_axis_and_the_data(self):
        axis = needle_plot_axis(self.experiment.id, "plasmid")

        self.assertEqual("plasmid", axis["contig"])
        self.assertEqual(len(breseq_fixture.SEQUENCE_B), axis["length"])
        self.assertEqual(
            ["40", "60"],
            sorted(point["coord"] for point in
                   get_needle_plot_data(self.experiment.id, axis["contig"])))

    def test_an_unknown_contig_falls_back_to_the_default(self):
        """A hand-typed or stale name draws the default rather than an empty plot: the
        picker is a view control, not an identity, and an empty plot of a contig that does
        not exist is indistinguishable from one that has no mutations."""
        axis = needle_plot_axis(self.experiment.id, "no-such-contig")

        self.assertEqual("chrom", axis["contig"])

    def test_a_sequence_with_no_mutations_is_still_offered(self):
        """Its plot is an empty axis, which is an answer -- the reader asked what is on the
        plasmid and the page says nothing is. Left out of the menu it would be
        indistinguishable from a sequence this reference does not have, and the count beside
        the name is what tells those apart."""
        MutationCall.objects.filter(mutation__seq_id="plasmid").delete()

        axis = needle_plot_axis(self.experiment.id)

        self.assertEqual([("chrom", 1), ("plasmid", 0)],
                         [(e["id"], e["count"]) for e in axis["contigs"]])
        self.assertEqual(
            [], get_needle_plot_data(self.experiment.id, "plasmid"))

    def test_a_contig_the_reference_does_not_have_is_offered_last(self):
        """A mutation can name a contig the stored reference does not list. It has no length,
        so it sorts below everything that does -- but dropping it would leave mutations the
        experiment holds on no axis at all."""
        Mutation.objects.filter(seq_id="plasmid").update(seq_id="contig9")

        axis = needle_plot_axis(self.experiment.id)

        self.assertEqual(["chrom", "plasmid", "contig9"],
                         [e["id"] for e in axis["contigs"]])
        self.assertIsNone(axis["contigs"][-1]["length"])

    def test_the_page_renders_the_chosen_contig(self):
        self.client.force_login(self.user)
        self.experiment.project.user = self.user
        self.experiment.project.save()

        # follow=True: `/stats` is an APPEND_SLASH redirect, as every other test of this
        # page has to do too.
        response = self.client.get(
            "/stats?experiment_id=%s&contig=plasmid" % self.experiment.id,
            follow=True)

        self.assertEqual(200, response.status_code)
        body = response.content.decode()
        self.assertIn("contig_picker", body)
        self.assertIn("contig=plasmid", body)
        # The picker's links carry the parameter *name* from core's request_vocabulary
        # context processor rather than as a literal. A panel rendered without a request
        # gets no context processors, so that name would come out empty and every contig
        # link would silently drop the experiment -- while `contig=plasmid` above still
        # passed.
        self.assertIn("?%s=%s&amp;" % (REQUEST_EXPERIMENT_ID, self.experiment.id), body)

    def test_the_picker_carries_the_treatment_the_reader_arrived_with(self):
        """The plot is experiment-wide, and the links keep `?treatment=` for the same reason
        they keep `?population=`: the rest of the page was narrowed by it."""
        self.client.force_login(self.user)
        self.experiment.project.user = self.user
        self.experiment.project.save()
        response = self.client.get(
            "/stats?experiment_id=%s&treatment=glucose&population=1" % self.experiment.id,
            follow=True)
        body = response.content.decode()
        self.assertIn("&amp;treatment=glucose&amp;contig=", body)
        self.assertIn("&amp;population=1&amp;", body)


class NothingIsStoredTestCase(TestCase):
    """The plot is computed by the request that draws it, and this is what says so.

    It was `mutint_stats.StaticData`, a JSON blob kept current by a registered rebuilder. Both
    halves of that arrangement are gone, and the two assertions here are what is left of two
    tests in mutint-core that could no longer be written there: core cannot import the plot,
    and the plot's own repository is the only place both it and the Overview's counts can be
    read in one process.
    """

    def setUp(self):
        # The User first: `find_user` prompts on stdin for a name nothing matches, which
        # under the test runner is an EOFError from inside the importer.
        self.user = User.objects.create(username="stored", email="s@e.com", is_active=True)
        self.drop = tempfile.mkdtemp()
        self.store = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.drop, True)
        self.addCleanup(shutil.rmtree, self.store, True)
        patcher = override_settings(MUTINT_STORE_DIR=self.store)
        patcher.enable()
        self.addCleanup(patcher.disable)

        breseq_fixture.write_sample(self.drop, "s1")
        breseq_folder.import_breseq_folders(
            self.drop, project_name="P", experiment_name="e", owner_name="stored")
        self.experiment = Sample.objects.get().experiment

    def test_a_new_call_is_visible_with_nothing_rebuilt(self):
        """The property the removal bought: no marking, no rebuilding, nobody asked."""
        before = len(get_needle_plot_data(self.experiment.id))

        mutation = Mutation.objects.filter(
            experiment=self.experiment).first()
        sample = Sample.objects.get()
        MutationCall.objects.create(
            mutation=Mutation.objects.create(
                experiment=self.experiment,
                seq_id=mutation.seq_id,
                start_position=4321, mutation_type="SNP", sequence_change="A>C",
                gene="thrA", protein_change="", annotation={}, supplemental_data=Mutation.genome_diff_container({})),
            sample=sample, present=True, frequency="1.0")

        self.assertEqual(before + 1,
                         len(get_needle_plot_data(self.experiment.id)))

    def test_the_plot_and_the_overview_counts_agree(self):
        """The needles and the bar's N are drawn on one page from the same rows, so this
        catches either half growing a cache or a rule of its own."""
        self.client.force_login(self.experiment.project.user)
        needle = get_needle_plot_data(self.experiment.id)
        page = self.client.get("/stats/?experiment_id=%d" % self.experiment.id)

        self.assertTrue(needle)
        self.assertEqual(page.context["count_bar"]["n"], len(needle))


class PanelRegistrationTestCase(TestCase):
    """What this component contributes, which is one panel and no page.

    Worth pinning because the whole of it happens in `AppConfig.ready()`: a typo in the
    template name or the panel silently not registering both read as "the Overview has no
    plot", which is also what an uninstalled component looks like.
    """

    def test_the_panel_is_registered_against_this_app(self):
        from mutint_common.panel_registry import get_overview_panels

        mine = [p for p in get_overview_panels() if p["app"] == "mutint_needle"]

        self.assertEqual(1, len(mine), get_overview_panels())
        self.assertEqual("needle/panel.html", mine[0]["template"])
        self.assertEqual("Mutation Needle Plot", mine[0]["title"])

    def test_the_registered_template_exists(self):
        """A registered template that is not there renders nothing and logs a warning, which
        is the right posture for a page of many components and a poor way to find out."""
        from django.template.loader import get_template

        self.assertTrue(get_template("needle/panel.html"))


class SecondCallerTestCase(SecondCallerMixin, TestCase):
    setUp = NeedlePlotTestCase.setUp
    _sample = NeedlePlotTestCase._sample

    def answers(self):
        if not MutationCall.objects.exists():
            for position, sample in ((100, self.first), (100, self.second), (200, self.first)):
                mutation, _ = Mutation.objects.get_or_create(
                    experiment=self.experiment, mutation_type="SNP", start_position=position,
                    sequence_change="A>T", gene="thrA")
                MutationCall.objects.create(sample=sample, mutation=mutation, present=True,
                                            frequency=1.0)
        return get_needle_plot_data(self.experiment.id)
