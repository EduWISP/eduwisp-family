// SPDX-License-Identifier: AGPL-3.0-or-later
// Pannello del genitore (ADR-0044): apre rami e schede senza ricaricare la pagina.
// Senza JavaScript i link restano normali e tutto funziona con pagine intere.
(function () {
  "use strict";
  var main = document.getElementById("contenuto");
  if (!main || !window.fetch) return;

  function segnaAlbero(url) {
    var path = new URL(url, location.href).pathname;
    document.querySelectorAll(".albero a").forEach(function (a) {
      var mio = new URL(a.href).pathname === path;
      if (mio) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    document.querySelectorAll(".albero li[aria-expanded]").forEach(function (li) {
      var link = li.querySelector(":scope > a");
      if (!link || link.pathname === "/genitore/") return;
      li.setAttribute("aria-expanded", path.indexOf(link.pathname) === 0 ? "true" : "false");
    });
  }

  function apri(url, storia) {
    fetch(url, { headers: { "X-Frammento": "1" }, credentials: "same-origin" })
      .then(function (r) {
        if (!r.ok || r.redirected) { location.href = url; return null; }
        return r.text();
      })
      .then(function (html) {
        if (html === null) return;
        main.innerHTML = html;
        if (storia) history.pushState({ url: url }, "", url);
        segnaAlbero(url);
        main.focus();
      })
      .catch(function () { location.href = url; });
  }

  document.addEventListener("click", function (e) {
    var a = e.target.closest("a[data-frammento]");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    apri(a.href, true);
  });

  window.addEventListener("popstate", function () { apri(location.href, false); });

  // Tastiera nell'albero: frecce su e giù tra le voci visibili, destra e sinistra per aprire e chiudere.
  var albero = document.querySelector(".albero");
  if (albero) albero.addEventListener("keydown", function (e) {
    var voci = Array.prototype.filter.call(albero.querySelectorAll("a"), function (a) {
      return a.offsetParent !== null;
    });
    var i = voci.indexOf(document.activeElement);
    if (i < 0) return;
    var li = voci[i].parentElement;
    if (e.key === "ArrowDown" && i < voci.length - 1) { voci[i + 1].focus(); e.preventDefault(); }
    else if (e.key === "ArrowUp" && i > 0) { voci[i - 1].focus(); e.preventDefault(); }
    else if (e.key === "ArrowRight" && li.getAttribute("aria-expanded") === "false") {
      li.setAttribute("aria-expanded", "true"); e.preventDefault();
    } else if (e.key === "ArrowLeft" && li.getAttribute("aria-expanded") === "true") {
      li.setAttribute("aria-expanded", "false"); e.preventDefault();
    }
  });
})();
