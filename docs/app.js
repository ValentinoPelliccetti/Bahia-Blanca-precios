/* Comparador de precios de supermercados de Bahía Blanca.
   Sitio estático: lee los JSON que genera pipeline_sepa.py (carpeta data/). Sin dependencias. */
(function () {
  "use strict";

  var ATAJOS = ["leche", "yerba", "aceite", "huevos", "arroz", "fideos", "azúcar", "harina", "café", "pan", "gaseosa", "papel higiénico"];
  // [etiqueta del chip, búsqueda que elige el producto más comparable]
  var FRECUENTES = [["Leche", "leche entera"], ["Yerba", "yerba"], ["Aceite", "aceite"], ["Huevos", "huevo"], ["Arroz", "arroz"],
    ["Fideos", "fideos"], ["Azúcar", "azucar"], ["Harina", "harina"], ["Café", "cafe"], ["Pan", "pan lactal"],
    ["Gaseosa", "gaseosa"], ["Papel higiénico", "papel higienico"]];
  var UNIDAD = { kg: "kilo", l: "litro", un: "unidad", m: "metro" };
  var POR_PAGINA = 9; // máximo de tarjetas visibles a la vez
  var CLAVE_CANASTA = "canasta-precios-bb";

  var estado = {
    productos: [], porEan: {}, resumen: null, cambios: null, sucursales: [],
    pagina: 0, consulta: "", canasta: {}, destacado: null, frecuentes: []
  };

  /* ---------- utilidades ---------- */
  var $ = function (id) { return document.getElementById(id); };
  var nombreDe = function (p) { return p.producto || p.nombre; };

  function h(tag, attrs, hijos) {
    var el = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k === "style") el.style.cssText = v;
      else if (k.indexOf("data-") === 0 || k.indexOf("aria-") === 0 || ["type", "href", "target", "rel", "title", "id"].indexOf(k) !== -1) el.setAttribute(k, v);
    });
    (hijos || []).forEach(function (c) { if (c) el.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return el;
  }

  function sinAcentos(t) { return String(t).normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }

  var fmtEntero = new Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS", maximumFractionDigits: 0 });
  var fmtDecimal = new Intl.NumberFormat("es-AR", { style: "currency", currency: "ARS", minimumFractionDigits: 2, maximumFractionDigits: 2 });
  function pesos(n) { return (Number.isInteger(n) ? fmtEntero : fmtDecimal).format(n); }
  function num(n) { return String(n).replace(".", ","); }
  function pct(n) { return (n > 0 ? "+" : n < 0 ? "−" : "") + num(Math.abs(n)) + "%"; }
  function fechaCorta(iso) { return iso.split("-").reverse().join("/"); }
  function vaciar(el) { while (el.firstChild) el.removeChild(el.firstChild); }

  /* acorta leyendas como "Vigencia desde el 26/11/2026 al 02/12/2026 hasta agotar Stock de 263 unidades." */
  function limpiarLeyenda(t) {
    t = String(t || "").trim();
    t = t.replace(/\.?\s*hasta agotar stock( de \d+ unidades?)?\.?/i, "");
    t = t.replace(/vigencia desde el \d{2}\/\d{2}\/\d{4} al (\d{2}\/\d{2})\/\d{4}/i, "hasta el $1");
    t = t.replace(/\s+/g, " ").trim();
    return t.length > 60 ? t.slice(0, 57).trim() + "…" : t;
  }

  /* diferencia entre la cadena más cara y la más barata, como "+47%" */
  function difMaxMin(p) {
    if (p.n_cadenas < 2 || !p.min) return 0;
    return Math.round((p.max / p.min - 1) * 100);
  }

  /* ---------- carga ---------- */
  function cargarJSON(ruta) {
    return fetch(ruta, { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error(ruta + ": " + r.status);
      return r.json();
    });
  }

  function iniciar() {
    leerCanasta();
    Promise.all([
      cargarJSON("data/productos.json"),
      cargarJSON("data/resumen.json"),
      cargarJSON("data/cambios_semana.json").catch(function () { return null; }),
      cargarJSON("data/sucursales.json").catch(function () { return []; })
    ]).then(function (r) {
      estado.productos = r[0].productos;
      estado.productos.forEach(function (p) { estado.porEan[p.ean] = p; });
      estado.resumen = r[1];
      estado.cambios = r[2];
      estado.sucursales = r[3];
      depurarCanasta();
      estado.frecuentes = frecuentes();
      estado.destacado = estado.frecuentes.length ? estado.frecuentes[0].p.ean : null;
      pintarFecha();
      pintarAtajos();
      pintarInicio();
      pintarCanasta();
      pintarCambios();
      pintarSucursales();
    }).catch(function (e) {
      var box = $("error");
      box.hidden = false;
      box.textContent = "No se pudieron cargar los datos de precios. Probá de nuevo en unos minutos. (" + e.message + ")";
      $("fecha-datos").textContent = "";
    });
  }

  function pintarFecha() {
    var txt = fechaCorta(estado.resumen.fecha_datos);
    $("fecha-datos").textContent = "Precios al " + txt + " · " + estado.productos.length.toLocaleString("es-AR") +
      " productos (" + estado.resumen.productos_comparables.toLocaleString("es-AR") + " comparables entre cadenas)";
    $("pie-fecha").textContent = txt;
  }

  /* ---------- búsqueda ---------- */
  function puntaje(p, tokens) {
    var nombre = sinAcentos(nombreDe(p));
    var s = p.n_cadenas * 0.5;
    tokens.forEach(function (t) {
      var pos = nombre.indexOf(t);
      s += pos === 0 ? 3 : pos > 0 ? 2 : 1;
    });
    return s;
  }

  function buscarProductos(consulta) {
    var tokens = sinAcentos(consulta).split(/\s+/).filter(Boolean);
    if (!tokens.length) return [];
    return estado.productos
      .filter(function (p) { return tokens.every(function (t) { return p.busqueda.indexOf(t) !== -1; }); })
      .map(function (p) { return { p: p, s: puntaje(p, tokens) }; });
  }

  function ordenar(lista, modo) {
    var a = lista.slice();
    var porNombre = function (x, y) { return nombreDe(x.p).localeCompare(nombreDe(y.p), "es"); };
    if (modo === "precio") a.sort(function (x, y) { return x.p.min - y.p.min; });
    else if (modo === "ahorro") a.sort(function (x, y) { return difMaxMin(y.p) - difMaxMin(x.p); });
    else if (modo === "nombre") a.sort(porNombre);
    else a.sort(function (x, y) { return y.s - x.s || porNombre(x, y); });
    return a;
  }

  function frecuentes() {
    var vistos = {}, salida = [];
    FRECUENTES.forEach(function (f) {
      var c = buscarProductos(f[1]).sort(function (a, b) { return b.p.n_cadenas - a.p.n_cadenas || b.s - a.s; })[0];
      if (c && !vistos[c.p.ean]) { vistos[c.p.ean] = 1; salida.push({ etiqueta: f[0], p: c.p }); }
    });
    return salida;
  }

  function buscar() {
    var q = estado.consulta.trim();
    var conBusqueda = q.length > 0;
    $("inicio").hidden = conBusqueda;
    $("busqueda-res").hidden = !conBusqueda;
    if (!conBusqueda) { pintarInicio(); return; }

    var cont = $("resultados"), titulo = $("titulo-resultados");
    vaciar(cont);
    var lista = ordenar(buscarProductos(q), $("orden").value);
    titulo.textContent = lista.length
      ? lista.length.toLocaleString("es-AR") + (lista.length === 1 ? " resultado" : " resultados") + " para “" + q + "”"
      : "No encontramos “" + q + "”. Probá con otra palabra o con la marca.";
    var totalPag = Math.max(1, Math.ceil(lista.length / POR_PAGINA));
    if (estado.pagina > totalPag - 1) estado.pagina = totalPag - 1;
    var desde = estado.pagina * POR_PAGINA;
    lista.slice(desde, desde + POR_PAGINA).forEach(function (r) { cont.appendChild(tarjeta(r.p)); });
    $("paginador").hidden = totalPag <= 1;
    $("pag-info").textContent = "Página " + (estado.pagina + 1) + " de " + totalPag;
    $("pag-ant").disabled = estado.pagina === 0;
    $("pag-sig").disabled = estado.pagina >= totalPag - 1;
  }

  /* ---------- ranking de cadenas ---------- */
  function filaRanking(i, nombre, r, p, tag) {
    var esMejor = i === 0 && p.n_cadenas > 1;
    var esCaro = i === p.n_cadenas - 1 && p.n_cadenas > 1;
    var li = h("li", { class: (esMejor ? "mejor " : "") + (esCaro ? "caro" : "") }, [
      h("span", { class: "pos", text: String(i + 1) }),
      h("span", { class: "cadena" }, [
        nombre,
        esMejor ? h("span", { class: "tag barato", text: "el más barato" }) : null,
        esCaro ? h("span", { class: "tag caro", text: "el más caro" }) : null
      ]),
      h("span", { class: "precio", text: pesos(r.precio) }),
      h("span", { class: "barra", "aria-hidden": "true" })
    ]);
    var sub = [];
    if (i > 0 && p.min > 0) {
      var extraPct = Math.round((r.precio / p.min - 1) * 100);
      if (extraPct >= 1) sub.push(h("span", { text: "+" + extraPct + "% que el más barato" }));
    }
    if (r.precio_unitario && p.unidad_base && UNIDAD[p.unidad_base]) {
      sub.push(h("span", { text: pesos(r.precio_unitario) + " por " + UNIDAD[p.unidad_base] }));
    }
    if (r.promo) {
      sub.push(h("span", { class: "promo", text: "Promo " + pesos(r.promo.precio) + (limpiarLeyenda(r.promo.leyenda) ? " · " + limpiarLeyenda(r.promo.leyenda) : "") }));
    }
    if (typeof r.var_semana_pct === "number" && Math.abs(r.var_semana_pct) >= 1) {
      sub.push(h("span", { class: "var " + (r.var_semana_pct > 0 ? "sube" : "baja"),
        text: (r.var_semana_pct > 0 ? "▲ " : "▼ ") + pct(r.var_semana_pct).replace(/^[+−]/, "") + " en la semana" }));
    }
    if (sub.length) li.appendChild(h("span", { class: "sub" }, sub));
    return li;
  }

  function ranking(p) {
    var nombres = Object.keys(p.cadenas).sort(function (a, b) { return p.cadenas[a].precio - p.cadenas[b].precio || a.localeCompare(b); });
    var ol = h("ol", { class: "ranking" });
    nombres.forEach(function (n, i) { ol.appendChild(filaRanking(i, n, p.cadenas[n], p)); });
    return ol;
  }

  function tarjeta(p, grande) {
    var dif = difMaxMin(p);
    var meta = [p.marca, p.presentacion].filter(Boolean).join(" · ");
    var enCanasta = estado.canasta[p.ean];
    var ahorro = p.n_cadenas > 1
      ? h("p", { class: "ahorro" }, ["Comprando en el más barato ahorrás ", h("strong", { text: num(p.ahorro_pct) + "%" }), " frente al más caro."])
      : h("p", { class: "ahorro", text: "Solo lo encontramos en " + Object.keys(p.cadenas)[0] + "." });
    return h("article", { class: "card" + (grande ? " grande" : "") }, [
      h("div", { class: "card-cab" }, [
        h("div", {}, [h("h3", { text: nombreDe(p) }), h("p", { class: "meta", text: meta })]),
        dif >= 1 ? h("span", { class: "dif", title: "El más caro cuesta " + dif + "% más que el más barato", text: "+" + dif + "%" }) : null
      ]),
      ranking(p),
      h("div", { class: "pie-card" }, [
        ahorro,
        h("button", { class: "btn btn-chico" + (enCanasta ? " btn-sec" : ""), type: "button", "data-agregar": p.ean,
          text: enCanasta ? "En tu canasta (" + enCanasta + ") · +1" : "Agregar a mi canasta" })
      ])
    ]);
  }

  /* ---------- portada ---------- */
  function pintarAtajos() {
    var cont = $("atajos");
    vaciar(cont);
    ATAJOS.forEach(function (t) { cont.appendChild(h("button", { class: "chip", type: "button", "data-atajo": t, text: t })); });
  }

  function pintarInicio() {
    var chips = $("chips-prod"), dest = $("destacado");
    vaciar(chips); vaciar(dest);
    estado.frecuentes.forEach(function (f) {
      chips.appendChild(h("button", { class: "chip", type: "button", "data-destacar": f.p.ean,
        "aria-pressed": f.p.ean === estado.destacado ? "true" : "false", text: f.etiqueta }));
    });
    if (estado.destacado && estado.porEan[estado.destacado]) dest.appendChild(tarjeta(estado.porEan[estado.destacado], true));
    pintarMiniCambios();
  }

  function pintarMiniCambios() {
    var sec = $("sec-mini"), ul = $("mini-cambios");
    vaciar(ul);
    var c = estado.cambios;
    if (!c || !c.fecha_referencia || (!c.suben.length && !c.bajan.length)) { sec.hidden = true; return; }
    var filas = c.bajan.slice(0, 5).concat(c.suben.slice(0, 5))
      .sort(function (a, b) { return Math.abs(b.var_pct) - Math.abs(a.var_pct); });
    filas.forEach(function (x) { ul.appendChild(filaCambio(x)); });
    sec.hidden = false;
  }

  /* ---------- canasta ---------- */
  function leerCanasta() {
    try { estado.canasta = JSON.parse(localStorage.getItem(CLAVE_CANASTA) || "{}") || {}; } catch (e) { estado.canasta = {}; }
  }
  function guardarCanasta() {
    try { localStorage.setItem(CLAVE_CANASTA, JSON.stringify(estado.canasta)); } catch (e) { /* modo privado */ }
  }
  function pintarBadge() {
    var n = Object.keys(estado.canasta).length;
    $("badge-canasta").hidden = n === 0;
    $("badge-canasta").textContent = n;
  }
  function depurarCanasta() {
    Object.keys(estado.canasta).forEach(function (e) { if (!estado.porEan[e]) delete estado.canasta[e]; });
    guardarCanasta();
    pintarBadge();
  }
  function cambiarCantidad(ean, delta) {
    var nueva = (estado.canasta[ean] || 0) + delta;
    if (nueva <= 0) delete estado.canasta[ean]; else estado.canasta[ean] = Math.min(nueva, 99);
    guardarCanasta();
    pintarBadge();
    pintarCanasta();
    buscar();
  }

  function calcularCanasta() {
    var items = Object.keys(estado.canasta).map(function (e) { return { p: estado.porEan[e], cant: estado.canasta[e] }; });
    var cadenas = Object.keys(estado.resumen.cadenas);
    var unica = {};
    cadenas.forEach(function (c) { unica[c] = { total: 0, faltan: 0 }; });
    var optimo = 0, peorSuma = 0;
    items.forEach(function (it) {
      var mejor = null;
      Object.keys(it.p.cadenas).forEach(function (c) {
        if (mejor === null || it.p.cadenas[c].precio < it.p.cadenas[mejor].precio) mejor = c;
      });
      it.cadena = mejor;
      it.precio = it.p.cadenas[mejor].precio;
      it.peor = it.p.max;
      optimo += it.precio * it.cant;
      peorSuma += it.peor * it.cant;
      cadenas.forEach(function (c) {
        if (it.p.cadenas[c]) unica[c].total += it.p.cadenas[c].precio * it.cant; else unica[c].faltan++;
      });
    });
    var completas = cadenas.filter(function (c) { return unica[c].faltan === 0; })
      .sort(function (a, b) { return unica[a].total - unica[b].total; });
    var incompletas = cadenas.filter(function (c) { return unica[c].faltan > 0; });
    var masCara = completas.length ? unica[completas[completas.length - 1]].total : peorSuma;
    return { items: items, optimo: optimo, unica: unica, completas: completas, incompletas: incompletas, masCara: masCara };
  }

  function pintarCanasta() {
    var cont = $("canasta");
    vaciar(cont);
    if (!estado.resumen) return;
    if (!Object.keys(estado.canasta).length) {
      cont.appendChild(h("div", { class: "vacio" }, [
        h("p", { text: "Tu canasta está vacía." }),
        h("a", { class: "btn", href: "#comparar", text: "Buscar productos" })
      ]));
      return;
    }
    var c = calcularCanasta();

    var ul = h("ul", { class: "items" });
    c.items.forEach(function (it) {
      ul.appendChild(h("li", {}, [
        h("div", {}, [h("strong", { text: nombreDe(it.p) }), h("div", { class: "meta", text: [it.p.marca, it.p.presentacion].filter(Boolean).join(" · ") })]),
        h("div", { class: "cantidad" }, [
          h("button", { type: "button", "aria-label": "Quitar uno", "data-cant": it.p.ean, "data-delta": "-1", text: "−" }),
          h("span", { text: String(it.cant) }),
          h("button", { type: "button", "aria-label": "Agregar uno", "data-cant": it.p.ean, "data-delta": "1", text: "+" })
        ])
      ]));
    });
    cont.appendChild(ul);

    /* tabla de ahorro: precio en el más caro (tachado) vs. precio donde conviene */
    var tb = h("table", { class: "tabla-ahorro" });
    c.items.forEach(function (it) {
      tb.appendChild(h("tr", {}, [
        h("td", { text: (it.cant > 1 ? it.cant + " × " : "") + nombreDe(it.p) }),
        h("td", {}, [it.peor > it.precio ? h("s", { text: pesos(it.peor * it.cant) }) : null]),
        h("td", {}, [pesos(it.precio * it.cant), h("span", { class: "donde", text: it.cadena })])
      ]));
    });
    var menos = c.masCara > 0 ? Math.round((1 - c.optimo / c.masCara) * 100) : 0;
    var panelA = h("div", { class: "panel" }, [
      h("h3", { text: "Dónde conviene comprar cada cosa" }),
      tb,
      h("div", { class: "totales" }, [
        h("div", { class: "fila caro" }, [h("span", { text: "En el súper más caro" }), h("b", { text: pesos(c.masCara) })]),
        h("div", { class: "fila barato" }, [
          h("span", {}, ["Repartiendo la compra", menos > 0 ? h("span", { class: "menos", text: "−" + menos + "%" }) : null]),
          h("b", { text: pesos(c.optimo) })
        ])
      ])
    ]);

    /* ranking de cadenas si comprás todo en una sola */
    var ol = h("ol", { class: "ranking" });
    c.completas.forEach(function (k, i) {
      var esMejor = i === 0 && c.completas.length > 1;
      var esCaro = i === c.completas.length - 1 && c.completas.length > 1;
      ol.appendChild(h("li", { class: (esMejor ? "mejor " : "") + (esCaro ? "caro" : "") }, [
        h("span", { class: "pos", text: String(i + 1) }),
        h("span", { class: "cadena" }, [k, esMejor ? h("span", { class: "tag barato", text: "el más barato" }) : null, esCaro ? h("span", { class: "tag caro", text: "el más caro" }) : null]),
        h("span", { class: "precio", text: pesos(c.unica[k].total) }),
        h("span", { class: "barra", "aria-hidden": "true" })
      ]));
      if (i > 0 && c.unica[c.completas[0]].total > 0) {
        var extra = Math.round((c.unica[k].total / c.unica[c.completas[0]].total - 1) * 100);
        if (extra >= 1) ol.lastChild.appendChild(h("span", { class: "sub" }, [h("span", { text: "+" + extra + "% que el más barato" })]));
      }
    });
    c.incompletas.forEach(function (k) {
      ol.appendChild(h("li", {}, [
        h("span", { class: "pos", text: "–" }),
        h("span", { class: "cadena" }, [k, h("div", { class: "falta", text: "No tiene " + c.unica[k].faltan + (c.unica[k].faltan === 1 ? " producto" : " productos") })]),
        h("span", { class: "precio falta", text: "–" })
      ]));
    });
    var panelB = h("div", { class: "panel" }, [h("h3", { text: "Si comprás todo en una sola cadena" }), ol]);
    if (c.completas.length) {
      var dif = c.unica[c.completas[0]].total - c.optimo;
      panelB.appendChild(h("p", { class: "ahorro", text: dif > 0.5
        ? "Repartiendo la compra ahorrás " + pesos(dif) + " frente a comprar todo en " + c.completas[0] + "."
        : "Comprar todo en " + c.completas[0] + " ya es la opción más barata." }));
    }

    cont.appendChild(h("div", { class: "resumen" }, [panelA, panelB]));
    cont.appendChild(h("p", {}, [h("button", { class: "btn btn-texto", type: "button", "data-vaciar": "1", text: "Vaciar canasta" })]));
  }

  /* ---------- cambios ---------- */
  function filaCambio(x) {
    var sube = x.var_pct > 0;
    return h("li", {}, [
      h("strong", { text: x.nombre }),
      h("span", { class: "pill " + (sube ? "sube" : "baja"), text: (sube ? "▲ " : "▼ ") + num(Math.abs(x.var_pct)) + "%" }),
      h("span", { class: "detalle", text: x.supermercado + " · " + pesos(x.precio_antes) + " → " + pesos(x.precio_ahora) })
    ]);
  }

  function pintarCambios() {
    var suben = $("suben"), bajan = $("bajan"), nota = $("cambios-nota");
    vaciar(suben); vaciar(bajan);
    var c = estado.cambios;
    if (!c || !c.fecha_referencia) {
      nota.textContent = "Todavía no hay una semana de historial para mostrar variaciones. Volvé en unos días.";
      return;
    }
    nota.textContent = "Cambio del precio de lista por cadena, entre el " + fechaCorta(c.fecha_referencia) + " y el " +
      fechaCorta(estado.resumen.fecha_datos) + ". Hasta 50 productos de cada lado, ordenados por la variación más grande.";
    [[suben, c.suben], [bajan, c.bajan]].forEach(function (par) {
      if (!par[1].length) par[0].appendChild(h("li", { text: "Sin cambios destacados." }));
      par[1].forEach(function (x) { par[0].appendChild(filaCambio(x)); });
    });
  }

  /* ---------- sucursales ---------- */
  function pintarSucursales() {
    var cont = $("sucursales");
    vaciar(cont);
    if (!estado.sucursales.length) {
      cont.appendChild(h("p", { class: "nota", text: "No hay información de sucursales disponible." }));
      return;
    }
    var grupos = {};
    estado.sucursales.forEach(function (s) { (grupos[s.supermercado] = grupos[s.supermercado] || []).push(s); });
    Object.keys(grupos).sort().forEach(function (cad) {
      var ul = h("ul");
      grupos[cad].forEach(function (s) {
        var li = h("li", {}, [h("strong", { text: s.nombre || ("Sucursal " + s.id_sucursal) }), h("div", { class: "meta", text: s.direccion || "" })]);
        if (typeof s.latitud === "number" && typeof s.longitud === "number") {
          li.appendChild(h("a", { href: "https://www.google.com/maps?q=" + s.latitud + "," + s.longitud, target: "_blank", rel: "noopener", text: "Ver en el mapa" }));
        }
        ul.appendChild(li);
      });
      cont.appendChild(h("div", { class: "sucursal-grupo" }, [h("h3", { text: cad }), ul]));
    });
  }

  /* ---------- navegación y eventos ---------- */
  function mostrarVista() {
    var vista = (location.hash || "#comparar").slice(1);
    if (!document.getElementById("vista-" + vista)) vista = "comparar";
    Array.prototype.forEach.call(document.querySelectorAll(".vista"), function (s) { s.hidden = s.id !== "vista-" + vista; });
    Array.prototype.forEach.call(document.querySelectorAll(".menu a"), function (a) {
      if (a.getAttribute("data-vista") === vista) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    window.scrollTo(0, 0);
  }

  function nuevaConsulta(texto) {
    $("q").value = texto;
    estado.consulta = texto;
    estado.pagina = 0;
    buscar();
  }

  document.addEventListener("click", function (ev) {
    var t = ev.target.closest("[data-agregar],[data-atajo],[data-cant],[data-vaciar],[data-destacar]");
    if (!t) return;
    if (t.hasAttribute("data-agregar")) cambiarCantidad(t.getAttribute("data-agregar"), 1);
    else if (t.hasAttribute("data-atajo")) nuevaConsulta(t.getAttribute("data-atajo"));
    else if (t.hasAttribute("data-destacar")) { estado.destacado = t.getAttribute("data-destacar"); pintarInicio(); }
    else if (t.hasAttribute("data-cant")) cambiarCantidad(t.getAttribute("data-cant"), Number(t.getAttribute("data-delta")));
    else if (t.hasAttribute("data-vaciar")) { estado.canasta = {}; guardarCanasta(); pintarBadge(); pintarCanasta(); buscar(); }
  });

  $("form-busqueda").addEventListener("submit", function (e) { e.preventDefault(); $("q").blur(); });
  $("q").addEventListener("input", function () { estado.consulta = this.value; estado.pagina = 0; buscar(); });
  $("orden").addEventListener("change", function () { estado.pagina = 0; buscar(); });
  function irAPagina(delta) {
    estado.pagina = Math.max(0, estado.pagina + delta);
    buscar();
    $("titulo-resultados").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  $("pag-ant").addEventListener("click", function () { irAPagina(-1); });
  $("pag-sig").addEventListener("click", function () { irAPagina(1); });
  window.addEventListener("hashchange", mostrarVista);

  mostrarVista();
  iniciar();
})();
