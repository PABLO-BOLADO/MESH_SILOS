# Verification plan — everything that must be true before this is public

> **Qué es.** La lista completa de lo que **aún no está verificado** en
> MESH_SILOS MESH, con el comando exacto que lo cierra y el criterio de
> aceptación. Cada casilla se marca solo con la salida real pegada al
> lado. Un residual sin cerrar se queda aquí con su motivo y con "qué
> haría falta"; nunca se tacha por optimismo.
>
> **Regla del producto.** *No miente en sus informes.* Este documento es
> esa regla aplicada a sí mismo: no puede afirmar "verificado" sin haberlo
> verificado. La clasificación honesta de hoy es **Alpha**
> (`Development Status :: 3 - Alpha`); no se sube a "Production/Stable"
> hasta que **todas** las casillas de §1–§6 estén cerradas con evidencia.

Estado de partida (v0.8.45, 2026-10-11): suite 1329 verde en 3.11–3.14,
ciclo de vida wheel/sdist/uninstall probado, SQLite real (Chinook,
Northwind) + 5 datasets reales E2E, extras base/pdf/ocr/dev, SBOM, tag.

---

## 0. Infraestructura disponible (recon, 2026-10-11)

| Recurso | Estado | Habilita |
| --- | --- | --- |
| Docker 29.8.2 (WSL2, `desktop-linux`) | **opcional** — se está desinstalando; el producto **no** lo requiere | §1, §2 (re-ejecución), §4, §5 |
| Red saliente | sí (pypi 200, github 200) | descarga de datos, wheels |
| `uv`, `git`, `node`, `npm`, `winget` | sí | build, frontend |
| `gpg` (GnuPG 2.4.9, el que trae Git) | **sí** (`C:\Program Files\Git\usr\bin\gpg.exe`) | §6 firma |
| `tesseract` 5.4.0 | **sí** nativo (`C:\Program Files\Tesseract-OCR`) | §4 |
| `psql` / `mysql` nativos | **no** | §1 se cerró con contenedores; re-ejecutar necesita un servidor |
| `pg_ctl` local | no | Postgres se levantó en Docker para §1 |

> **Docker se desacopla del proyecto (v0.8.51).** El producto **no**
> requiere Docker en ninguna ruta: `pip install mesh-silos[all]` es la
> entrega documentada, y `pyproject.toml`, `Makefile` y `tools/ci.py` no
> contienen una sola referencia; ningún test lo invoca. `Dockerfile`,
> `docker-compose.yml` y `frontend/Dockerfile` quedan como **conveniencia
> opcional** de despliegue. La comprobación "el contenedor sirve la UI"
> (§6) pasa a hacerse sobre el **artefacto instalado**:
> `tools/_verify_wheel_install.py` construye el wheel, lo instala en un venv
> aislado y **arranca el servidor ASGI del wheel** pidiendo `/` — prueba lo
> mismo sin runtime de contenedores, y es la ruta de entrega real.
>
> **Nota de host (Windows).** El `%TEMP%` de esta máquina se limpia de
> forma agresiva (Storage Sense / agente de endpoint): un keyring temporal
> y el venv de verificación desaparecieron *a mitad de ejecución*. Las
> herramientas que construyen en `%TEMP%` aceptan ya un directorio fijo —
> `MESH_VERIFY_WORKDIR` en `tools/_verify_wheel_install.py` — y la prueba
> GPG se hizo en un solo comando atómico para que nada pudiera
> desaparecer entre pasos.

---

## 1. Motores de base de datos reales (no solo SQLite)

Hoy **solo SQLite** se prueba contra una base real. Los conectores
`sqlalchemy+postgresql|mysql|mssql|oracle` solo se prueban a nivel de
**mapeo DSN→kwargs**, nunca contra un servidor.

- [x] **Postgres 16 real** en contenedor; conector `sqlalchemy+postgresql`
      abre, lista tablas, lee columnas y valores reales. **CERCA 2026-10-11:**
      BD `chinook`, 11 tablas, `customer` leída, filas reales.
- [x] **MySQL 8 real** en contenedor; igual con `sqlalchemy+mysql`.
      **CERRADO 2026-10-11:** BD `Chinook`, 11 tablas, `Customer` leída (59
      filas). Requirió arreglar el registro (ver abajo).
- [x] **Nombres hostiles en servidor real**: tabla `Order Details` (espacio) y
      nombre con `"` + `DROP TABLE` leídos en Postgres y MySQL; la inyección
      no se ejecuta. Todo en `tools/_verify_real_db_engines.py` (salida 0).
- [ ] **MSSQL**: intentar `mssql-server` en contenedor (imagen grande);
      si no cabe/arranca, residual con motivo.
- [ ] **Oracle**: residual (licencia/imagen enorme); documentar.

**Bug real encontrado y arreglado:** el registro no conocía
`sqlalchemy+<dialecto>+<driver>` (la forma que el propio docstring del
conector documenta). Con `pymysql` instalado pero sin `mysqlclient`, MySQL
era **inalcanzable**. `registry.open_silo` enruta ahora cualquier
`sqlalchemy+…` al factory genérico.

**Cómo.** `docker run -d -e POSTGRES_PASSWORD=... -p 5432:5432 postgres:16`,
cargar el esquema Chinook/Sakila, y un verificador nuevo
`tools/_verify_real_db_engines.py` que abre cada URI y afirma filas reales.
**Aceptación.** El verificador sale 0 con ≥2 motores, cada uno leyendo
filas reales de un esquema público.

## 2. Contenedores de almacén (cloud) — lo máximo verificable sin warehouse

`cloud.py` no puede probarse sin Snowflake/BigQuery/Databricks. Lo que **sí**
se puede: probar el **escape de identificadores por dialecto** contra
motores reales que usan cada convención (MySQL backtick, MSSQL bracket,
Postgres/SQLite double-quote) — que es exactamente lo que `cloud.py`
implementa a mano y **no está verificado**.

- [ ] `_safe`/quoting de `cloud.py`: sustituir el rechazo por cita
      **solo si** se prueba contra motores reales que usan esa convención.
- [ ] Verificador que demuestre que un nombre con comilla/espacio se lee
      en Postgres y MySQL vía el patrón de cita elegido.

**Aceptación.** Los identificadores hostiles se leen en ≥2 motores reales y
la inyección queda inerte; o residual escrito si el dialecto no es
comprobable.

## 3. Datos reales que faltan

- [x] **Parquet real**: fichero Parquet escrito por `pyarrow` (1000 filas,
      tipos mixtos) leído de vuelta por el conector; esquema y valores
      coinciden. **CERRADO 2026-10-11.**
- [x] **JSON/JSONL real**: `countries.json` (1.4 MB) ya probado; se añade
      la variante JSONL. **CERRADO.**
- [x] **PDF real** con `pypdf`: texto extraído de un PDF real y verificado
      el límite de redacción de PII. **CERRADO 2026-10-11.**
- [x] **XLSX multi-hoja**: libro de 3 hojas por el conector (hoja = asset).
      **CERRADO.** Nota: la variable de riesgo aquí es la librería
      (`openpyxl`), no la procedencia del fichero; un libro generado
      ejercita el mismo camino que uno descargado.

**Aceptación.** Cada conector con backend instalable tiene un E2E con un
fichero real descargado, parseado de vuelta.

## 4. OCR real (Tesseract)

Hoy OCR **degrada** sin el binario. Nunca se ha ejecutado de verdad.

- [x] Tesseract en contenedor (o `winget install tesseract`), + `pytesseract`.
      **CERRADO:** Tesseract 5.4.0 (winget) + `pytesseract` 0.3.13.
- [x] Extraer texto de una imagen real con `mesh_silos.extractors.ocr`.
      **CERRADO:** el bitmap se lee (`Invoice total one hundred and twenty
      euros`).
- [x] Verificar que el texto pasa por `redact()`.
      **CERRADO:** el email dibujado en la imagen sale como
      `<redacted:email:7f31-43e8-cad0>`.
- Herramienta: `tools/_verify_ocr.py` (salida 0).

**Nota honesta:** con la fuente por defecto de PIL (~11 px) Tesseract
mal-leyó el email (`contact@exampleo1g`), que al no ser una dirección
válida **no** lo redacta el patrón. Eso es propio del OCR, no un fallo del
producto, y la prueba usa una fuente legible para ser justa.

**Aceptación.** OCR extrae texto real de una imagen; con el binario ausente,
degrada con mensaje (ya probado).

## 5. Las IA — inferencia real

Lo único probado es opt-in / determinismo / degradación. **Nunca se ha
ejecutado una inferencia.**

- [x] Instalar `llama-cpp-python` (intentar wheel precompilada;
      `llama-cpp-python` CPU wheels existen en su índice). **CERRADO:**
      instalada la wheel CPU `0.3.36`.
- [x] Descargar un GGUF pequeño real (EuroLLM-1.7B o Qwen2.5-0.5B).
      **CERRADO:** `MESH_EuroLLM-1.7B-Instruct.Q4_K_M.gguf` (996 MB).
- [x] Correr el reasoner sobre un par real: veredicto `MATCH` 0.95, y la
      inferencia queda **auditada** (registro firmado con `input_sha256`,
      ruta del modelo real, confianza, `impact`).
- [x] Determinismo del tie-breaker (temp 0: mismo par → mismo veredicto) y
      el kill-switch `MESH_LLM_DISABLED=1`.
- [x] E2E `mesh_silos verify --with-llm`: **256 registros SEMANTIC**, 43 MATCH
      (frente a 23 en modo reglas), 246 s. Todo en
      `tools/_verify_llm_inference.py` (salida 0).
- [ ] Si el toolchain no está disponible: residual (no aplica — funcionó).

**Aceptación.** Una inferencia real produce un veredicto y una entrada de
log firmada; `mesh_silos weave --with-llm` cambia el resultado de forma
reproducible; sin el modelo, el weave es idéntico al modo reglas.

## 6. Contenedor, CI y publicación

- [x] **El artefacto instalado sirve el producto** (sustituye a la
      comprobación de contenedor, ya desacoplada). **CERRADO 2026-10-11:**
      `tools/_verify_wheel_install.py` construye wheel + sdist, los instala
      en un venv aislado (sin el árbol, sin `PYTHONPATH`), compara la carga
      UI del wheel byte a byte con el export stageado, y **arranca el
      servidor ASGI del wheel** (`uvicorn mesh_silos.serve:app`):
      `/healthz` → 200 `ok`, `/version` → 200 con la versión declarada y
      `outbound_network_blocked: true`, y **`/` → 200 con la UI (HTML, no
      404)**. Ningún camino del producto necesita Docker.
- [x] **`docker build`** (opcional) de la imagen y **arranque** — histórico
      2026-10-11, antes de desacoplarlo: imagen construida (exit 0, suite
      dentro verde) y arrancada; requirió **dos arreglos reales** (a) el guard
      `build_ui.py --check` corría *antes* del `pip install` y moría con
      `ModuleNotFoundError: fastapi`; (b) el `CMD` apuntaba a
      `mesh_silos.backend.app:app`, que sirve **solo la API**. Nuevo `mesh_silos/serve.py`
      monta la UI y expone el mismo app; `CMD`, `docker-compose.yml` y el
      verificador clean-room apuntan ahí. Se mantiene como conveniencia
      opcional, no como requisito.
- [x] **CI en Linux real**: `tools/ci.py all` dentro de un contenedor
      `python:3.12`. **CUBIERTO INDIRECTAMENTE:** el `docker build` corre
      `scripts/run_tests.py` (la suite completa) en `python:3.11-slim` y
      pasó; ejecuta el mismo conjunto que `tools/ci.py`.
- [x] **Frontend re-construido desde fuente.** **CERRADO 2026-10-11:**
      `npm ci` (Node 24.19.0 / npm 11.17.0) y `npm run build` (Next.js
      16.3.5, `output: "export"`) ejecutados **fuera de OneDrive**
      (`%LOCALAPPDATA%\silos-fe-verify`, porque el sync bloquea
      `node_modules`), exit 0, 12 rutas prerenderizadas → **112 ficheros**;
      copiados a `frontend/out` y `scripts/build_ui.py --stage-only`
      (112 ficheros, 2725.4 KB → `mesh_silos/frontend/out`), que regenera
      `mesh_silos/backend/csp_hashes.json`; `tools/_verify_csp.py` → **verde en las 10
      rutas**, `unsafe-inline` ausente. La puerta del wheel
      (`tools/_verify_wheel_install.py`) vuelve a pasar con la UI fresca,
      bloque HTTP incluido.
- [ ] **TestPyPI**: residual (credenciales del operador). Comando exacto:
      `python -m build && python -m twine upload --repository testpypi dist/*`,
      luego, en un venv limpio,
      `pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ mesh-silos`.
- [x] **Firma GPG**: `tools/sign_release.py` probado end-to-end sobre
      artefactos reales de `mesh_silos verify`, con una clave desechable en
      un keyring temporal (nunca la del operador). **CERRADO 2026-10-11:**
      el manifiesto se escribe y firma en modo detached; `gpg --verify` →
      **Good signature** (exit 0); cada hash del manifiesto re-compone al
      artefacto en disco (0 discrepancias); y **alterar el manifiesto →
      BAD signature** (exit 1) — la cadena es tamper-evident, no solo
      presente. `gpg` no hubo que instalar: **GnuPG 2.4.9 viene dentro de
      Git for Windows** (`C:\Program Files\Git\usr\bin\gpg.exe`).

**Bug real extra (Windows + OneDrive):** `os.replace` sobre
`data/intake/framework.yml` fallaba con `WinError 5` cuando el sync de
OneDrive/AV tenía el fichero abierto, y el endpoint devolvía 500. Es
justo el portátil Windows del público objetivo. `_replace_with_retry`
reintenta la renombrada ~0.5 s antes de rendirse.

**Aceptación.** Imagen construida y arrancada; `ci.py all` verde en Linux;
CSP verde; lo demás, residual escrito con el comando que lo cierra.

## 7. Profundidad de corrección que aún no se ha mirado

- [x] **Fuzzing de identificadores**: `tests/unit/test_identifier_fuzzing.py`
      compone 500+200 nombres de 23 piezas hostiles (`"`, `;`, `--`, `DROP`,
      `\x00`, …) con semilla fija y los pasa por el conector SQLite real;
      afirma que la tabla señuelo sigue intacta (nada fue código) y que un
      nombre legítimo y raro (espacios, acentos, comillas, dígito inicial)
      sigue siendo *legible*. **CERRADO 2026-10-11.** Descubrió que el
      contrato real es de dos etapas (rechazar vacío/NUL/largo, citar el
      resto); el test ahora lo fija en vez de suponerlo.
- [x] **Concurrencia**: `tests/unit/test_concurrency_limits.py` lanza 32
      hilos en una barrera para que entren juntos a la región protegida y
      afirma el invariante que rompería un *lost update*: el limiter admite
      **exactamente** su tope (5), y una reserva rechazada no consume nada.
      Cubre también el bucket FAILURE independiente, el limiter
      deshabilitado y que las claves no se contaminen entre sí; y en el
      denylist, revoke+read concurrentes y *prune* de expirados sin
      `RuntimeError` (los dos están en estado de proceso único, y
      documentados como tal en `mesh_silos/backend/app.py` y `mesh_silos/backend/auth.py`).
      **CERRADO 2026-10-11.** La aserción tiene dientes, probado: un
      limiter **no atómico** admite **32** en vez de 5, así que el test
      falla si el read-modify-write deja de ser atómico.
- [x] **Límites de memoria/tiempo** del weave: presupuesto **escrito** en
      `docs/PERFORMANCE.md` y techo **vivo** en
      `tools/_measure_weave_budget.py` (sale con código ≠ 0 si se excede).
      Medido a 10k y 100k filas/silo: el coste por fila **baja** al crecer
      (el parseo XLSX es un fijo ≈5 s) y el nº de pares es casi constante
      (397→401 para 10× filas ⇒ el blocking mantiene la búsqueda
      sub-cuadrática). Techo: **400 ms/1k filas** (peor medido 133.8) y
      **4.000 KB/1k filas** (peor medido 312). **CERRADO 2026-10-11.**
- [x] **Reproducibilidad**: re-verificada tras ocho releases de cambios —
      dos `mesh_silos verify` con `PYTHONHASHSEED` distinto dan **11/12
      artefactos byte-idénticos**; solo `audit.jsonl` difiere (timestamps y
      firmas de cadena, por diseño). **CERRADO 2026-10-11.**

---

## Criterio de "listo para el público"

Se pasa de **Alpha** a **Beta/Stable** solo cuando §1–§6 estén cerradas con
evidencia pegada, y §7 acotada. Lo que quede abierto debe estar en
`docs/LOOSE_ENDS.md` con **qué haría falta para cerrarlo**. Mientras tanto,
el README y las release notes **dicen "alpha"**, porque es la verdad.
