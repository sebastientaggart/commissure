/* Folding headings and table tools for static pages.
 * The page and each table are complete without this file.
 */
(function () {
  "use strict";

  var foldSeq = 0;

  function cellText(row, index) {
    var cell = row.cells[index];
    return cell ? cell.textContent.replace(/\s+/g, " ").trim() : "";
  }

  function compare(a, b, type) {
    if (type === "number") {
      var na = parseFloat(a.replace(/,/g, ""));
      var nb = parseFloat(b.replace(/,/g, ""));
      var aBad = Number.isNaN(na);
      var bBad = Number.isNaN(nb);
      if (aBad || bBad) {
        if (aBad && bBad) {
          return a.localeCompare(b);
        }
        return aBad ? 1 : -1;
      }
      return na - nb;
    }
    return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
  }

  function bodyRows(table) {
    return table.tBodies[0] ? table.tBodies[0].rows : [];
  }

  function pageSizeOf(table) {
    var raw = table.getAttribute("data-page-size") || "50";
    if (raw === "all") {
      return Infinity;
    }
    var n = parseInt(raw, 10);
    return n > 0 ? n : 50;
  }

  function currentPage(table) {
    var n = parseInt(table.getAttribute("data-page") || "1", 10);
    return n > 0 ? n : 1;
  }

  function clearMarks(root) {
    root.querySelectorAll("mark.table-hit").forEach(function (mark) {
      var parent = mark.parentNode;
      if (!parent) {
        return;
      }
      while (mark.firstChild) {
        parent.insertBefore(mark.firstChild, mark);
      }
      parent.removeChild(mark);
      parent.normalize();
    });
  }

  function highlight(root, query) {
    clearMarks(root);
    if (!query) {
      return;
    }
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        if (!node.nodeValue || node.nodeValue.toLowerCase().indexOf(query) === -1) {
          return NodeFilter.FILTER_REJECT;
        }
        var parent = node.parentNode;
        if (!parent || (parent.closest && parent.closest("script, style"))) {
          return NodeFilter.FILTER_REJECT;
        }
        return NodeFilter.FILTER_ACCEPT;
      },
    });
    var nodes = [];
    while (walker.nextNode()) {
      nodes.push(walker.currentNode);
    }
    nodes.forEach(function (node) {
      var text = node.nodeValue;
      var hay = text.toLowerCase();
      var idx = hay.indexOf(query);
      if (idx === -1) {
        return;
      }
      var frag = document.createDocumentFragment();
      var cursor = 0;
      while (idx !== -1) {
        frag.appendChild(document.createTextNode(text.slice(cursor, idx)));
        var mark = document.createElement("mark");
        mark.className = "table-hit";
        mark.appendChild(document.createTextNode(text.slice(idx, idx + query.length)));
        frag.appendChild(mark);
        cursor = idx + query.length;
        idx = hay.indexOf(query, cursor);
      }
      frag.appendChild(document.createTextNode(text.slice(cursor)));
      if (node.parentNode) {
        node.parentNode.replaceChild(frag, node);
      }
    });
  }

  function csvCell(value) {
    var text = value.replace(/\s+/g, " ").trim();
    if (/[",\n\r]/.test(text)) {
      return '"' + text.replace(/"/g, '""') + '"';
    }
    return text;
  }

  function nearestHeading(table) {
    var el = table;
    while (el) {
      var prev = el.previousElementSibling;
      while (prev) {
        if (/^H[1-6]$/.test(prev.tagName)) {
          var label = prev.textContent.replace(/\s+/g, " ").trim();
          if (label) {
            return label;
          }
        }
        prev = prev.previousElementSibling;
      }
      el = el.parentElement;
    }
    return "table";
  }

  function downloadCsv(table) {
    var head = table.tHead && table.tHead.rows[0];
    var lines = [];
    if (head) {
      lines.push(
        Array.prototype.map
          .call(head.cells, function (cell) {
            return csvCell(cell.textContent);
          })
          .join(",")
      );
    }
    Array.prototype.forEach.call(bodyRows(table), function (row) {
      if (row.getAttribute("data-filtered") === "true") {
        return;
      }
      lines.push(
        Array.prototype.map
          .call(row.cells, function (cell) {
            return csvCell(cell.textContent);
          })
          .join(",")
      );
    });
    var name = nearestHeading(table)
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 60);
    var blob = new Blob([lines.join("\r\n") + "\r\n"], { type: "text/csv;charset=utf-8" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = (name || "table") + ".csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(link.href);
  }

  function filterInputFor(table) {
    if (!table.id) {
      return null;
    }
    var selector = "#" + table.id;
    var found = null;
    document.querySelectorAll("input[data-filter]").forEach(function (input) {
      if (input.getAttribute("data-filter") === selector) {
        found = input;
      }
    });
    return found;
  }

  function tableBlock(table) {
    return table.closest(".table-wrap") || table;
  }

  function applyTable(table) {
    var body = table.tBodies[0];
    if (!body) {
      return;
    }
    var input = filterInputFor(table);
    var query = input ? input.value.trim().toLowerCase() : "";
    Array.prototype.forEach.call(body.rows, function (row) {
      var match = query === "" || row.textContent.toLowerCase().indexOf(query) !== -1;
      if (match) {
        row.removeAttribute("data-filtered");
      } else {
        row.setAttribute("data-filtered", "true");
      }
    });
    highlight(body, query);
    var matches = Array.prototype.filter.call(body.rows, function (row) {
      return row.getAttribute("data-filtered") !== "true";
    });
    var size = pageSizeOf(table);
    var pages = size === Infinity ? 1 : Math.max(1, Math.ceil(matches.length / size));
    var page = Math.min(currentPage(table), pages);
    table.setAttribute("data-page", String(page));
    var start = size === Infinity ? 0 : (page - 1) * size;
    matches.forEach(function (row, index) {
      var off = size !== Infinity && (index < start || index >= start + size);
      if (off) {
        row.setAttribute("data-offpage", "true");
      } else {
        row.removeAttribute("data-offpage");
      }
      row.hidden = row.getAttribute("data-filtered") === "true" || off;
    });
    Array.prototype.forEach.call(body.rows, function (row) {
      if (row.getAttribute("data-filtered") === "true") {
        row.hidden = true;
      }
    });
    var pager = tableBlock(table).nextElementSibling;
    if (!pager || !pager.classList.contains("table-pager")) {
      return;
    }
    var showPager = body.rows.length > 25;
    pager.hidden = !showPager;
    var status = pager.querySelector(".table-pager-status");
    if (status) {
      if (matches.length === 0) {
        status.textContent = "No matching rows";
      } else if (size === Infinity) {
        status.textContent = "1–" + matches.length + " of " + matches.length;
      } else {
        var end = Math.min(start + size, matches.length);
        status.textContent = start + 1 + "–" + end + " of " + matches.length;
      }
    }
    var prev = pager.querySelector("[data-page-step='prev']");
    var next = pager.querySelector("[data-page-step='next']");
    if (prev) {
      prev.disabled = page <= 1 || matches.length === 0;
    }
    if (next) {
      next.disabled = page >= pages || matches.length === 0;
    }
  }

  function ensureTools(table) {
    var block = tableBlock(table);
    var tools = block.previousElementSibling;
    if (!tools || !tools.classList.contains("table-tools")) {
      tools = document.createElement("div");
      tools.className = "table-tools";
      block.parentNode.insertBefore(tools, block);
    }
    if (!filterInputFor(table)) {
      if (!table.id) {
        table.id = "table-" + ++foldSeq;
      }
      var label = document.createElement("label");
      label.className = "toolbar-filter-label";
      var caption = document.createElement("span");
      caption.textContent = "Filter";
      var input = document.createElement("input");
      input.type = "search";
      input.setAttribute("data-filter", "#" + table.id);
      input.setAttribute("aria-label", "Filter table");
      label.appendChild(caption);
      label.appendChild(input);
      tools.appendChild(label);
    }
    if (!tools.querySelector("[data-csv]")) {
      var csv = document.createElement("button");
      csv.type = "button";
      csv.className = "btn-compact btn-secondary";
      csv.setAttribute("data-csv", "");
      csv.textContent = "Download CSV";
      csv.addEventListener("click", function () {
        downloadCsv(table);
      });
      tools.appendChild(csv);
    }
    var pager = block.nextElementSibling;
    if (!pager || !pager.classList.contains("table-pager")) {
      pager = document.createElement("div");
      pager.className = "table-pager";
      pager.setAttribute("role", "navigation");
      pager.setAttribute("aria-label", "Table pages");
      pager.hidden = true;
      var prev = document.createElement("button");
      prev.type = "button";
      prev.className = "btn-compact btn-secondary";
      prev.setAttribute("data-page-step", "prev");
      prev.textContent = "Previous";
      var status = document.createElement("span");
      status.className = "table-pager-status";
      status.setAttribute("aria-live", "polite");
      var next = document.createElement("button");
      next.type = "button";
      next.className = "btn-compact btn-secondary";
      next.setAttribute("data-page-step", "next");
      next.textContent = "Next";
      var sizeLabel = document.createElement("label");
      sizeLabel.className = "table-pager-size";
      sizeLabel.appendChild(document.createTextNode("Rows"));
      var select = document.createElement("select");
      select.setAttribute("aria-label", "Rows per page");
      [
        ["25", "25"],
        ["50", "50"],
        ["100", "100"],
        ["all", "All"],
      ].forEach(function (pair) {
        var option = document.createElement("option");
        option.value = pair[0];
        option.textContent = pair[1];
        if (pair[0] === (table.getAttribute("data-page-size") || "50")) {
          option.selected = true;
        }
        select.appendChild(option);
      });
      sizeLabel.appendChild(select);
      pager.appendChild(prev);
      pager.appendChild(status);
      pager.appendChild(next);
      pager.appendChild(sizeLabel);
      block.parentNode.insertBefore(pager, block.nextSibling);
      prev.addEventListener("click", function () {
        table.setAttribute("data-page", String(Math.max(1, currentPage(table) - 1)));
        applyTable(table);
      });
      next.addEventListener("click", function () {
        table.setAttribute("data-page", String(currentPage(table) + 1));
        applyTable(table);
      });
      select.addEventListener("change", function () {
        table.setAttribute("data-page-size", select.value);
        table.setAttribute("data-page", "1");
        applyTable(table);
      });
    }
  }

  function sortTable(table, index, descending) {
    var body = table.tBodies[0];
    var head = table.tHead && table.tHead.rows[0];
    if (!body || !head) {
      return;
    }
    var type =
      head.cells[index].getAttribute("data-type") ||
      head.cells[index].getAttribute("data-sort") ||
      "text";
    var rows = Array.prototype.slice.call(body.rows);
    rows.sort(function (left, right) {
      var result = compare(cellText(left, index), cellText(right, index), type);
      return descending ? -result : result;
    });
    rows.forEach(function (row) {
      body.appendChild(row);
    });
    Array.prototype.forEach.call(head.cells, function (th, i) {
      if (i === index) {
        th.setAttribute("aria-sort", descending ? "descending" : "ascending");
      } else {
        th.setAttribute("aria-sort", "none");
      }
    });
    table.setAttribute("data-page", "1");
    applyTable(table);
  }

  function bindTables(root) {
    root.querySelectorAll("table[data-sortable]").forEach(function (table) {
      if (table.hasAttribute("data-bound")) {
        return;
      }
      if (!table.tHead || !table.tBodies[0]) {
        return;
      }
      table.setAttribute("data-bound", "true");
      if (!table.getAttribute("data-page-size")) {
        table.setAttribute("data-page-size", "50");
      }
      table.setAttribute("data-page", "1");
      ensureTools(table);
      var head = table.tHead.rows[0];
      Array.prototype.forEach.call(head.cells, function (th, index) {
        th.tabIndex = 0;
        if (!th.getAttribute("aria-sort")) {
          th.setAttribute("aria-sort", "none");
        }
        function activate() {
          var descending = th.getAttribute("aria-sort") === "ascending";
          sortTable(table, index, descending);
        }
        th.addEventListener("click", activate);
        th.addEventListener("keydown", function (event) {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            activate();
          }
        });
      });
      var input = filterInputFor(table);
      if (input && !input.hasAttribute("data-bound")) {
        input.setAttribute("data-bound", "true");
        input.addEventListener("input", function () {
          table.setAttribute("data-page", "1");
          applyTable(table);
        });
      }
      applyTable(table);
    });

    root.querySelectorAll("input[data-filter]").forEach(function (input) {
      if (input.hasAttribute("data-bound")) {
        return;
      }
      var selector = input.getAttribute("data-filter");
      var table = selector ? document.querySelector(selector) : null;
      if (!table || !table.tBodies[0] || !table.hasAttribute("data-sortable")) {
        return;
      }
      input.setAttribute("data-bound", "true");
      input.addEventListener("input", function () {
        table.setAttribute("data-page", "1");
        applyTable(table);
      });
    });
  }

  function headingRank(el) {
    return parseInt(el.tagName.charAt(1), 10);
  }

  function followingFold(heading) {
    var rank = headingRank(heading);
    var nodes = [];
    var el = heading.nextElementSibling;
    while (el) {
      if (/^H[1-6]$/.test(el.tagName) && headingRank(el) <= rank) {
        break;
      }
      nodes.push(el);
      el = el.nextElementSibling;
    }
    return nodes;
  }

  function syncFoldAll(main) {
    var button = main.querySelector(":scope > .fold-all button");
    if (!button) {
      return;
    }
    var toggles = main.querySelectorAll(".fold-toggle");
    var anyOpen = Array.prototype.some.call(toggles, function (toggle) {
      return toggle.getAttribute("aria-expanded") === "true";
    });
    button.textContent = anyOpen ? "Collapse sections" : "Expand sections";
    button.setAttribute("aria-expanded", anyOpen ? "true" : "false");
  }

  function setFold(toggle, fold, open) {
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    fold.hidden = !open;
    var main = toggle.closest("main");
    if (main) {
      syncFoldAll(main);
    }
  }

  function bindFolds(root) {
    var headings = Array.prototype.filter.call(
      root.querySelectorAll("h2, h3, h4, h5, h6"),
      function (heading) {
        return !heading.closest("table, header, footer");
      }
    );
    headings.forEach(function (heading) {
      if (heading.hasAttribute("data-fold")) {
        return;
      }
      heading.setAttribute("data-fold", "true");
      if (heading.querySelector("a, button, input, select, textarea")) {
        return;
      }
      var nodes = followingFold(heading);
      if (!nodes.length) {
        return;
      }
      var fold = document.createElement("div");
      fold.className = "section-fold";
      fold.id = "fold-" + ++foldSeq;
      heading.parentNode.insertBefore(fold, heading.nextSibling);
      nodes.forEach(function (node) {
        fold.appendChild(node);
      });
      var toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "fold-toggle";
      toggle.setAttribute("aria-expanded", "true");
      toggle.setAttribute("aria-controls", fold.id);
      var chevron = document.createElement("span");
      chevron.className = "fold-chevron";
      chevron.setAttribute("aria-hidden", "true");
      toggle.appendChild(chevron);
      while (heading.firstChild) {
        toggle.appendChild(heading.firstChild);
      }
      heading.appendChild(toggle);
      toggle.addEventListener("click", function () {
        setFold(toggle, fold, toggle.getAttribute("aria-expanded") !== "true");
      });
    });
    root.querySelectorAll("main").forEach(installFoldAll);
    if (root.matches && root.matches("main")) {
      installFoldAll(root);
    }
  }

  function installFoldAll(main) {
    if (main.hasAttribute("data-fold-all")) {
      return;
    }
    if (main.querySelectorAll(".fold-toggle").length < 3) {
      return;
    }
    main.setAttribute("data-fold-all", "true");
    var row = document.createElement("p");
    row.className = "fold-all";
    var button = document.createElement("button");
    button.type = "button";
    button.className = "btn-compact btn-secondary";
    button.textContent = "Collapse sections";
    button.setAttribute("aria-expanded", "true");
    button.addEventListener("click", function () {
      var open = button.getAttribute("aria-expanded") !== "true";
      main.querySelectorAll(".fold-toggle").forEach(function (toggle) {
        var fold = document.getElementById(toggle.getAttribute("aria-controls"));
        if (fold) {
          toggle.setAttribute("aria-expanded", open ? "true" : "false");
          fold.hidden = !open;
        }
      });
      syncFoldAll(main);
    });
    row.appendChild(button);
    main.insertBefore(row, main.firstChild);
  }

  function isScrollOverflow(value) {
    return Boolean(value) && value !== "visible" && value !== "clip";
  }

  function hasScrollAncestor(el) {
    var node = el.parentElement;
    while (node && node !== document.body && node !== document.documentElement) {
      var style = window.getComputedStyle(node);
      if (isScrollOverflow(style.overflowX) || isScrollOverflow(style.overflowY)) {
        return true;
      }
      node = node.parentElement;
    }
    return false;
  }

  function pinStickyHead() {
    var header = document.querySelector(".app-header");
    var height = header ? Math.ceil(header.getBoundingClientRect().height) : 0;
    document.documentElement.style.setProperty("--app-header-offset", height + "px");
    document.querySelectorAll("table[data-sortable]").forEach(function (table) {
      // Sticky headers inside a scroll container measure from that container, not the page.
      if (hasScrollAncestor(table)) {
        table.setAttribute("data-scroll-contained", "");
      } else {
        table.removeAttribute("data-scroll-contained");
      }
    });
  }

  function bindRoot(root) {
    if (!root || !root.querySelectorAll) {
      return;
    }
    bindFolds(root);
    bindTables(root);
    root
      .querySelectorAll('a[href^="http://"], a[href^="https://"], a[href^="//"]')
      .forEach(function (link) {
        if (!link.hasAttribute("target")) {
          link.setAttribute("target", "_blank");
        }
        if ((link.getAttribute("target") || "").toLowerCase() === "_blank") {
          var relParts = (link.getAttribute("rel") || "")
            .trim()
            .split(/\s+/)
            .filter(Boolean);
          ["noopener", "noreferrer"].forEach(function (tok) {
            if (relParts.indexOf(tok) === -1) {
              relParts.push(tok);
            }
          });
          link.setAttribute("rel", relParts.join(" "));
        }
      });
  }

  var busyDetailsWasOpen = false;

  document.addEventListener("htmx:beforeSwap", function (event) {
    var target = event.detail && event.detail.target;
    if (target && target.id === "workspace-busy-bar") {
      var d = document.getElementById("busy-status-details");
      busyDetailsWasOpen = Boolean(d && d.open);
    } else {
      busyDetailsWasOpen = false;
    }
  });

  function syncInterfaceState() {
    var root = document.getElementById("interface-root");
    if (!root) {
      return;
    }
    var bar = document.getElementById("workspace-busy-bar");
    var stateEl = root.querySelector(".interface-state");
    var titleEl = bar || stateEl;
    if (titleEl && titleEl.hasAttribute("data-page-title")) {
      var nextTitle = titleEl.getAttribute("data-page-title");
      if (nextTitle && document.title !== nextTitle) {
        document.title = nextTitle;
      }
    }
    if (busyDetailsWasOpen) {
      var busyDetails = document.getElementById("busy-status-details");
      if (busyDetails) {
        busyDetails.open = true;
      }
    }
    var isBusy = stateEl && stateEl.getAttribute("data-busy") === "true";
    var controls = root.querySelectorAll(
      'form button, form input:not([type="hidden"]), form select, form textarea'
    );
    controls.forEach(function (ctrl) {
      if (isBusy) {
        if (!ctrl.disabled) {
          ctrl.disabled = true;
          ctrl.setAttribute("data-busy-disabled", "true");
        }
      } else if (ctrl.hasAttribute("data-busy-disabled")) {
        ctrl.disabled = false;
        ctrl.removeAttribute("data-busy-disabled");
      }
    });
  }

  document.addEventListener("click", function (event) {
    document.querySelectorAll("details.header-disclosure[open]").forEach(function (d) {
      if (!d.contains(event.target)) {
        d.open = false;
      }
    });
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape") {
      return;
    }
    document.querySelectorAll("details.header-disclosure[open]").forEach(function (d) {
      var hadFocus = d.contains(document.activeElement);
      d.open = false;
      if (hadFocus) {
        var sum = d.querySelector("summary");
        if (sum) {
          sum.focus();
        }
      }
    });
  });

  bindRoot(document);
  pinStickyHead();
  window.addEventListener("resize", pinStickyHead);
  syncInterfaceState();
  document.addEventListener("htmx:load", function (event) {
    bindRoot(event.detail && event.detail.elt ? event.detail.elt : document);
    pinStickyHead();
    syncInterfaceState();
  });
  document.addEventListener("htmx:afterSettle", function () {
    pinStickyHead();
    syncInterfaceState();
  });

  var supportsUserInvalid =
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("selector(:user-invalid)");
  var dirtyInputs = new WeakMap();

  function syncValidationAria(el) {
    if (!el || typeof el.checkValidity !== "function" || el.tagName !== "INPUT") {
      return;
    }
    var invalid = supportsUserInvalid
      ? el.matches(":user-invalid")
      : el.classList.contains("user-invalid-fallback");
    if (invalid) {
      el.setAttribute("aria-invalid", "true");
    } else if (el.hasAttribute("aria-invalid")) {
      el.removeAttribute("aria-invalid");
    }
  }

  document.addEventListener(
    "blur",
    function (event) {
      var el = event.target;
      if (!el || el.tagName !== "INPUT" || typeof el.checkValidity !== "function") {
        return;
      }
      if (!supportsUserInvalid) {
        var state = dirtyInputs.get(el) || { interacted: false, blurred: false };
        state.blurred = true;
        dirtyInputs.set(el, state);
        if (state.interacted) {
          el.classList.toggle("user-invalid-fallback", !el.checkValidity());
        }
      }
      syncValidationAria(el);
    },
    true
  );

  document.addEventListener("input", function (event) {
    var el = event.target;
    if (!el || el.tagName !== "INPUT" || typeof el.checkValidity !== "function") {
      return;
    }
    if (!supportsUserInvalid) {
      var state = dirtyInputs.get(el) || { interacted: false, blurred: false };
      state.interacted = true;
      dirtyInputs.set(el, state);
      if (state.blurred) {
        el.classList.toggle("user-invalid-fallback", !el.checkValidity());
      }
    }
    if (el.hasAttribute("aria-invalid")) {
      syncValidationAria(el);
    }
  });
})();
