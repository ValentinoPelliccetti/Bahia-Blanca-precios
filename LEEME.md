# Precios de supermercados de Bahía Blanca

Pipeline diario con datos SEPA (Precios Claros).

## Archivos
- `sepa_bahia_blanca.py`  baja SEPA y filtra las sucursales de Bahía Blanca -> `salida/precios_bahia_blanca_<fecha>.csv`
- `pipeline_sepa.py`      normaliza, controla calidad, guarda historial y arma los JSON del sitio -> `data/`
- `.github/workflows/actualizar_precios.yml`  corre todo cada día y publica `data/` en el repositorio

## Uso local
    python sepa_bahia_blanca.py                 # o: --zip archivo.zip si bajaste el zip a mano
    python pipeline_sepa.py                     # procesa el CSV más reciente
    python pipeline_sepa.py --reconstruir       # rehace el historial desde todos los CSV de salida/

Para analizar en Excel abrí `salida/precios_<fecha>.xlsx` (hojas Comparador, Por sucursal y Descartados; requiere `pip install openpyxl`).
Los CSV (`comparador_`, `precios_por_sucursal_`, `descartes_`) usan ; como separador y coma decimal para Excel en castellano.

## Automatización en GitHub
1. Subí esta carpeta a un repositorio nuevo.
2. En Settings > Actions > General > Workflow permissions elegí "Read and write permissions".
3. En la pestaña Actions corré "Actualizar precios" a mano la primera vez.
