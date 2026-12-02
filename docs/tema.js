/* Tema claro/oscuro: respeta la elección guardada y, si no hay, la del sistema. */
(function () {
  var KEY = "tema-precios-bb";
  var raiz = document.documentElement;
  var sistema = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;

  function guardado() {
    try { var v = localStorage.getItem(KEY); return v === "dark" || v === "light" ? v : null; } catch (e) { return null; }
  }
  function actual() { return guardado() || (sistema && sistema.matches ? "dark" : "light"); }

  function aplicar(tema) {
    raiz.setAttribute("data-theme", tema);
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", tema === "dark" ? "#14120A" : "#F5B700");
    var btn = document.getElementById("btn-tema");
    if (btn) {
      btn.setAttribute("aria-label", tema === "dark" ? "Cambiar a modo claro" : "Cambiar a modo oscuro");
      btn.setAttribute("aria-pressed", tema === "dark" ? "true" : "false");
    }
  }

  aplicar(actual()); // lo antes posible, para evitar el destello de color

  document.addEventListener("DOMContentLoaded", function () {
    aplicar(actual());
    var btn = document.getElementById("btn-tema");
    if (btn) btn.addEventListener("click", function () {
      var nuevo = raiz.getAttribute("data-theme") === "dark" ? "light" : "dark";
      try { localStorage.setItem(KEY, nuevo); } catch (e) {}
      aplicar(nuevo);
    });
  });

  // si no eligió a mano, seguir los cambios del sistema
  if (sistema && sistema.addEventListener) sistema.addEventListener("change", function () {
    if (!guardado()) aplicar(actual());
  });
})();
