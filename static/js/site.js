/* Scripts du site, servis depuis le domaine (aucun script en ligne dans les pages :
   la Content-Security-Policy n'autorise que script-src 'self').
   Chaque bloc ne s'active que si la page contient ses éléments. */
(function () {
  "use strict";

  var fmt = function (n) { return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, " "); };

  function readJSON(id) {
    var el = document.getElementById(id);
    return el ? JSON.parse(el.textContent) : null;
  }

  // Confirmation avant envoi : <form data-confirm="Message">
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  }, true);

  // Notification « Ajouté au panier » (événement HTMX envoyé par le serveur)
  document.addEventListener("cart-added", function () {
    var t = document.getElementById("toast");
    if (!t) return;
    t.querySelector(".toast-text").textContent = "Ajouté au panier";
    t.classList.add("show");
    setTimeout(function () { t.classList.remove("show"); }, 1800);
  });

  // Fiche produit : galerie, quantité, palier actif et total
  function productPage() {
    var cfg = readJSON("pricing");
    if (!cfg) return;
    document.querySelectorAll(".thumbs button").forEach(function (b) {
      function show() {
        document.getElementById("main-img").src = b.dataset.src;
        document.querySelectorAll(".thumbs button").forEach(function (x) { x.classList.toggle("active", x === b); });
      }
      b.addEventListener("mouseenter", show);
      b.addEventListener("click", show);
    });
    var qty = document.getElementById("qty");
    // Prix unitaires calculés par le serveur (même code que le panier) : [[quantité min, prix], …]
    // par variante. Le navigateur choisit seulement le palier atteint, sans refaire le calcul.
    function steps() {
      var v = document.querySelector("input[name=variant]:checked");
      return (v && cfg.steps[v.value]) || cfg.steps[""];
    }
    function update() {
      var q = Math.max(cfg.moq, parseInt(qty.value, 10) || cfg.moq);
      var unit = null;
      steps().forEach(function (s) { if (q >= s[0]) unit = s[1]; });
      if (unit === null) return;
      document.getElementById("total").textContent = fmt(unit * q);
      document.getElementById("unit").textContent = "(" + fmt(unit) + " FCFA × " + q + ")";
      var active = null;
      document.querySelectorAll(".tier").forEach(function (t) {
        if (q >= parseInt(t.dataset.min, 10)) active = t;
        t.classList.remove("active");
      });
      if (active) active.classList.add("active");
    }
    document.querySelectorAll("[data-step]").forEach(function (b) {
      b.addEventListener("click", function () {
        qty.value = Math.max(cfg.moq, (parseInt(qty.value, 10) || cfg.moq) + parseInt(b.dataset.step, 10));
        update();
      });
    });
    qty.addEventListener("input", update);
    document.querySelectorAll("input[name=variant]").forEach(function (r) { r.addEventListener("change", update); });
    update();
  }

  // Validation de commande : récapitulatif selon le mode de remise
  function checkoutPage() {
    var all = readJSON("amounts");
    if (!all) return;
    var money = function (n) { return fmt(n) + " FCFA"; };
    document.querySelectorAll("[data-delivery]").forEach(function (r) {
      r.addEventListener("change", function () {
        var a = all[r.value];
        document.getElementById("addr").hidden = r.value !== "home";
        document.getElementById("s-fee").textContent = a.fee ? money(a.fee) : "Gratuit (retrait)";
        document.getElementById("s-total").textContent = money(a.total);
        document.getElementById("s-deposit").textContent = money(a.deposit);
        document.getElementById("s-balance").textContent = money(a.balance);
      });
    });
  }

  function init() { productPage(); checkoutPage(); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
