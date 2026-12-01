#!/usr/bin/env python3
"""
Descarga la base SEPA (Precios Claros) y arma la lista de precios de los
supermercados de Bahía Blanca, filtrando solo por estas sucursales
(id_comercio|id_bandera|id_sucursal):

    VEA         9|1|122   9|1|127
    Carrefour  10|2|114
    Changomas  11|5|3602
    COOPE      13|1|2 13|1|5 13|1|11 13|1|24 13|1|28 13|1|32 13|1|42 13|1|54 13|1|147

Salida (en la carpeta --out, por defecto ./salida):
    precios_bahia_blanca_<fecha>.csv   una fila por producto y sucursal
    sucursales_bahia_blanca.csv        datos de esas sucursales (dirección, horarios)

Uso:
    python sepa_bahia_blanca.py                      # baja el último día publicado
    python sepa_bahia_blanca.py --fecha 2026-07-22   # baja un día puntual
    python sepa_bahia_blanca.py --zip sepa_lunes.zip # usa un zip que ya bajaste
    python sepa_bahia_blanca.py --historial          # además suma el día a historial_precios.csv

Solo usa la librería estándar de Python (3.8+).
"""

import argparse
import csv
import io
import json
import os
import re
import sys
import traceback
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

PAGINA_URL = "https://datos.produccion.gob.ar/dataset/sepa-precios"
CKAN_URL = "https://datos.produccion.gob.ar/api/3/action/package_show?id=sepa-precios"
USER_AGENT = "Mozilla/5.0 (compatible; sepa-bahia-blanca/1.0)"

# (id_comercio, id_bandera, id_sucursal) -> cadena
SUCURSALES = {
    (9, 1, 122): "VEA",
    (9, 1, 127): "VEA",
    (10, 2, 114): "Carrefour",
    (11, 5, 3602): "Changomas",
    (13, 1, 2): "COOPE",
    (13, 1, 5): "COOPE",
    (13, 1, 11): "COOPE",
    (13, 1, 24): "COOPE",
    (13, 1, 28): "COOPE",
    (13, 1, 32): "COOPE",
    (13, 1, 42): "COOPE",
    (13, 1, 54): "COOPE",
    (13, 1, 147): "COOPE",
}
COMERCIOS = {k[0] for k in SUCURSALES}

KEY_COLS = ("id_comercio", "id_bandera", "id_sucursal")


# --------------------------------------------------------------------------
# Descarga
# --------------------------------------------------------------------------
def http_get(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


def buscar_recurso(fecha=None):
    """Devuelve (url, fecha_str) del recurso SEPA minorista pedido (o el más nuevo)."""
    print("Consultando el portal de datos (puede tardar un minuto)...", flush=True)
    candidatos = []
    try:
        with http_get(CKAN_URL, timeout=120) as r:
            data = json.load(r)
        recursos = data["result"]["resources"]
        print(f"  El dataset tiene {len(recursos)} recursos", flush=True)
        for res in recursos:
            nombre = res.get("name") or ""
            m = re.search(r"(\d{4}-\d{2}-\d{2})", nombre)
            if "minorista" in nombre.lower() and m and res.get("url"):
                candidatos.append((m.group(1), res["url"]))
    except Exception as e:  # noqa: BLE001
        print(f"  La API no respondió bien ({e}).", flush=True)

    if not candidatos:
        print("  Pruebo leyendo la página del dataset...", flush=True)
        with http_get(PAGINA_URL, timeout=120) as r:
            html = r.read().decode("utf-8", errors="replace")
        links = sorted(set(re.findall(r'href="([^"]+\.zip)"', html)))
        print(f"  Links .zip encontrados: {len(links)}", flush=True)
        for l in links:
            print("   ", l)
        dias = ["lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo"]
        hoy = dias[date.today().weekday()]
        elegidos = [l for l in links if hoy in l.lower() and "mayor" not in l.lower()]
        if elegidos:
            return elegidos[0], date.today().isoformat()
        sys.exit("No pude identificar el zip a bajar. Copiá alguno de los links de arriba "
                 "en el navegador, bajalo y usá --zip archivo.zip")

    if fecha:
        for f, url in candidatos:
            if f == fecha:
                return url, f
        disponibles = ", ".join(sorted(f for f, _ in candidatos))
        sys.exit(f"No hay datos para {fecha}. Fechas disponibles: {disponibles}")
    candidatos.sort()
    f, url = candidatos[-1]
    return url, f


def descargar(url, destino):
    print(f"Descargando {url}")
    with http_get(url, timeout=120) as r, open(destino, "wb") as out:
        total = int(r.headers.get("Content-Length") or 0)
        bajado = 0
        while True:
            bloque = r.read(1024 * 1024)
            if not bloque:
                break
            out.write(bloque)
            bajado += len(bloque)
            if total:
                print(f"\r  {bajado / 1e6:,.0f} / {total / 1e6:,.0f} MB", end="", flush=True)
        print()
    return destino


# --------------------------------------------------------------------------
# Lectura de los zips
# --------------------------------------------------------------------------
def entero(valor):
    try:
        return int(str(valor).strip().strip('"'))
    except ValueError:
        return None


def leer_csv(fileobj):
    """Itera filas (dict) de un CSV de SEPA (separador |, sin comillas)."""
    texto = io.TextIOWrapper(fileobj, encoding="utf-8-sig", errors="replace", newline="")
    lector = csv.DictReader(texto, delimiter="|", quoting=csv.QUOTE_NONE)
    lector.fieldnames = [c.strip().strip('"') for c in lector.fieldnames or []]
    yield from lector


def clave(fila):
    return (entero(fila.get("id_comercio")),
            entero(fila.get("id_bandera")),
            entero(fila.get("id_sucursal")))


def zips_de_comercio(zf):
    """
    Recorre un zip SEPA. El zip diario contiene un zip por comercio y cada uno
    trae comercio.csv, sucursales.csv y productos.csv. También se soporta que
    los csv vengan sueltos. Devuelve (nombre, ZipFile) de cada paquete a leer.
    """
    nombres = zf.namelist()
    if any(n.lower().endswith("productos.csv") for n in nombres):
        yield "(zip principal)", zf
    for n in nombres:
        if not n.lower().endswith(".zip"):
            continue
        # el nombre suele traer el id: ..._comercio-sepa-10_...  -> salteo los que no interesan
        m = re.search(r"comercio-sepa-(\d+)", n)
        if m and int(m.group(1)) not in COMERCIOS:
            continue
        with zf.open(n) as f:
            interno = zipfile.ZipFile(io.BytesIO(f.read()))
        yield n, interno


def procesar(zip_path):
    sucursales_out = []
    productos_out = []
    columnas_productos = None

    with zipfile.ZipFile(zip_path) as zf:
        for nombre, paquete in zips_de_comercio(zf):
            archivos = {Path(n).name.lower(): n for n in paquete.namelist()}
            if "productos.csv" not in archivos:
                continue

            # sucursales
            if "sucursales.csv" in archivos:
                with paquete.open(archivos["sucursales.csv"]) as f:
                    for fila in leer_csv(f):
                        k = clave(fila)
                        if k in SUCURSALES:
                            fila["supermercado"] = SUCURSALES[k]
                            sucursales_out.append(fila)

            # productos
            hallados = 0
            with paquete.open(archivos["productos.csv"]) as f:
                lector = leer_csv(f)
                for fila in lector:
                    k = clave(fila)
                    if k in SUCURSALES:
                        fila["supermercado"] = SUCURSALES[k]
                        productos_out.append(fila)
                        hallados += 1
                        if columnas_productos is None:
                            columnas_productos = list(fila.keys())
            if hallados:
                print(f"  {nombre}: {hallados:,} productos de Bahía Blanca")

    return sucursales_out, productos_out


# --------------------------------------------------------------------------
# Armado de la lista de precios
# --------------------------------------------------------------------------
def numero(valor):
    try:
        return float(str(valor).replace(",", ".").strip())
    except ValueError:
        return None


def armar_lista(productos, sucursales, fecha):
    """Une productos con datos de la sucursal y ordena."""
    datos_suc = {}
    for s in sucursales:
        datos_suc[clave(s)] = {
            "sucursal_nombre": (s.get("sucursales_nombre") or "").strip(),
            "sucursal_direccion": " ".join(
                x for x in ((s.get("sucursales_calle") or "").strip(),
                            (s.get("sucursales_numero") or "").strip()) if x),
            "sucursal_localidad": (s.get("sucursales_localidad") or "").strip(),
        }

    filas = []
    for p in productos:
        k = clave(p)
        extra = datos_suc.get(k, {})
        fila = {
            "fecha": fecha,
            "supermercado": p["supermercado"],
            "id_comercio": k[0],
            "id_bandera": k[1],
            "id_sucursal": k[2],
            "sucursal_nombre": extra.get("sucursal_nombre", ""),
            "sucursal_direccion": extra.get("sucursal_direccion", ""),
            # id_producto es el código (EAN o código interno); productos_ean es solo un indicador 1/0
            "ean": (p.get("id_producto") or "").strip(),
            "es_ean": (p.get("productos_ean") or "").strip(),
            "descripcion": (p.get("productos_descripcion") or "").strip(),
            "marca": (p.get("productos_marca") or "").strip(),
            "cantidad_presentacion": p.get("productos_cantidad_presentacion", ""),
            "unidad_presentacion": p.get("productos_unidad_medida_presentacion", ""),
            "precio_lista": numero(p.get("productos_precio_lista")),
            "precio_referencia": numero(p.get("productos_precio_referencia")),
            "cantidad_referencia": p.get("productos_cantidad_referencia", ""),
            "unidad_referencia": p.get("productos_unidad_medida_referencia", ""),
        }
        # promociones, si vienen informadas
        for i in (1, 2):
            fila[f"promo{i}_precio"] = numero(p.get(f"productos_precio_unitario_promo{i}"))
            fila[f"promo{i}_leyenda"] = (p.get(f"productos_leyenda_promo{i}") or "").strip()
        filas.append(fila)

    # descarto precios vacíos o en cero (datos mal cargados)
    antes = len(filas)
    filas = [f for f in filas if f["precio_lista"] and f["precio_lista"] > 0]
    if antes != len(filas):
        print(f"  Descartadas {antes - len(filas):,} filas sin precio válido")

    filas.sort(key=lambda f: (f["descripcion"].lower(), f["supermercado"], f["id_sucursal"]))
    return filas


def escribir_csv(ruta, filas, columnas=None, modo="w"):
    if not filas:
        return
    columnas = columnas or list(filas[0].keys())
    existe = Path(ruta).exists() and modo == "a"
    with open(ruta, modo, newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=columnas, extrasaction="ignore")
        if not existe:
            w.writeheader()
        w.writerows(filas)


def resumen(filas):
    por_super = {}
    for f in filas:
        por_super.setdefault(f["supermercado"], set()).add(f["id_sucursal"])
    print("\nResumen:")
    for nombre in sorted(por_super):
        n = sum(1 for f in filas if f["supermercado"] == nombre)
        print(f"  {nombre:<10} {len(por_super[nombre])} sucursales, {n:,} precios")
    faltan = {v for v in SUCURSALES.values()} - set(por_super)
    if faltan:
        print(f"  Sin datos en este día: {', '.join(sorted(faltan))}")
    presentes = {(f["id_comercio"], f["id_bandera"], f["id_sucursal"]) for f in filas}
    sin_dato = [k for k in SUCURSALES if k not in presentes]
    if sin_dato:
        print("  Sucursales sin precios hoy: " +
              ", ".join("|".join(map(str, k)) for k in sin_dato))


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fecha", help="día a bajar (AAAA-MM-DD); por defecto el último publicado")
    ap.add_argument("--zip", help="usar un zip SEPA ya descargado, sin bajar nada")
    ap.add_argument("--out", default="salida", help="carpeta de salida (default: salida)")
    ap.add_argument("--keep-zip", action="store_true", help="no borrar el zip descargado")
    ap.add_argument("--historial", action="store_true",
                    help="agregar el día a historial_precios.csv (evita duplicar el mismo día)")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    print(f"Carpeta de salida: {out}", flush=True)

    if args.zip:
        zip_path = Path(args.zip)
        m = re.search(r"(\d{4}-\d{2}-\d{2})", zip_path.name)
        fecha = args.fecha or (m.group(1) if m else date.today().isoformat())
        descargado = False
    else:
        try:
            url, fecha = buscar_recurso(args.fecha)
            zip_path = descargar(url, out / f"sepa_{fecha}.zip")
        except OSError as e:
            sys.exit(f"No pude descargar desde datos.produccion.gob.ar ({e}).\n"
                     "Bajá el zip a mano desde https://datos.produccion.gob.ar/dataset/sepa-precios "
                     "y corré: python sepa_bahia_blanca.py --zip archivo.zip")
        descargado = True

    print(f"Procesando {zip_path} (fecha {fecha})")
    sucursales, productos = procesar(zip_path)

    if descargado and not args.keep_zip:
        zip_path.unlink(missing_ok=True)

    if not productos:
        sys.exit("No se encontraron productos para las sucursales pedidas. "
                 "Revisá los códigos o la fecha.")

    filas = armar_lista(productos, sucursales, fecha)

    ruta_precios = out / f"precios_bahia_blanca_{fecha}.csv"
    escribir_csv(ruta_precios, filas)
    escribir_csv(out / "sucursales_bahia_blanca.csv", sucursales)
    print(f"\nListo: {ruta_precios} ({len(filas):,} filas)")

    if args.historial:
        ruta_hist = out / "historial_precios.csv"
        if ruta_hist.exists():
            with open(ruta_hist, newline="", encoding="utf-8-sig") as f:
                ya = any(r.get("fecha") == fecha for r in csv.DictReader(f))
            if ya:
                print(f"El historial ya tenía {fecha}; no se agrega de nuevo.")
                resumen(filas)
                return
        escribir_csv(ruta_hist, filas, modo="a")
        print(f"Historial actualizado: {ruta_hist}")

    resumen(filas)


def pausa():
    # si se abrió con doble clic en Windows, evita que la ventana se cierre sola
    if os.name == "nt" and len(sys.argv) == 1:
        input("\nPresioná Enter para cerrar...")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            print(f"\nERROR: {e.code}", flush=True)
        pausa()
        sys.exit(0 if e.code in (None, 0) else 1)
    except Exception:  # noqa: BLE001
        print("\nERROR inesperado:", flush=True)
        traceback.print_exc()
        pausa()
        sys.exit(1)
    else:
        pausa()
