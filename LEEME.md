# Precios de supermercados de Bahía Blanca

Comparador con datos SEPA (Precios Claros): pipeline diario + sitio web estático.

## Estructura
- `sepa_bahia_blanca.py`  baja SEPA y filtra las sucursales de Bahía Blanca -> `salida/precios_bahia_blanca_<fecha>.csv`
- `pipeline_sepa.py`      normaliza, controla calidad, guarda el historial (`datos/precios.sqlite`) y arma `docs/data/*.json`
- `docs/`                 el sitio (index.html, style.css, app.js); lee los JSON de `docs/data/`
- `.github/workflows/actualizar_precios.yml`  corre todo cada día y publica los datos en el repositorio

## Uso local
    python sepa_bahia_blanca.py                 # o: --zip archivo.zip si bajaste el zip a mano
    python pipeline_sepa.py                     # procesa el CSV más reciente
    python pipeline_sepa.py --reconstruir       # rehace el historial desde todos los CSV de salida/

Para analizar en Excel abrí `salida/precios_<fecha>.xlsx` (hojas Comparador, Por sucursal y Descartados; requiere `pip install openpyxl`).
Los CSV (`comparador_`, `precios_por_sucursal_`, `descartes_`) usan ; como separador y coma decimal para Excel en castellano.

## Ver el sitio en tu compu
    python -m http.server 8000 --directory docs
y abrí http://localhost:8000 (no funciona abriendo index.html con doble clic, porque el navegador bloquea la lectura de los JSON).

## Publicar (flujo recomendado: desde tu compu)
GitHub Actions puede no tener acceso al portal de datos, así que lo más seguro es actualizar desde tu compu:

1. Instalá Git (https://git-scm.com) o GitHub Desktop y cloná el repositorio en tu compu. Copiá ahí todos los archivos del proyecto.
2. Hacé doble clic en `actualizar_y_publicar.bat`: baja SEPA, procesa y sube `docs/data` y `datos` a GitHub.
3. En GitHub: Settings > Pages > Build from a branch > rama `main`, carpeta `/docs`.

Si no tenés git, el .bat igual genera los archivos; subí a mano `docs/data/*.json` y `datos/precios.sqlite` al repositorio.

## Automatización en GitHub (opcional)
El workflow `.github/workflows/actualizar_precios.yml` corre a mano desde la pestaña Actions. Su primer paso prueba si
GitHub llega al portal de datos (mirá la respuesta en el log). Si responde HTTP 200, descomentá el `schedule` para que
corra todos los días. Requiere Settings > Actions > General > Workflow permissions: "Read and write permissions".
