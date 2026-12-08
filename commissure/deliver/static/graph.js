/* Core Cytoscape graph view (`window.CommissureGraph`).
 * Loaded automatically after `cytoscape.min.js` (`render_page` scripts or `Interface.scripts`).
 * Draws every `.graph-view[data-graph]` from the inline JSON `commissure.patterns.graph_view`
 * writes, on load and after an htmx swap. Colors come from the `--chart-*` and `--brand-*`
 * tokens in `report.css` (or `brand/brand.css`).
 *
 * Above `data-max-nodes` the first view shows the most connected nodes; search or a click
 * focuses one node's neighborhood. Unresolved targets start hidden. Edge evidence is text the
 * recipe supplied; the panel says core does not check it.
 */
(function () {
  "use strict";

  var FALLBACK_CAT = [
    "#005ea2", "#5a9bdc", "#b9530f", "#e8894a",
    "#842a64", "#c6669f", "#1dc6a6", "#6e65c2"
  ];
  var LIST_LIMIT = 40;
  var LABEL_ALL_BELOW = 80;
  var LABEL_TOP = 30;

  function token(name, fallback) {
    var val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    if (val.indexOf("var(") === 0) {
      var inner = val.slice(4, -1).split(",")[0].trim();
      val = getComputedStyle(document.documentElement).getPropertyValue(inner).trim();
    }
    return val || fallback;
  }

  function el(tag, attrs, text) {
    var node = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "className") {
        node.className = attrs[k];
      } else {
        node.setAttribute(k, attrs[k]);
      }
    });
    if (text != null) {
      node.textContent = text;
    }
    return node;
  }

  function plural(n, one, many) {
    return n.toLocaleString() + " " + (n === 1 ? one : many);
  }

  function countBy(list, key) {
    var out = {};
    list.forEach(function (x) {
      out[x[key]] = (out[x[key]] || 0) + 1;
    });
    return out;
  }

  function byCount(counts) {
    return Object.keys(counts).sort(function (a, b) {
      return counts[b] - counts[a] || a.localeCompare(b);
    });
  }

  function init(root) {
    if (root.__commissureGraph || typeof cytoscape === "undefined") {
      return;
    }
    var source = document.getElementById(root.getAttribute("data-graph"));
    if (!source) {
      return;
    }
    var data;
    try {
      data = JSON.parse(source.textContent);
    } catch (err) {
      root.textContent = "The graph data could not be read.";
      return;
    }
    var nodes = data.nodes || [];
    var edges = data.edges || [];
    var maxNodes = parseInt(root.getAttribute("data-max-nodes"), 10) || 300;

    // Colors: entity kinds take the categorical palette in order of size, one slot from
    // each hue pair first (1, 3, 5, 7, then 2, 4, 6, 8); documents take the neutral
    // remainder; kinds past the palette take the soft ink.
    var ink = token("--brand-ink", "#1b1b1b");
    var inkSoft = token("--brand-ink-soft", "#565c65");
    var sheet = token("--brand-sheet", "#ffffff");
    var line = token("--brand-control-border", "#71767a");
    var primary = token("--brand-primary", "#005ea2");
    var rest = token("--chart-cat-rest", "#b8bfc7");
    var entityKinds = byCount(countBy(nodes.filter(function (n) {
      return n.group === "entity";
    }), "kind"));
    var kindColor = {};
    var SLOTS = [0, 2, 4, 6, 1, 3, 5, 7];
    entityKinds.forEach(function (kind, i) {
      var slot = SLOTS[i];
      kindColor[kind] = i < 8 ? token("--chart-cat-" + (slot + 1), FALLBACK_CAT[slot]) : inkSoft;
    });
    kindColor.document = rest;
    kindColor.unresolved = sheet;
    var nodeKinds = entityKinds.slice();
    if (nodes.some(function (n) { return n.group === "item"; })) {
      nodeKinds.push("document");
    }
    var edgeKinds = byCount(countBy(edges, "kind"));
    var unresolvedCount = nodes.filter(function (n) {
      return n.group === "unresolved";
    }).length;

    var byId = {};
    var degree = {};
    nodes.forEach(function (n) {
      byId[n.id] = n;
      degree[n.id] = 0;
    });
    edges.forEach(function (e) {
      degree[e.source] += 1;
      degree[e.target] += 1;
    });
    var maxDegree = 1;
    nodes.forEach(function (n) {
      if (degree[n.id] > maxDegree) {
        maxDegree = degree[n.id];
      }
    });
    var backedCount = 0;
    var maxCount = 1;
    edges.forEach(function (e) {
      if (e.cites && e.cites.length) {
        backedCount += 1;
      }
      if (e.count > maxCount) {
        maxCount = e.count;
      }
    });

    // --- DOM -----------------------------------------------------------------------------
    root.textContent = "";
    root.__commissureGraph = true;
    var uid = root.id || "graph";
    var toolbar = el("div", { className: "graph-toolbar" });
    var listId = uid + "-names";
    var search = el("input", {
      type: "search",
      placeholder: "Find a node",
      "aria-label": "Find a node",
      list: listId
    });
    var names = el("datalist", { id: listId });
    nodes.slice(0, 5000).forEach(function (n) {
      names.appendChild(el("option", { value: n.label }));
    });
    var fitBtn = el("button", { type: "button", className: "btn-compact btn-secondary" }, "Fit");
    var allBtn = el("button", { type: "button", className: "btn-compact btn-secondary" }, "Show all");
    allBtn.style.display = "none";
    var pngBtn = el("button", { type: "button", className: "btn-compact btn-secondary" },
      "Download PNG");
    var searchWrap = el("search");
    searchWrap.append(search, names);
    toolbar.append(searchWrap, fitBtn, allBtn, pngBtn);

    var filters = el("div", { className: "graph-filters" });
    var hiddenKinds = {};
    var hiddenEdgeKinds = {};
    var onlyBacked = false;
    var byEdgeId = {};
    edges.forEach(function (e) {
      byEdgeId[e.id] = e;
    });
    function edgeOn(e) {
      return !hiddenEdgeKinds[e.kind] && (!onlyBacked || (e.cites && e.cites.length > 0));
    }
    var showUnresolved = false;
    function checkbox(label, color, checked, onChange, hollow) {
      var wrap = el("label", { className: "graph-filter" });
      var box = el("input", { type: "checkbox" });
      box.checked = checked;
      box.addEventListener("change", function () {
        onChange(box.checked);
      });
      wrap.appendChild(box);
      if (color) {
        var sw = el("span", { className: "chart-swatch" + (hollow ? " graph-swatch-hollow" : "") });
        sw.style.background = hollow ? "transparent" : color;
        wrap.appendChild(sw);
      }
      wrap.appendChild(document.createTextNode(label));
      return wrap;
    }
    var kindCounts = countBy(nodes, "kind");
    var nodeGroup = el("div", { className: "graph-filter-group", role: "group",
      "aria-label": "Node kinds" });
    nodeKinds.forEach(function (kind) {
      nodeGroup.appendChild(checkbox(kind + " (" + kindCounts[kind] + ")", kindColor[kind], true,
        function (on) {
          hiddenKinds[kind] = !on;
          apply();
        }));
    });
    if (unresolvedCount) {
      nodeGroup.appendChild(checkbox("unresolved (" + unresolvedCount + ")", inkSoft, false,
        function (on) {
          showUnresolved = on;
          apply();
        }, true));
    }
    filters.appendChild(nodeGroup);
    var partlyBacked = backedCount > 0 && backedCount < edges.length;
    if (edgeKinds.length > 1 || partlyBacked) {
      var edgeCounts = countBy(edges, "kind");
      var edgeGroup = el("div", { className: "graph-filter-group", role: "group",
        "aria-label": "Link kinds" });
      edgeGroup.appendChild(el("span", { className: "muted" }, "Links:"));
      if (edgeKinds.length > 1) {
        edgeKinds.forEach(function (kind) {
          edgeGroup.appendChild(checkbox(kind + " (" + edgeCounts[kind] + ")", null, true,
            function (on) {
              hiddenEdgeKinds[kind] = !on;
              apply();
            }));
        });
      }
      if (partlyBacked) {
        edgeGroup.appendChild(checkbox("only with a checked passage (" + backedCount + ")",
          null, false, function (on) {
            onlyBacked = on;
            apply();
          }));
      }
      filters.appendChild(edgeGroup);
    }

    var note = el("p", { className: "graph-note muted", "aria-live": "polite" });
    var body = el("div", { className: "graph-body" });
    var canvas = el("div", { className: "graph-canvas", role: "img",
      "aria-label": root.getAttribute("aria-label") || "Graph" });
    var panel = el("aside", { className: "graph-panel", "aria-live": "polite" });
    body.append(canvas, panel);
    root.append(toolbar, filters, note, body);

    // --- Cytoscape ---------------------------------------------------------------------------
    var elements = nodes.map(function (n) {
      var d = degree[n.id];
      return {
        group: "nodes",
        data: {
          id: n.id,
          label: n.label,
          ntype: n.group,
          color: kindColor[n.kind] || rest,
          size: 14 + 30 * Math.sqrt(d / maxDegree)
        },
        classes: n.stale ? "stale" : ""
      };
    }).concat(edges.map(function (e) {
      return {
        group: "edges",
        data: {
          id: e.id,
          source: e.source,
          target: e.target,
          kind: e.kind,
          width: 1 + 4 * Math.sqrt((e.count - 1) / Math.max(maxCount - 1, 1))
        },
        classes: e.stale ? "stale" : ""
      };
    }));

    var cy = cytoscape({
      container: canvas,
      elements: elements,
      minZoom: 0.05,
      maxZoom: 4,
      boxSelectionEnabled: false,
      style: [
        { selector: "node", style: {
          "background-color": "data(color)",
          width: "data(size)",
          height: "data(size)",
          "border-width": 1,
          "border-color": sheet,
          label: "",
          "font-family": getComputedStyle(document.body).fontFamily,
          "font-size": 11,
          color: ink,
          "text-valign": "bottom",
          "text-margin-y": 3,
          "text-wrap": "ellipsis",
          "text-max-width": 160,
          "text-outline-color": sheet,
          "text-outline-width": 2,
          "min-zoomed-font-size": 7
        } },
        { selector: "node[ntype = 'item']", style: { shape: "round-rectangle" } },
        { selector: "node[ntype = 'unresolved']", style: {
          "background-opacity": 0,
          "border-width": 1.5,
          "border-style": "dashed",
          "border-color": inkSoft,
          shape: "diamond"
        } },
        { selector: "node.labeled, node.hover, node:selected", style: { label: "data(label)" } },
        { selector: "node.stale", style: {
          "border-width": 2,
          "border-style": "dashed",
          "border-color": ink,
          opacity: 0.6
        } },
        { selector: "edge", style: {
          width: "data(width)",
          "line-color": line,
          "line-opacity": 0.45,
          "target-arrow-shape": "triangle",
          "target-arrow-color": line,
          "arrow-scale": 0.7,
          "curve-style": "bezier"
        } },
        { selector: "edge.stale", style: { "line-style": "dashed" } },
        { selector: ".hidden", style: { display: "none" } },
        { selector: ".faded", style: { opacity: 0.12 } },
        { selector: "node.near", style: { label: "data(label)", opacity: 1 } },
        { selector: "edge.near", style: {
          "line-color": primary,
          "target-arrow-color": primary,
          "line-opacity": 0.9
        } },
        { selector: "node:selected", style: { "border-width": 3, "border-color": primary } },
        { selector: "edge:selected", style: {
          "line-color": primary,
          "target-arrow-color": primary,
          "line-opacity": 1,
          width: "mapData(width, 1, 5, 3, 7)",
          label: "data(kind)",
          "font-size": 10,
          color: ink,
          "text-rotation": "autorotate",
          "text-background-color": sheet,
          "text-background-opacity": 0.9,
          "text-background-padding": 2
        } }
      ]
    });

    // --- What is shown ------------------------------------------------------------------------
    var focus = null; // { id, depth }

    function baseVisible(n) {
      if (n.group === "unresolved" && !showUnresolved) {
        return false;
      }
      return !hiddenKinds[n.kind];
    }

    function neighborhood(id, depth, allowed) {
      var seen = {};
      seen[id] = 0;
      var frontier = [id];
      var adjacency = {};
      edges.forEach(function (e) {
        if (!edgeOn(e) || !allowed[e.source] || !allowed[e.target]) {
          return;
        }
        (adjacency[e.source] = adjacency[e.source] || []).push(e.target);
        (adjacency[e.target] = adjacency[e.target] || []).push(e.source);
      });
      for (var d = 1; d <= depth; d++) {
        var next = [];
        frontier.forEach(function (x) {
          (adjacency[x] || []).forEach(function (y) {
            if (!(y in seen)) {
              seen[y] = d;
              next.push(y);
            }
          });
        });
        frontier = next;
      }
      return seen;
    }

    function apply() {
      var allowed = {};
      var base = nodes.filter(function (n) {
        return baseVisible(n);
      });
      base.forEach(function (n) {
        allowed[n.id] = true;
      });
      if (focus && !allowed[focus.id]) {
        allowed[focus.id] = true;
        base.push(byId[focus.id]);
      }
      var shown = {};
      var depths = null;
      var message = "";
      if (focus) {
        depths = neighborhood(focus.id, focus.depth, allowed);
        Object.keys(depths).forEach(function (id) {
          shown[id] = true;
        });
        message = "Showing " + plural(Object.keys(shown).length, "node", "nodes") +
          " within " + plural(focus.depth, "step", "steps") + " of " + byId[focus.id].label + ".";
      } else {
        // Overview: nodes with a shown link, most linked first, up to maxNodes. Nodes with
        // no shown link are left out (search still finds them) unless nothing links at all.
        var linked = {};
        edges.forEach(function (e) {
          if (edgeOn(e) && allowed[e.source] && allowed[e.target] &&
            e.source !== e.target) {
            linked[e.source] = (linked[e.source] || 0) + 1;
            linked[e.target] = (linked[e.target] || 0) + 1;
          }
        });
        var pool = base.filter(function (n) {
          return linked[n.id];
        });
        var lone = pool.length ? base.length - pool.length : 0;
        if (!pool.length) {
          pool = base;
        }
        var parts = [];
        if (pool.length > maxNodes) {
          parts.push("Showing the " + maxNodes.toLocaleString() + " most linked of " +
            pool.length.toLocaleString() + " linked nodes.");
          pool = pool.slice().sort(function (a, b) {
            return (linked[b.id] || 0) - (linked[a.id] || 0);
          }).slice(0, maxNodes);
        }
        if (lone) {
          parts.push(plural(lone, "node", "nodes") + " without a link are left out.");
        }
        if (parts.length) {
          parts.push("Search finds any node; Focus shows its neighborhood.");
        }
        message = parts.join(" ");
        pool.forEach(function (n) {
          shown[n.id] = true;
        });
      }
      allBtn.style.display = focus ? "" : "none";
      note.textContent = message;
      note.style.display = message ? "" : "none";

      cy.batch(function () {
        cy.elements().removeClass("hidden faded near labeled");
        cy.nodes().forEach(function (n) {
          if (!shown[n.id()]) {
            n.addClass("hidden");
          }
        });
        cy.edges().forEach(function (e) {
          if (!edgeOn(byEdgeId[e.id()]) || !shown[e.data("source")] ||
            !shown[e.data("target")]) {
            e.addClass("hidden");
          }
        });
        var visible = cy.nodes().not(".hidden");
        if (visible.length <= LABEL_ALL_BELOW) {
          visible.addClass("labeled");
        } else {
          visible.sort(function (a, b) {
            return degree[b.id()] - degree[a.id()];
          }).slice(0, LABEL_TOP).addClass("labeled");
        }
      });
      layout(depths);
    }

    function layout(depths) {
      var eles = cy.elements().not(".hidden");
      if (!eles.length || canvas.clientWidth === 0) {
        return;
      }
      var opts;
      if (depths) {
        var maxD = Math.max.apply(null, Object.keys(depths).map(function (k) {
          return depths[k];
        }));
        opts = {
          name: "concentric",
          concentric: function (n) {
            return maxD - (depths[n.id()] || 0);
          },
          levelWidth: function () {
            return 1;
          },
          minNodeSpacing: 18,
          animate: false,
          padding: 30
        };
      } else {
        opts = {
          name: "cose",
          animate: false,
          randomize: true,
          nodeRepulsion: function () {
            return 9000;
          },
          idealEdgeLength: function () {
            return 70;
          },
          nodeOverlap: 12,
          gravity: 0.3,
          componentSpacing: 60,
          numIter: 1500,
          padding: 30
        };
      }
      eles.layout(opts).run();
      cy.fit(eles, 30);
    }

    // --- Panel ------------------------------------------------------------------------------
    function nodeButton(id) {
      var b = el("button", { type: "button", className: "graph-jump" }, byId[id].label);
      b.addEventListener("click", function () {
        select(id);
      });
      return b;
    }

    function badge(text, cls) {
      return el("span", { className: "badge " + (cls || "") }, text);
    }

    function emptyPanel() {
      panel.textContent = "";
      panel.appendChild(el("p", { className: "muted" },
        "Select a node or a link to see where it comes from and what it connects to."));
    }

    function showNode(id) {
      var n = byId[id];
      panel.textContent = "";
      panel.appendChild(el("h3", {}, n.label));
      var meta = el("p", { className: "graph-meta" });
      meta.appendChild(badge(n.kind));
      if (n.stale) {
        meta.appendChild(badge("stale", "badge-warn"));
      }
      panel.appendChild(meta);
      if (n.url) {
        var link = el("a", { href: n.url }, "Open");
        panel.appendChild(el("p")).appendChild(link);
      }
      var focusRow = el("p", { className: "inline-actions" });
      [1, 2].forEach(function (depth) {
        var b = el("button", { type: "button", className: "btn-compact btn-secondary" },
          depth === 1 ? "Focus" : "Focus, 2 steps");
        b.addEventListener("click", function () {
          focus = { id: id, depth: depth };
          apply();
          select(id, true);
        });
        focusRow.appendChild(b);
      });
      panel.appendChild(focusRow);
      var attrs = Object.keys(n.attributes || {});
      if (n.group === "entity") {
        attrs = ["key"].concat(attrs);
      }
      if (attrs.length) {
        var dl = el("dl", { className: "graph-attrs" });
        attrs.forEach(function (k) {
          var v = k === "key" ? JSON.parse(n.id.slice(2))[1] : n.attributes[k];
          dl.appendChild(el("dt", {}, k));
          dl.appendChild(el("dd", {}, typeof v === "string" ? v : JSON.stringify(v)));
        });
        panel.appendChild(dl);
      }
      if (n.stages && n.stages.length) {
        panel.appendChild(el("p", { className: "muted" }, "From " + n.stages.join(", ")));
      }
      var groups = {};
      edges.forEach(function (e) {
        if (e.source === id) {
          (groups[e.kind + " \u2192"] = groups[e.kind + " \u2192"] || []).push(e.target);
        } else if (e.target === id) {
          (groups["\u2190 " + e.kind] = groups["\u2190 " + e.kind] || []).push(e.source);
        }
      });
      Object.keys(groups).sort().forEach(function (label) {
        var ids = groups[label].sort(function (a, b) {
          return byId[a].label.localeCompare(byId[b].label, undefined, { numeric: true });
        });
        panel.appendChild(el("h4", {}, label + " (" + ids.length + ")"));
        var ul = el("ul", { className: "graph-links" });
        ids.slice(0, LIST_LIMIT).forEach(function (other) {
          var li = el("li");
          li.appendChild(nodeButton(other));
          ul.appendChild(li);
        });
        panel.appendChild(ul);
        if (ids.length > LIST_LIMIT) {
          panel.appendChild(el("p", { className: "muted" },
            "and " + (ids.length - LIST_LIMIT).toLocaleString() + " more"));
        }
      });
    }

    function showEdge(id) {
      var e = byEdgeId[id];
      panel.textContent = "";
      panel.appendChild(el("h3", {}, e.kind));
      var ends = el("p", { className: "graph-ends" });
      ends.append(nodeButton(e.source), document.createTextNode(" \u2192 "), nodeButton(e.target));
      panel.appendChild(ends);
      var meta = el("p", { className: "graph-meta" });
      if (e.count > 1) {
        meta.appendChild(badge(plural(e.count, "row", "rows")));
      }
      if (e.stale) {
        meta.appendChild(badge("stale", "badge-warn"));
      }
      panel.appendChild(meta);
      if (e.cites && e.cites.length) {
        panel.appendChild(el("h4", {}, "Rests on"));
        var cites = el("ul", { className: "graph-cites" });
        e.cites.forEach(function (c) {
          var li = el("li");
          if (c.text) {
            li.appendChild(el("q", {}, c.text));
          }
          var where = el("span", { className: "graph-where muted" },
            (c.locator || "") + (c.page ? ", page " + c.page : ""));
          li.appendChild(where);
          if (c.ocr) {
            li.appendChild(badge("OCR", "badge-ocr"));
          }
          if (c.url) {
            li.appendChild(el("a", { href: c.url }, "Open"));
          }
          cites.appendChild(li);
        });
        panel.appendChild(cites);
        panel.appendChild(el("p", { className: "muted" },
          "Checked against the text when the result was stored."));
      }
      if (e.evidence && e.evidence.length) {
        panel.appendChild(el("h4", {}, e.cites && e.cites.length ? "Note" : "Evidence"));
        var ul = el("ul", { className: "graph-evidence" });
        e.evidence.forEach(function (t) {
          ul.appendChild(el("li", {}, t));
        });
        panel.appendChild(ul);
        panel.appendChild(el("p", { className: "muted" },
          "Text the recipe supplied with the link. Core does not check it."));
      }
      if (e.stages && e.stages.length) {
        panel.appendChild(el("p", { className: "muted" }, "From " + e.stages.join(", ")));
      }
    }

    function highlight(ele) {
      cy.batch(function () {
        cy.elements().removeClass("faded near");
        if (!ele) {
          return;
        }
        var near = ele.isNode() ? ele.closedNeighborhood() : ele.union(ele.connectedNodes());
        cy.elements().not(".hidden").not(near).addClass("faded");
        near.addClass("near");
      });
    }

    function select(id, keepView) {
      var ele = cy.getElementById(id);
      if (ele.empty()) {
        return;
      }
      if (ele.hasClass("hidden")) {
        focus = { id: id, depth: 1 };
        apply();
        keepView = true;
      }
      cy.elements().unselect();
      ele.select();
      highlight(ele);
      showNode(id);
      if (!keepView) {
        cy.animate({ center: { eles: ele } }, { duration: 200 });
      }
    }

    function findNode(text) {
      var q = text.trim().toLowerCase();
      if (!q) {
        return null;
      }
      var exact = nodes.filter(function (n) {
        return n.label.toLowerCase() === q;
      });
      var hit = exact[0] || nodes.filter(function (n) {
        return n.label.toLowerCase().indexOf(q) !== -1;
      })[0];
      return hit || null;
    }

    cy.on("tap", "node", function (evt) {
      select(evt.target.id(), true);
    });
    cy.on("tap", "edge", function (evt) {
      cy.elements().unselect();
      evt.target.select();
      highlight(evt.target);
      showEdge(evt.target.id());
    });
    cy.on("tap", function (evt) {
      if (evt.target === cy) {
        cy.elements().unselect();
        highlight(null);
        emptyPanel();
      }
    });
    cy.on("mouseover", "node", function (evt) {
      evt.target.addClass("hover");
    });
    cy.on("mouseout", "node", function (evt) {
      evt.target.removeClass("hover");
    });

    search.addEventListener("change", function () {
      var hit = findNode(search.value);
      if (!hit) {
        note.textContent = "No node matches \u201c" + search.value + "\u201d.";
        note.style.display = "";
      }
      if (hit) {
        focus = { id: hit.id, depth: 1 };
        apply();
        select(hit.id, true);
      }
    });
    search.addEventListener("keydown", function (evt) {
      if (evt.key === "Enter") {
        evt.preventDefault();
        search.dispatchEvent(new Event("change"));
      }
    });
    fitBtn.addEventListener("click", function () {
      cy.fit(cy.elements().not(".hidden"), 30);
    });
    allBtn.addEventListener("click", function () {
      focus = null;
      apply();
      highlight(null);
      emptyPanel();
    });
    pngBtn.addEventListener("click", function () {
      var a = el("a", {
        href: cy.png({ full: true, scale: 2, bg: sheet }),
        download: uid + ".png"
      });
      document.body.appendChild(a);
      a.click();
      a.remove();
    });

    // A graph inside a folded section has no size until it opens: lay out then.
    var laidOut = false;
    function onSize() {
      cy.resize();
      if (canvas.clientWidth > 0 && !laidOut) {
        laidOut = true;
        apply();
      }
    }
    if (typeof ResizeObserver !== "undefined") {
      var ro = new ResizeObserver(onSize);
      ro.observe(canvas);
      root.__ro = ro;
    }
    emptyPanel();
    apply();
    laidOut = canvas.clientWidth > 0;
    root.__cy = cy;
  }

  function destroyRoot(root) {
    if (root.__ro) {
      root.__ro.disconnect();
      root.__ro = null;
    }
    if (root.__cy) {
      root.__cy.destroy();
      root.__cy = null;
    }
  }

  function initAll(scope) {
    scope = scope || document;
    if (scope.matches && scope.matches(".graph-view[data-graph]")) {
      init(scope);
    }
    Array.prototype.forEach.call(scope.querySelectorAll(".graph-view[data-graph]"), init);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      initAll(document);
    });
  } else {
    initAll(document);
  }
  document.addEventListener("htmx:load", function (evt) {
    initAll(evt.target || document);
  });
  document.addEventListener("htmx:beforeSwap", function (evt) {
    var target = evt.detail && evt.detail.target;
    if (!target) {
      return;
    }
    if (target.matches && target.matches(".graph-view")) {
      destroyRoot(target);
    }
    Array.prototype.forEach.call(target.querySelectorAll(".graph-view"), destroyRoot);
  });

  window.CommissureGraph = { init: init, initAll: initAll };
})();
