#!/usr/bin/env python3
"""
Pipeline de datos (Fase 1, pasos 3 a 6) para el comparador de supermercados
de Bahía Blanca.

Toma los CSV que genera sepa_bahia_blanca.py (salida/precios_bahia_blanca_<fecha>.csv)
y hace:

  3. Normalización  EAN, nombres, marcas y unidades (precio por kg / litro / unidad).
  4. Calidad        descarta precios inválidos, duplicados y outliers; deja un log.
  5. Historial      guarda en SQLite (datos/precios.sqlite) solo los precios que cambian.
  6. Salida         JSON para el sitio y un CSV comparador para analizar en Excel.

Salidas:
  datos/precios.sqlite              historial (se versiona en git, es chico)
  docs/data/productos.json          un registro por producto con precio por cadena
  docs/data/cambios_semana.json     mayores subas y bajas de la semana
  docs/data/resumen.json            conteos, fecha de los datos, descartes por motivo
  docs/data/sucursales.json         sucursales relevadas
  salida/precios_<fecha>.xlsx     Excel con 3 hojas: Comparador, Por sucursal, Descartados
  salida/comparador_<fecha>.csv   lo mismo en CSV legible (separador ';' y coma decimal)
  salida/precios_por_sucursal_<fecha>.csv   un precio por producto y sucursal
  salida/descartes_<fecha>.csv    log de calidad: qué se descartó y por qué

Uso:
  python pipeline_sepa.py                    # procesa el CSV más reciente de salida/
  python pipeline_sepa.py --fecha 2026-11-27 # un día puntual
  python pipeline_sepa.py --reconstruir      # borra el historial y reprocesa todos los días

Solo usa la librería estándar de Python (3.8+).
"""

import argparse
import csv
import json
import re
import sqlite3
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

PATRON_ARCHIVO = "precios_bahia_blanca_*.csv"
FACTOR_OUTLIER = 4.0        # un precio más de 4 veces o menos de 1/4 de la mediana se descarta
PRECIO_MAXIMO = 5_000_000   # tope de cordura
VARIACION_MAXIMA = 100.0    # variaciones de precio mayores a 100% no se publican (probable error)
TOP_CAMBIOS = 50

SIN_MARCA = {"", "-", "--", "s/m", "sm", "sin marca", "s/marca", "n/a", "na", "null", "none"}

# alias de unidad -> (unidad base, factor para llevar a la base)
UNIDADES = {}
for _alias, _base, _factor in [
    ("kg kgs kilo kilos kilogramo kilogramos", "kg", 1.0),
    ("g gr grs gramo gramos", "kg", 0.001),
    ("l lt lts ltr ltrs litro litros", "l", 1.0),
    ("ml cc cm3 mililitro mililitros", "l", 0.001),
    ("un u uni unid unidad unidades", "un", 1.0),
    ("m mt mts metro metros", "m", 1.0),
    ("cm centimetro centimetros", "m", 0.01),
]:
    for _a in _alias.split():
        UNIDADES[_a] = (_base, _factor)


# ==========================================================================
# 3. Normalización
# ==========================================================================
def numero(valor):
    try:
        x = float(str(valor).replace(",", ".").strip())
        return x if x == x else None  # descarta NaN
    except (ValueError, TypeError):
        return None


# alias de unidad -> símbolo para mostrar
SIMBOLOS = {}
for _alias, _simbolo in [
    ("kg kgs kilo kilos kilogramo kilogramos", "kg"),
    ("g gr grs gramo gramos", "g"),
    ("l lt lts ltr ltrs litro litros", "L"),
    ("ml cc cm3 mililitro mililitros", "ml"),
    ("un u uni unid unidad unidades", "un"),
    ("m mt mts metro metros", "m"),
    ("cm centimetro centimetros", "cm"),
]:
    for _a in _alias.split():
        SIMBOLOS[_a] = _simbolo

ETIQUETA_BASE = {"kg": "kilo", "l": "litro", "un": "unidad", "m": "metro"}

MOTIVOS = {
    "precio_invalido": "Precio vacío o en cero",
    "precio_absurdo": "Precio fuera de rango",
    "sin_ean_valido": "Sin código de barras (EAN) válido",
    "duplicado": "Producto repetido en la misma sucursal",
    "outlier_en_cadena": "Precio muy distinto al de otras sucursales de la cadena",
    "outlier_entre_cadenas": "Precio muy distinto al de las otras cadenas",
    "variacion_extrema_no_publicada": "Variación semanal mayor a 100% (no se publica)",
}


def normalizar_ean(valor):
    """Devuelve el EAN como GTIN de 13 dígitos, o '' si no parece un código válido."""
    digitos = re.sub(r"\D", "", str(valor or ""))
    sin_ceros = digitos.lstrip("0")
    if len(sin_ceros) < 7:          # PLU internos, códigos de balanza, vacíos
        return ""
    return sin_ceros.zfill(13) if len(sin_ceros) <= 13 else sin_ceros


def sin_acentos(texto):
    return "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")


def limpiar_texto(texto):
    return re.sub(r"\s+", " ", str(texto or "")).strip()


def nombre_legible(texto):
    t = limpiar_texto(texto)
    if t.isupper():
        t = t.title()
        t = re.sub(r"(?<=\d)(Ml|Cc|Gr|Grs|Kg|Kgs|Lt|Lts|G|L)\b", lambda m: m.group(1).lower(), t)
    return t


def marca_legible(texto):
    t = limpiar_texto(texto)
    if t.lower() in SIN_MARCA:
        return ""
    return t.title() if t.isupper() else t


CANTIDAD_RE = re.compile(
    r"(?<![\w.,])(?:x\s*)?\d+(?:[.,]\d+)?\s*"
    r"(?:kgs?|grs?|g|ml|cc|cm3|lts?|ltr|l|un|u|unid|unidades|mts?|m|cm)\b\.?", re.I)


def sin_acentos_igual_largo(texto):
    """Quita acentos sin cambiar el largo del texto (para ubicar posiciones)."""
    return "".join(unicodedata.normalize("NFD", c)[0] for c in texto)


def separar_producto(descripcion, marca):
    """Devuelve el nombre del producto sin la marca ni el contenido (500 g, 1 L, etc.)."""
    texto = limpiar_texto(descripcion)
    resultado = texto
    if marca and marca.lower() not in SIN_MARCA:
        plano = sin_acentos_igual_largo(resultado).lower()
        patron = re.compile(r"(?<!\w)" + re.escape(sin_acentos_igual_largo(marca).lower()) + r"(?!\w)")
        partes, ultimo = [], 0
        for m in patron.finditer(plano):
            partes.append(resultado[ultimo:m.start()])
            ultimo = m.end()
        partes.append(resultado[ultimo:])
        resultado = " ".join(partes)
    resultado = CANTIDAD_RE.sub(" ", resultado)
    resultado = re.sub(r"\s+", " ", resultado)
    resultado = re.sub(r"^[\s\-/,.;:]+|[\s\-/,.;:]+$", "", resultado)
    resultado = re.sub(r"(?:\s+(?:x|c/|de|en|por))+$", "", resultado, flags=re.I).strip()
    return resultado if len(resultado) >= 3 else texto


def a_base(cantidad, unidad):
    """(cantidad, unidad) -> (unidad_base, cantidad_en_base) o (None, None)."""
    q = numero(cantidad)
    u = UNIDADES.get(limpiar_texto(unidad).lower().replace(".", ""))
    if q is None or q <= 0 or u is None:
        return None, None
    return u[0], q * u[1]


def texto_presentacion(cantidad, unidad):
    q = numero(cantidad)
    u = limpiar_texto(unidad)
    if q is None or q <= 0:
        return ""
    simbolo = SIMBOLOS.get(u.lower().replace(".", ""), u.lower())
    return f"{q:g}".replace(".", ",") + f" {simbolo}"


def normalizar_fila(f):
    """Una fila del CSV de la etapa 1/2 -> fila normalizada con precio unitario."""
    precio = numero(f.get("precio_lista"))
    base, qb = a_base(f.get("cantidad_presentacion"), f.get("unidad_presentacion"))
    unitario = round(precio / qb, 2) if (precio and qb) else None
    if unitario is None:  # alternativa: el precio de referencia que informa el comercio
        base2, qb2 = a_base(f.get("cantidad_referencia"), f.get("unidad_referencia"))
        pref = numero(f.get("precio_referencia"))
        if qb2 and pref and pref > 0:
            base, unitario = base2, round(pref / qb2, 2)
    promo = numero(f.get("promo1_precio"))
    return {
        "supermercado": limpiar_texto(f.get("supermercado")),
        "id_comercio": int(numero(f.get("id_comercio")) or 0),
        "id_bandera": int(numero(f.get("id_bandera")) or 0),
        "id_sucursal": int(numero(f.get("id_sucursal")) or 0),
        # códigos internos del comercio (es_ean = 0) no sirven para comparar entre cadenas
        "sucursal_nombre": limpiar_texto(f.get("sucursal_nombre")),
        "sucursal_direccion": limpiar_texto(f.get("sucursal_direccion")),
        "ean": "" if str(f.get("es_ean", "")).strip() in ("0", "false", "False") else normalizar_ean(f.get("ean")),
        "descripcion": limpiar_texto(f.get("descripcion")),
        "marca": limpiar_texto(f.get("marca")),
        "presentacion": texto_presentacion(f.get("cantidad_presentacion"), f.get("unidad_presentacion")),
        "unidad_base": base or "",
        "precio": precio,
        "precio_unitario": unitario,
        "promo_precio": promo if (promo and precio and 0 < promo < precio) else None,
        "promo_leyenda": limpiar_texto(f.get("promo1_leyenda")),
    }


# ==========================================================================
# 4. Calidad
# ==========================================================================
def descarte(motivo, f, detalle=""):
    return {"motivo": motivo, "supermercado": f["supermercado"], "id_sucursal": f["id_sucursal"],
            "ean": f["ean"], "descripcion": f["descripcion"], "precio": f["precio"], "detalle": detalle}


def filtrar_calidad(filas, factor=FACTOR_OUTLIER):
    """Devuelve (filas_buenas, lista_de_descartes)."""
    descartes, paso = [], []

    # a) precio y EAN válidos
    for f in filas:
        if f["precio"] is None or f["precio"] <= 0:
            descartes.append(descarte("precio_invalido", f))
        elif f["precio"] > PRECIO_MAXIMO:
            descartes.append(descarte("precio_absurdo", f))
        elif not f["ean"]:
            descartes.append(descarte("sin_ean_valido", f))
        else:
            paso.append(f)

    # b) duplicados (misma sucursal y EAN el mismo día): queda el primero
    vistos, sin_dup = set(), []
    for f in paso:
        k = (f["id_comercio"], f["id_bandera"], f["id_sucursal"], f["ean"])
        if k in vistos:
            descartes.append(descarte("duplicado", f))
        else:
            vistos.add(k)
            sin_dup.append(f)

    # c) outliers dentro de la misma cadena (entre sus sucursales)
    grupos = defaultdict(list)
    for f in sin_dup:
        grupos[(f["supermercado"], f["ean"])].append(f)
    paso = []
    for obs in grupos.values():
        if len(obs) >= 3:
            med = statistics.median(o["precio"] for o in obs)
            for o in obs:
                if o["precio"] > med * factor or o["precio"] < med / factor:
                    descartes.append(descarte("outlier_en_cadena", o, f"mediana de la cadena {med:.2f}"))
                else:
                    paso.append(o)
        else:
            paso.extend(obs)

    # d) outliers entre cadenas (solo si hay 3 o más para poder comparar)
    por_ean = defaultdict(lambda: defaultdict(list))
    for f in paso:
        por_ean[f["ean"]][f["supermercado"]].append(f)
    buenas = []
    for ean, cadenas in por_ean.items():
        medianas = {c: statistics.median(o["precio"] for o in obs) for c, obs in cadenas.items()}
        malas = set()
        if len(medianas) >= 3:
            for c, m in medianas.items():
                resto = statistics.median(v for k, v in medianas.items() if k != c)
                if m > resto * factor or m < resto / factor:
                    malas.add(c)
        for c, obs in cadenas.items():
            if c in malas:
                for o in obs:
                    descartes.append(descarte("outlier_entre_cadenas", o,
                                              f"cadena {medianas[c]:.2f} vs resto {statistics.median(v for k, v in medianas.items() if k != c):.2f}"))
            else:
                buenas.extend(obs)
    return buenas, descartes


# ==========================================================================
# 5. Historial (SQLite, solo guarda cuando el precio cambia)
# ==========================================================================
ESQUEMA = """
CREATE TABLE IF NOT EXISTS fechas (
    fecha TEXT PRIMARY KEY, filas INTEGER, descartadas INTEGER);
CREATE TABLE IF NOT EXISTS historial (
    id_comercio INTEGER, id_bandera INTEGER, id_sucursal INTEGER, ean TEXT, fecha TEXT,
    supermercado TEXT, precio REAL, precio_unitario REAL,
    PRIMARY KEY (id_comercio, id_bandera, id_sucursal, ean, fecha)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS productos (
    ean TEXT PRIMARY KEY, nombre TEXT, marca TEXT, presentacion TEXT, unidad_base TEXT, actualizado TEXT);
"""


def abrir_db(ruta, reconstruir=False):
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if reconstruir and ruta.exists():
        ruta.unlink()
    con = sqlite3.connect(ruta)
    con.executescript(ESQUEMA)
    return con


def ultimos_precios(con, hasta_fecha):
    """Último precio conocido por sucursal y EAN con fecha <= hasta_fecha."""
    q = """SELECT h.id_comercio, h.id_bandera, h.id_sucursal, h.ean, h.supermercado, h.precio
           FROM historial h JOIN (
               SELECT id_comercio, id_bandera, id_sucursal, ean, MAX(fecha) AS f
               FROM historial WHERE fecha <= ? GROUP BY id_comercio, id_bandera, id_sucursal, ean) m
           ON h.id_comercio = m.id_comercio AND h.id_bandera = m.id_bandera
          AND h.id_sucursal = m.id_sucursal AND h.ean = m.ean AND h.fecha = m.f"""
    return con.execute(q, (hasta_fecha,)).fetchall()


def precios_por_cadena(con, hasta_fecha):
    """(supermercado, ean) -> mediana de los últimos precios de sus sucursales al día pedido."""
    acum = defaultdict(list)
    for _, _, _, ean, sup, precio in ultimos_precios(con, hasta_fecha):
        acum[(sup, ean)].append(precio)
    return {k: statistics.median(v) for k, v in acum.items()}


def guardar_historial(con, fecha, filas, n_descartadas):
    """Inserta solo los precios que cambiaron respecto del último conocido."""
    dia_anterior = (datetime.strptime(fecha, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    con.execute("DELETE FROM historial WHERE fecha >= ?", (fecha,))  # permite reprocesar el mismo día
    previo = {(c, b, s, e): p for c, b, s, e, _, p in ultimos_precios(con, dia_anterior)}
    nuevos = []
    for f in filas:
        k = (f["id_comercio"], f["id_bandera"], f["id_sucursal"], f["ean"])
        if k not in previo or abs(previo[k] - f["precio"]) > 0.004:
            nuevos.append((*k, fecha, f["supermercado"], f["precio"], f["precio_unitario"]))
    con.executemany("INSERT OR REPLACE INTO historial VALUES (?,?,?,?,?,?,?,?)", nuevos)
    con.execute("INSERT OR REPLACE INTO fechas VALUES (?,?,?)", (fecha, len(filas), n_descartadas))
    con.commit()
    return len(nuevos)


def fecha_referencia(con, fecha, dias_atras):
    """Última fecha procesada <= fecha - dias_atras (o None)."""
    limite = (datetime.strptime(fecha, "%Y-%m-%d") - timedelta(days=dias_atras)).strftime("%Y-%m-%d")
    fila = con.execute("SELECT MAX(fecha) FROM fechas WHERE fecha <= ?", (limite,)).fetchone()
    return fila[0] if fila and fila[0] else None


# ==========================================================================
# 6. Salida: consolidación por producto y archivos
# ==========================================================================
def moda(valores, por_defecto=""):
    valores = [v for v in valores if v]
    return Counter(valores).most_common(1)[0][0] if valores else por_defecto


def variacion(ahora, antes):
    if not antes or antes <= 0:
        return None
    v = (ahora - antes) / antes * 100
    return round(v, 1) if abs(v) <= VARIACION_MAXIMA else None


def consolidar(filas, ref_dia, ref_semana):
    """Arma un registro por EAN con el precio de cada cadena (mediana de sus sucursales)."""
    por_ean = defaultdict(list)
    for f in filas:
        por_ean[f["ean"]].append(f)

    productos = []
    for ean, obs in por_ean.items():
        desc_raw = moda([o["descripcion"] for o in obs])
        marca_raw = moda([o["marca"] for o in obs])
        nombre = nombre_legible(desc_raw)
        marca = marca_legible(marca_raw)
        producto = nombre_legible(separar_producto(desc_raw, marca_raw))
        unidad_base = moda([o["unidad_base"] for o in obs])
        presentacion = moda([o["presentacion"] for o in obs])

        cadenas = {}
        for sup in sorted({o["supermercado"] for o in obs}):
            propios = [o for o in obs if o["supermercado"] == sup]
            precio = round(statistics.median(o["precio"] for o in propios), 2)
            unit = [o["precio_unitario"] for o in propios if o["precio_unitario"]]
            promos = [o for o in propios if o["promo_precio"]]
            reg = {"precio": precio, "sucursales": len(propios)}
            if unit:
                reg["precio_unitario"] = round(statistics.median(unit), 2)
            if promos:
                mejor = min(promos, key=lambda o: o["promo_precio"])
                reg["promo"] = {"precio": mejor["promo_precio"], "leyenda": mejor["promo_leyenda"]}
            v_dia = variacion(precio, ref_dia.get((sup, ean)))
            v_sem = variacion(precio, ref_semana.get((sup, ean)))
            if v_dia is not None:
                reg["var_dia_pct"] = v_dia
            if v_sem is not None:
                reg["var_semana_pct"] = v_sem
            cadenas[sup] = reg

        precios = {s: r["precio"] for s, r in cadenas.items()}
        minimo, maximo = min(precios.values()), max(precios.values())
        barato = sorted(s for s, p in precios.items() if p == minimo)[0]
        productos.append({
            "ean": ean,
            "nombre": nombre,
            "producto": producto,
            "marca": marca,
            "presentacion": presentacion,
            "unidad_base": unidad_base,
            "busqueda": sin_acentos(f"{nombre} {marca} {ean}").lower(),
            "cadenas": cadenas,
            "n_cadenas": len(cadenas),
            "min": minimo,
            "mediana": round(statistics.median(precios.values()), 2),
            "max": maximo,
            "barato": barato,
            "ahorro_pct": round((maximo - minimo) / maximo * 100, 1) if len(cadenas) >= 2 else None,
        })
    productos.sort(key=lambda p: (p["nombre"].lower(), p["ean"]))
    return productos


def armar_cambios(productos, fecha_ref_semana):
    cambios = []
    for p in productos:
        for sup, r in p["cadenas"].items():
            v = r.get("var_semana_pct")
            if v is not None and abs(v) >= 1:
                antes = round(r["precio"] / (1 + v / 100), 2)
                cambios.append({"ean": p["ean"], "nombre": p["nombre"], "marca": p["marca"],
                                "supermercado": sup, "precio_antes": antes,
                                "precio_ahora": r["precio"], "var_pct": v})
    suben = sorted((c for c in cambios if c["var_pct"] > 0), key=lambda c: -c["var_pct"])[:TOP_CAMBIOS]
    bajan = sorted((c for c in cambios if c["var_pct"] < 0), key=lambda c: c["var_pct"])[:TOP_CAMBIOS]
    return {"fecha_referencia": fecha_ref_semana, "productos_con_cambio": len(cambios),
            "suben": suben, "bajan": bajan}


def leer_sucursales(carpeta):
    ruta = Path(carpeta) / "sucursales_bahia_blanca.csv"
    if not ruta.exists():
        return []
    salida = []
    with open(ruta, newline="", encoding="utf-8-sig") as f:
        for s in csv.DictReader(f):
            salida.append({
                "supermercado": s.get("supermercado", ""),
                "id_comercio": s.get("id_comercio", ""),
                "id_bandera": s.get("id_bandera", ""),
                "id_sucursal": s.get("id_sucursal", ""),
                "nombre": limpiar_texto(s.get("sucursales_nombre")),
                "direccion": limpiar_texto(f"{s.get('sucursales_calle', '')} {s.get('sucursales_numero', '')}"),
                "latitud": numero(s.get("sucursales_latitud")),
                "longitud": numero(s.get("sucursales_longitud")),
            })
    return salida


def escribir_json(ruta, datos, compacto=True):
    with open(ruta, "w", encoding="utf-8") as f:
        if compacto:
            json.dump(datos, f, ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump(datos, f, ensure_ascii=False, indent=2)


def filas_comparador(productos, cadenas):
    enc = ["Código de barras (EAN)", "Producto", "Marca", "Contenido", "Unidad de comparación"]
    enc += [f"Precio {c} ($)" for c in cadenas]
    enc += [f"Precio por kg/L/un {c} ($)" for c in cadenas]
    enc += ["Precio mínimo ($)", "Precio mediano ($)", "Precio máximo ($)", "Más barato en",
            "Diferencia entre el más caro y el más barato (%)", "Cadenas que lo venden"]
    filas = []
    for p in productos:
        fila = [p["ean"], p["producto"], p["marca"], p["presentacion"], ETIQUETA_BASE.get(p["unidad_base"], "")]
        fila += [p["cadenas"][c]["precio"] if c in p["cadenas"] else None for c in cadenas]
        fila += [p["cadenas"].get(c, {}).get("precio_unitario") for c in cadenas]
        fila += [p["min"], p["mediana"], p["max"], p["barato"], p["ahorro_pct"], p["n_cadenas"]]
        filas.append(fila)
    return enc, filas


def filas_por_sucursal(buenas, productos, fecha):
    canon = {p["ean"]: p for p in productos}
    enc = ["Fecha", "Supermercado", "Sucursal", "Dirección", "Código de barras (EAN)", "Producto", "Marca",
           "Contenido", "Precio ($)", "Precio por kg/L/un ($)", "Unidad de comparación",
           "Precio con promoción ($)", "Promoción"]
    filas = []
    for f in buenas:
        p = canon[f["ean"]]
        filas.append([fecha, f["supermercado"], f["sucursal_nombre"] or f["id_sucursal"], f["sucursal_direccion"],
                      f["ean"], p["producto"], p["marca"], p["presentacion"], f["precio"], f["precio_unitario"],
                      ETIQUETA_BASE.get(f["unidad_base"], ""), f["promo_precio"], f["promo_leyenda"]])
    filas.sort(key=lambda r: (r[5].lower(), r[1], str(r[2])))
    return enc, filas


def filas_descartes(descartes):
    enc = ["Motivo", "Supermercado", "Sucursal", "Código de barras (EAN)", "Descripción", "Precio ($)", "Detalle"]
    filas = [[MOTIVOS.get(d["motivo"], d["motivo"]), d["supermercado"], d["id_sucursal"], d["ean"],
              d["descripcion"], d["precio"], d["detalle"]] for d in descartes]
    return enc, filas


def _celda_csv(valor, es_codigo):
    if valor is None:
        return ""
    if isinstance(valor, float):
        return f"{valor:.2f}".replace(".", ",")      # coma decimal, como Excel en castellano
    if es_codigo and valor:
        return f'="{valor}"'                          # Excel no pasa el EAN a notación científica
    return valor


def escribir_csv_legible(ruta, encabezados, filas):
    """CSV con ';' como separador y coma decimal: se abre en columnas en Excel en castellano."""
    codigos = {i for i, e in enumerate(encabezados) if e.startswith("Código de barras")}
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(encabezados)
        for fila in filas:
            w.writerow([_celda_csv(v, i in codigos) for i, v in enumerate(fila)])


def escribir_excel(ruta, hojas):
    """hojas = [(nombre, encabezados, filas, anchos)]. Devuelve False si falta openpyxl."""
    try:
        from openpyxl import Workbook
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return False
    wb = Workbook(write_only=True)
    for nombre, enc, filas, anchos in hojas:
        ws = wb.create_sheet(nombre)
        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[get_column_letter(i)].width = ancho
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(enc))}{max(len(filas), 1) + 1}"
        cabecera = []
        for texto in enc:
            c = WriteOnlyCell(ws, value=texto)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F4E78")
            c.alignment = Alignment(wrap_text=True, vertical="center")
            cabecera.append(c)
        ws.append(cabecera)
        for fila in filas:
            ws.append(fila)
    wb.save(ruta)
    return True


# ==========================================================================
# Orquestación
# ==========================================================================
def fecha_de_archivo(ruta):
    return re.search(r"(\d{4}-\d{2}-\d{2})", ruta.name).group(1)


def procesar_dia(ruta_csv, fecha, con, args, entrada):
    print(f"\n=== {fecha} ({ruta_csv.name}) ===")
    with open(ruta_csv, newline="", encoding="utf-8-sig") as f:
        crudas = list(csv.DictReader(f))
    if crudas and "es_ean" not in crudas[0]:
        sys.exit(f"{ruta_csv.name} es de una versión anterior (sin id_producto). "
                 "Volvé a correr sepa_bahia_blanca.py para regenerarlo.")
    print(f"3. Normalización: {len(crudas):,} filas leídas")
    filas = [normalizar_fila(f) for f in crudas]

    buenas, descartes = filtrar_calidad(filas, args.factor)
    motivos = Counter(d["motivo"] for d in descartes)
    if filas and motivos.get("sin_ean_valido", 0) > 0.8 * len(filas):
        print("   AVISO: más del 80% de las filas no tiene EAN válido. Revisá la columna 'ean' del CSV.")
    print(f"4. Calidad: {len(buenas):,} filas válidas, {len(descartes):,} descartadas "
          + (f"({', '.join(f'{m}: {n}' for m, n in motivos.items())})" if motivos else ""))

    ref_dia_f = fecha_referencia(con, fecha, 1)
    ref_sem_f = fecha_referencia(con, fecha, 7)
    ref_dia = precios_por_cadena(con, ref_dia_f) if ref_dia_f else {}
    ref_sem = precios_por_cadena(con, ref_sem_f) if ref_sem_f else {}

    nuevos = guardar_historial(con, fecha, buenas, len(descartes))
    print(f"5. Historial: {nuevos:,} precios nuevos o modificados guardados")

    productos = consolidar(buenas, ref_dia, ref_sem)
    # variaciones extremas: no se publican, quedan registradas en el log
    for p in productos:
        for sup in p["cadenas"]:
            ant = ref_sem.get((sup, p["ean"]))
            ahora = p["cadenas"][sup]["precio"]
            if ant and ant > 0 and abs((ahora - ant) / ant * 100) > VARIACION_MAXIMA:
                descartes.append({"motivo": "variacion_extrema_no_publicada", "supermercado": sup,
                                  "id_sucursal": "", "ean": p["ean"], "descripcion": p["nombre"],
                                  "precio": ahora, "detalle": f"antes {ant:.2f} ({ref_sem_f})"})

    cadenas = sorted({s for p in productos for s in p["cadenas"]})
    sucursales = leer_sucursales(entrada)
    resumen = {
        "fecha_datos": fecha,
        "generado_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fuente": "SEPA - Precios Claros (Secretaría de Comercio de la Nación), licencia CC BY 4.0",
        "productos": len(productos),
        "productos_comparables": sum(1 for p in productos if p["n_cadenas"] >= 2),
        "cadenas": {c: {"productos": sum(1 for p in productos if c in p["cadenas"]),
                        "sucursales": len({(f["id_comercio"], f["id_sucursal"]) for f in buenas
                                           if f["supermercado"] == c})} for c in cadenas},
        "fecha_referencia_dia": ref_dia_f,
        "fecha_referencia_semana": ref_sem_f,
        "descartes_por_motivo": dict(Counter(d["motivo"] for d in descartes)),
    }

    data = Path(args.data)
    data.mkdir(parents=True, exist_ok=True)
    escribir_json(data / "productos.json", {"fecha_datos": fecha, "cadenas": cadenas, "productos": productos})
    escribir_json(data / "cambios_semana.json", armar_cambios(productos, ref_sem_f), compacto=False)
    escribir_json(data / "resumen.json", resumen, compacto=False)
    escribir_json(data / "sucursales.json", sucursales, compacto=False)

    Path(entrada).mkdir(parents=True, exist_ok=True)
    carpeta = Path(entrada)
    enc_c, fil_c = filas_comparador(productos, cadenas)
    enc_s, fil_s = filas_por_sucursal(buenas, productos, fecha)
    enc_d, fil_d = filas_descartes(descartes)
    escribir_csv_legible(carpeta / f"comparador_{fecha}.csv", enc_c, fil_c)
    escribir_csv_legible(carpeta / f"precios_por_sucursal_{fecha}.csv", enc_s, fil_s)
    escribir_csv_legible(carpeta / f"descartes_{fecha}.csv", enc_d, fil_d)
    anchos_c = [18, 38, 18, 12, 14] + [14] * (2 * len(cadenas)) + [14, 14, 14, 16, 20, 12]
    anchos_s = [11, 14, 24, 28, 18, 38, 18, 12, 12, 14, 14, 14, 30]
    anchos_d = [44, 14, 12, 18, 40, 12, 36]
    if escribir_excel(carpeta / f"precios_{fecha}.xlsx",
                      [("Comparador", enc_c, fil_c, anchos_c),
                       ("Por sucursal", enc_s, fil_s, anchos_s),
                       ("Descartados", enc_d, fil_d, anchos_d)]):
        print(f"   Excel: {carpeta / f'precios_{fecha}.xlsx'}")
    else:
        print("   (para generar también el Excel: pip install openpyxl)")

    print(f"6. Salida: {len(productos):,} productos "
          f"({resumen['productos_comparables']:,} comparables entre 2 o más cadenas)")
    for c, r in resumen["cadenas"].items():
        print(f"   {c:<10} {r['sucursales']} sucursales, {r['productos']:,} productos")
    if not ref_sem_f:
        print("   (todavía no hay una semana de historial: sin variaciones semanales)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--entrada", default="salida", help="carpeta con los CSV (default: salida)")
    ap.add_argument("--db", default="datos/precios.sqlite", help="historial SQLite (default: datos/precios.sqlite)")
    ap.add_argument("--data", default="docs/data", help="carpeta de salida para el sitio (default: docs/data)")
    ap.add_argument("--fecha", help="día a procesar (AAAA-MM-DD); por defecto el más reciente")
    ap.add_argument("--reconstruir", action="store_true",
                    help="borra el historial y reprocesa todos los CSV en orden")
    ap.add_argument("--factor", type=float, default=FACTOR_OUTLIER,
                    help=f"factor para descartar outliers (default {FACTOR_OUTLIER:g})")
    args = ap.parse_args()

    archivos = {fecha_de_archivo(p): p for p in Path(args.entrada).glob(PATRON_ARCHIVO)}
    if not archivos:
        sys.exit(f"No hay archivos {PATRON_ARCHIVO} en '{args.entrada}'. Corré primero sepa_bahia_blanca.py")

    con = abrir_db(args.db, args.reconstruir)
    ultima = con.execute("SELECT MAX(fecha) FROM fechas").fetchone()[0]

    if args.reconstruir:
        fechas = sorted(archivos)
    else:
        fecha = args.fecha or max(archivos)
        if fecha not in archivos:
            sys.exit(f"No hay archivo para {fecha}. Disponibles: {', '.join(sorted(archivos))}")
        if ultima and fecha < ultima:
            sys.exit(f"El historial ya llega hasta {ultima}. Para reprocesar en orden usá --reconstruir.")
        fechas = [fecha]

    for fecha in fechas:
        procesar_dia(archivos[fecha], fecha, con, args, args.entrada)
    con.close()
    print("\nListo.")


if __name__ == "__main__":
    main()
