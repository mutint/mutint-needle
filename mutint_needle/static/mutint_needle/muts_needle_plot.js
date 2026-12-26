/**
 * The needle plot on /stats, drawing an experiment's mutations along a genome axis.
 *
 * Created by dgosting on 6/24/16; the axis was made to describe the actual reference later.
 * It used to hardcode `maxCoord: 5000000` -- roughly E. coli, and simply wrong for any other
 * genome -- while the points it was given carried no sequence name, so a multi-contig
 * reference drew every contig on top of itself. Neither failed loudly: the plot rendered, it
 * was just not about this genome. The axis now comes from the reference, and the server sends
 * one sequence's points (mutint_needle/util.py `needle_plot_axis`), chosen by the reader from
 * the picker above the plot.
 *
 * The vendored library draws every head as a circle and its legend inside the plot. Both are
 * replaced here rather than in the library: the heads become mutint-core's glyphs, copied from
 * the sprite the panel includes, and the legend is the panel's own HTML above the plot.
 */
var NEEDLE_PLOT = NEEDLE_PLOT || (function () {
    var _data = [];
    var _axis = {};
    var _legend = [];
    var _details = { mutations: {}, samples: {} };

    /** The largest coordinate in the data, as a last resort for the axis. */
    function largestCoordinate(data) {
        var max = 0;
        for (var i = 0; i < data.length; i++) {
            var coord = parseInt(data[i].coord, 10);
            if (!isNaN(coord) && coord > max) { max = coord; }
        }
        // A little room past the rightmost mutation, so it is not drawn on the axis itself.
        return Math.ceil(max * 1.02) || 1;
    }

    /** Each head as its kind's glyph. A copy of the symbol's shape rather than a <use>, which
     * would be a shadow tree per needle; it keeps the circle's class and datum, which are
     * what the library's range selection reads. A glyph's box is 16 wide with a circle of
     * radius 6 in it, so r / 6 draws it at the size the circle was. */
    function drawGlyphs(kinds) {
        var shapes = {};
        _legend.forEach(function (kind) {
            var symbol = document.getElementById("glyph-" + kind.glyph);
            shapes[kind.key] = symbol && symbol.firstElementChild;
        });
        d3.select("#plot").selectAll("circle.needle-head").each(function (d) {
            var shape = shapes[d.category];
            if (!shape) { return; }
            var glyph = document.importNode(shape, true);
            var scale = Number(this.getAttribute("r")) / 6;
            glyph.setAttribute("class", "needle-head");
            glyph.setAttribute("data-scale", scale);
            // A style, not an attribute: the library's `.selected` rule would repaint an
            // attribute light blue, and the color is what says which kind this is.
            glyph.style.fill = kinds[d.category].color;
            glyph.setAttribute("stroke", "#333");
            glyph.setAttribute("vector-effect", "non-scaling-stroke");
            this.parentNode.replaceChild(glyph, this);
            d3.select(glyph).datum(d);
        });
    }

    /** Give each needle the call it was drawn from. The library copies out the four fields it
     * draws and drops a position below 1, so the calls are matched by order past those. */
    function keepCalls() {
        var drawn = _data.filter(function (call) { return parseInt(call.coord, 10) > 0; });
        d3.select("#plot").selectAll(".needle-line").each(function (d, i) { d.call = drawn[i]; });
    }

    function line(box, label, words) {
        if (!words) { return; }
        var row = document.createElement("div");
        row.textContent = label + ": " + words;
        box.appendChild(row);
    }

    /** What the box says of one needle: the lines mutint-genome's box has, in its order. */
    function describe(tip, call) {
        var m = _details.mutations[call.mutation];
        tip.textContent = "";
        if (!m) { return; }
        var head = document.createElement("div");
        head.className = "needle-tip-head";
        head.textContent = m.type + (m.change ? " " + m.change : "");
        tip.appendChild(head);
        line(tip, "Position", (m.seq_id ? m.seq_id + ":" : "") + m.start.toLocaleString()
            + (m.end > m.start ? "–" + m.end.toLocaleString() : ""));
        line(tip, "Gene", m.gene);
        line(tip, "Product", m.product);
        var sample = _details.samples[call.sample];
        line(tip, "Sample", sample && sample + (call.frequency !== null && call.frequency < 1
            ? " " + Math.round(call.frequency * 1000) / 10 + "%" : ""));
    }

    /** The box: over a needle while the pointer is on it, and held there by a click until the
     * next click elsewhere or Escape. Returns what closes it. */
    function connectBox() {
        var panel = document.getElementById("needle-panel");
        var plot = document.getElementById("plot");
        var tip = document.getElementById("needle-tip");
        var pinned = null;

        function headOf(event) {
            var target = event.target;
            return target.classList && target.classList.contains("needle-head") ? target : null;
        }
        /** Beside the needle's head rather than the pointer, on its left where the right has
         * no room, so that where it is says which needle it is about. */
        function show(head) {
            describe(tip, d3.select(head).datum().call);
            tip.hidden = false;
            var origin = panel.getBoundingClientRect(), box = head.getBoundingClientRect();
            var left = box.right - origin.left + 8;
            if (left + tip.offsetWidth > panel.clientWidth) {
                left = box.left - origin.left - tip.offsetWidth - 8;
            }
            tip.style.left = Math.max(0, left) + "px";
            tip.style.top = (box.top - origin.top) + "px";
        }
        function close() {
            if (pinned) { pinned.classList.remove("pinned"); }
            pinned = null;
            tip.classList.remove("pinned");
            tip.hidden = true;
        }
        plot.addEventListener("mouseover", function (event) {
            var head = headOf(event);
            if (!head || pinned) { return; }
            if (head.parentNode.lastChild !== head) { head.parentNode.appendChild(head); }
            show(head);
        });
        plot.addEventListener("mouseout", function (event) {
            if (headOf(event) && !pinned) { tip.hidden = true; }
        });
        // Taken before the library sees it, which would start selecting a range.
        plot.addEventListener("mousedown", function (event) {
            var head = headOf(event);
            if (!head) { return; }
            event.stopPropagation();
            event.preventDefault();
            var again = head === pinned;
            close();
            if (again) { return; }
            pinned = head;
            head.classList.add("pinned");
            tip.classList.add("pinned");
            show(head);
        }, true);
        document.addEventListener("mousedown", function (event) {
            if (pinned && !headOf(event) && !tip.contains(event.target)) { close(); }
        }, true);
        document.addEventListener("keydown", function (event) {
            if (event.key === "Escape") { close(); }
        });
        return close;
    }

    /** Place every needle whose kind is not in `hidden`, and take the others off the plot,
     * line and head together. Needles at one position stand on each other, so hiding one
     * lowers those above it: the heights are recomputed here over what is showing. The axis
     * does not move, so a hidden kind changes nothing about the needles beside it. */
    function place(instance, hidden) {
        var x = instance.x, y = instance.y;
        var plot = d3.select("#plot");
        var heights = {};
        // The library gives a needle's line and its head one datum, and lists the lines in
        // the order the needles were stacked.
        plot.selectAll(".needle-line").each(function (d) {
            d.hidden = !!hidden[d.category];
            if (!d.hidden) {
                d.stickHeight = heights[d.coord] || 0;
                heights[d.coord] = d.stickHeight + d.value;
            }
            this.style.display = d.hidden ? "none" : "";
            // To the head's centre, behind it: a bowtie has nothing at its foot to stand on.
            this.setAttribute("y1", y(d.stickHeight + d.value));
            this.setAttribute("y2", y(d.stickHeight));
        });
        plot.selectAll(".needle-head").each(function (d) {
            this.style.display = d.hidden ? "none" : "";
            this.setAttribute("transform", "translate(" + x(d.coord) + ","
                + y(d.stickHeight + d.value) + ") scale(" + this.getAttribute("data-scale")
                + ") translate(-8,-8)");
        });
    }

    /** The vertical axis in whole numbers: it counts mutations, and the library's own ticks
     * fall on halves when the tallest needle is short. */
    function countAxis(instance) {
        var top = instance.y.domain()[1];
        d3.select("#plot .y-axis").call(d3.svg.axis().scale(instance.y).orient("left")
            .ticks(Math.max(1, Math.min(10, Math.floor(top)))).tickFormat(d3.format("d")));
    }

    /** The panel's legend: a press hides a kind, and a selected range sets the counts. */
    function connectLegend(instance, closeBox) {
        var box = document.getElementById("needle-legend");
        if (!box) { return; }
        var hidden = {};
        var entries = Array.prototype.slice.call(box.querySelectorAll("[data-kind]"));
        entries.forEach(function (entry) {
            entry.addEventListener("click", function () {
                var kind = entry.getAttribute("data-kind");
                hidden[kind] = !hidden[kind];
                entry.setAttribute("aria-pressed", String(!hidden[kind]));
                closeBox();
                place(instance, hidden);
            });
        });
        function count(selection) {
            var range = document.getElementById("needle-selection");
            var any = selection.coords[1] > selection.coords[0];
            range.textContent = !any ? "" : "Selected " + Math.round(selection.coords[0]).toLocaleString() + "–"
                + Math.round(selection.coords[1]).toLocaleString() + ": " + selection.selected.length
                + (selection.selected.length === 1 ? " mutation" : " mutations");
            // An empty range is still a range: it holds none of anything.
            var counts = any ? selection.categCounts : instance.totalCategCounts;
            entries.forEach(function (entry) {
                entry.querySelector("[data-role=count]").textContent =
                    counts[entry.getAttribute("data-kind")] || 0;
            });
        }
        instance.on("needleSelectionChange", count);
        instance.on("needleSelectionChangeEnd", count);
    }

    return {
        init: function (mutationData, axis, legend, details) {
            _legend = legend || [];
            _details = details || _details;
            _data = mutationData || [];
            _axis = axis || {};
        },
        create_muts_needle_plot: function () {
            var yourDiv = document.getElementById('plot');
            var mutneedles = require("muts-needle-plot");
            // The reference's own length when there is a stored reference, and otherwise the
            // data's own extent -- which is still a truer axis than a constant, and is what an
            // experiment imported from bare .gd files with no reference gets.
            var maxCoord = _axis.length || largestCoordinate(_data);
            var kinds = {}, colors = {};
            _legend.forEach(function (kind) {
                kinds[kind.key] = kind;
                colors[kind.key] = kind.color;
            });
            // The library draws its legend from its constructor, and again on every selection
            // through this global, which its drawLegend would have set.
            mutneedles.prototype.drawLegend = function () {};
            window.verticalLegend = function () {};
            var instance = new mutneedles({
                maxCoord: maxCoord,
                minCoord: 0,
                targetElement: yourDiv,
                mutationData: _data,
                colorMap: colors,
                legends: {
                    x: _axis.contig ? ("Position on " + _axis.contig) : "Position",
                    y: "Number of Recorded Mutations"
                }
            });
            // The library's box for a selected range, which it floats over the needles.
            instance.selectionTip.show = instance.selectionTip.hide = function () {};
            keepCalls();
            drawGlyphs(kinds);
            place(instance, {});
            countAxis(instance);
            connectLegend(instance, connectBox());
            return instance;
        }
    };
}());
