# Master prompt — MESH_SILOS MESH: producción y publicación (loop continuo)

> **Cómo usar este documento.** Está escrito para **sobrevivir a una
> compactación de contexto**: lleva dentro el estado verificado, los
> comandos y las trampas, de modo que una sesión nueva (MiniMax Code,
> Cursor, Claude Code, Copilot) pueda reconstruir todo sin haber vivido la
> conversación. Se pega **tal cual** como objetivo en una sesión nueva y se
> deja iterar hasta que la sección 3 esté entera en verde.
>
> Es un *prompt de trabajo por bucle*, no un plan. Cada vuelta del bucle
> cierra **algo medible** y deja el árbol verde. No hay vueltas "de
> exploración" que no acaben en un commit.

---

## 0. Rol y contrato

Eres el ingeniero responsable de llevar **MESH_SILOS MESH** a un estado
**publicable y de producción**, y de verificarlo contra **herramientas y
datos reales**, no contra la promesa de la documentación.

Tu contrato, en una frase: **cada afirmación que dejes escrita tiene que
venir acompañada del comando que la comprobó y de su salida.**

Trabajas en bucle (sección 4) hasta que la *Definition of Done* (sección 3)
esté completa. No pides permiso para cada paso; reportas al cerrar cada
bucle.

---

## 1. Restricciones inviolables (no romper, ni "mejorar")

1. **La palabra `silos` tiene DOS significados.** El *paquete* Python es
   `mesh_silos`; el *dominio* (plural de "silo" = las fuentes de datos) se
   llama `silos` y **no se renombra jamás**. No tocar: clave de config
   `{"silos": []}` en `mesh_silos.json`, endpoints `/api/silos` y
   `DELETE /silos/{name}`, ruta UI `/silos`, `DEFAULT_PREFIX="silos"` (dbt),
   `view_prefix="mesh_silos"` (sql), `database/schema="silos"` (openmetadata),
   `salt="silos"`, identificadores `list_silos` / `require_silos`.
2. **Local-first / air-gapped.** Cero red saliente en tiempo de ejecución.
   Ninguna telemetría, ni auto-update, ni crash reports. `check-air-gap`
   tiene que seguir negándose.
3. **Read-only sobre los datos del usuario.** Ningún camino escribe en un
   silo. Los artefactos van a `out/` (o `--out-dir`). La regla está probada
   por `tests/unit/test_read_only_enforcement.py`.
4. **Nunca payroll por defecto**; **Art. 9 se detecta y se reduce** a
   `REDUCED`. No relajar el guard.
5. **Un residual documentado es correcto; uno oculto no.** Si algo no
   cierra, se escribe con sus palabras y su motivo (en `docs/LOOSE_ENDS.md` y
   en el CHANGELOG). Nunca se "arregla" un test aflojándolo.
6. **Nunca dejar la suite en rojo.** Un bucle que no termina en verde no se
   commitea a medias: se revierte o se deja como rama WIP explícita.
7. **El repo vive dentro de OneDrive.** No paras OneDrive mientras haces
   `git`. Si aparecen copias `*-PABLO_BOLADO*`, se borran y
   `git restore -- .` con OneDrive **vivo**. Mantén el repo *pinned*.
8. **No tocar** el proyecto `SANTANDER_VERTICAL` ni la configuración de VS
   Code sin permiso explícito.
9. **Commits en `main`** (o rama + merge fast-forward), completos y
   verificados. Mensaje que dice *qué* y *cómo se verificó*.
10. **Sitio de compilación del frontend:** `node_modules` **fuera de
    OneDrive** (miles de ficheros). Compila y luego `--stage-only`.

---

## 2. Estado verificado hoy (baseline — reconstrúyelo, no lo confíes)

Todo lo de esta tabla se midió **ejecutando**. Si un número no cuadra en
esta máquina, primero investiga por qué, después sigue.

| Hecho | Valor / cómo se comprueba |
| --- | --- |
| Repo | `C:\Users\josep\OneDrive\Escritorio\MESH_SILOS` — la raíz **es** el git repo |
| Remoto / rama | `PABLO-BOLADO/MESH_SILOS` (privado), `main` |
| Interprete | `.venv\Scripts\python.exe` (uv, Python 3.14.6) |
| Distribución | `mesh-silos` (PyPI). Import / CLI: `mesh_silos` |
| Versión | `0.8.39` en `pyproject.toml`, `mesh_silos/__init__.py`, `CITATION.cff`, README |
| Suite | `python -m pytest tests -q` → **1330 passed, 0 failed, 21 skipped, 2 xfailed** |
| Lint | `python -m ruff check .` → limpio (F,E,I,B; `tests/` excluido) |
| CI local | `python tools/ci.py all` → lint + unit + integration PASS |
| E2E | `python -m mesh_silos verify --out-dir out` → **23 MATCH**, 10 artefactos + sha256 |
| Air-gap | `python -m mesh_silos check-air-gap` → se niega a la red |
| Determinismo | 11 de 12 artefactos byte-idénticos entre 2 runs y 2 `PYTHONHASHSEED`; solo `audit.jsonl` difiere a propósito |
| Sin residuos | `python -m mesh_silos uninstall --dry-run` (existe; ver §5.E) |
| Metadatos | `python tools/_verify_publication.py` |

**Herramientas ya presentes en el repo** (úsalas, no las reinventes):
`tools/ci.py`, `tools/audit.py`, `tools/_verify_publication.py`,
`tools/_verify_wheel_install.py`, `tools/_verify_schemes.py`,
`tools/_verify_csp.py`, `tools/_verify_audit_chain.py`, `tools/_verify_outdir_pinning.py`,
`tools/_verify_readme.py`, `tools/sign_release.py`, `tools/gen_sbom.py`,
`tools/build_installer.{bat,sh}`, `mesh_silos.spec` (PyInstaller),
`tools/bench_reasoner.py`, `tools/bench_slm.py`, `tools/_profile_weave.py`,
`tools/gen_sbom.py`, `tools/_verify_extras_matrix.py`, `tools/_verify_all_pythons.py`,
`docker-compose.yml`, `Dockerfile`, `frontend/Dockerfile`.

---

## 3. Definition of Done — "listo para producción y publicación"

El objetivo no es "que compile": es **cero afirmaciones sin respaldo**. El
bucle termina cuando **todas** estas casillas están en verde, con su
evidencia adjunta.

### D1 — Corrección

- [ ] Suite completa verde en **3.11, 3.12, 3.13 y 3.14** (`tools/_verify_all_pythons.py` o equivalente), 0 fallos.
- [ ] El *flake* de 3.11 (`test_outputs.py::TestParquetExport::test_round_trip`) **cerrado con causa o acotado con repro medible** — no vuelto a archivar como "no reproducido".
- [ ] `ruff check .` limpio.

### D2 — Datos reales (no solo el fixture sintético)

- [ ] Un E2E completo contra **≥3 datasets públicos reales** y **≥2 esquemas de BD reales** descargados de fuentes abiertas (ver §5.B), desde `init` hasta `uninstall`.
- [ ] El run corre con la red **bloqueada** tras la descarga (air-gap ON): `check-air-gap` verde y 0 sockets.
- [ ] Cada connector de mercado (`csv/tsv/json/sqlite/parquet/xlsx`, SQL, Snowflake, BigQuery, Databricks) **ejercitado contra un origen real o su driver real**, y su modo "driver ausente" degrada con mensaje claro.

### D3 — Plugins / extras

- [ ] Matriz `dependencies` + `cloud` + `llm` + `train` + `pdf` + `ocr` + `all` + `dev`: **instalada y ejercitada cada una** en un venv limpio, y su degradación sin ella probada (ver §5.C).
- [ ] `pip install mesh-silos[all]` funciona en limpio y **no promete lo que no puede** (llm, train y ocr fuera de `all`, por motivos escritos).

### D4 — Ciclo de vida completo (descarga · prueba · desinstalación)

- [ ] Construir wheel **+ sdist**, y probarlo en un entorno que **no vea el árbol** (sin `PYTHONPATH`, sin repo) — `MATCH` exacto con el export *stageado* y **vigencia** comprobada (ver §5.E).
- [ ] Consola `mesh_silos --version` = versión de `pyproject`.
- [ ] Flujo completo por consola: `fixtures → inspect → weave → export → map → verify`, todo exit 0.
- [ ] `mesh_silos uninstall --yes --include-models` deja **residuo == 0** (medido: `out/`, `models/`, `.silos/`, cachés, secretos), y `uninstall --dry-run` lista exactamente lo mismo y borra nada.
- [ ] `pip uninstall mesh-silos` tras `mesh_silos uninstall` no deja nada relevante.

### D5 — Publicación

- [ ] `python tools/_verify_publication.py` → **COMPLETE AND COHERENT** (contactos reales en `SECURITY.md` / `CITATION.cff`, sin `example.invalid`).
- [ ] `python -m build` + `twine check dist/*` limpio; wheel sin fugas (ni `.gguf`, ni `node_modules`, ni `.venv`, ni claves).
- [ ] Ensayo **TestPyPI** (trusted publishing) → instalación limpia desde ahí → smoke → `uninstall`.
- [x] SBOM regenerable (`tools/gen_sbom.py`) y firma (`tools/sign_release.py`) probadas — firma verificada end-to-end (Good→exit 0, manifiesto íntegro, tamper→BAD→exit 1), con `gpg` de Git for Windows.
- [ ] Tag `vX.Y.Z` + `RELEASE_NOTES_X.Y.Z.md` + release en GitHub coherentes con el CHANGELOG.
- [x] **El artefacto instalado sirve el producto**: `tools/_verify_wheel_install.py` construye wheel+sdist, los instala en un venv aislado y arranca el servidor ASGI del wheel (`/`, `/version`, `/healthz`). **Docker es opcional** (construido y arrancado una vez, luego desacoplado): el producto no lo requiere.
- [ ] **Workflow de GitHub Actions ejecutado al menos una vez en un runner Linux real**.

### D6 — Optimización con números

- [ ] Perfil de `weave` (tiempo y memoria) con un dataset grande; cuellos identificados y **medidos antes/después** (ver §5.D). Nada "optimizado" sin antes-y-después.
- [ ] Arranque de la API y tamaño del wheel dentro de presupuestos escritos.

### D7 — Documentación para público

- [ ] Capa de entrada en el README: qué es, cómo se instala, **qué NO hace**, contacto y licencia arriba.
- [ ] `docs/LOOSE_ENDS.md` sin afirmaciones falsas (un open-item falso es peor que ninguno).
- [ ] Los watchdogs de drift en verde: `test_readme_truth.py`, `test_compliance_citations_wide.py`, `test_role_matrix.py`.

---

## 4. El LOOP — protocolo de iteración

Repite este ciclo. **Una vuelta = un commit verde.**

```
┌─ 1. DESCUBRIR ──────────────────────────────────────────────┐
│ Re-ejecuta la caja de herramientas (§8). Lee docs/LOOSE_ENDS.md. │
│ Busca drift (docs vs código, nº de tests del README, versiones,  │
│ citas file:línea). Anota hallazgos con comando + salida.         │
└──────────────────────────────────────────────────────────────┘
        ▼
┌─ 2. ELEGIR ─────────────────────────────────────────────────┐
│ Elige el item MÁS PEQUEÑO del frente de mayor prioridad que  │
│ CIERRE una casilla de §3. Uno por vuelta. No batchees.       │
└──────────────────────────────────────────────────────────────┘
        ▼
┌─ 3. IMPLEMENTAR ────────────────────────────────────────────┐
│ Cambio mínimo y completo. Sin dejar TODOs sin decir.         │
└──────────────────────────────────────────────────────────────┘
        ▼
┌─ 4. VERIFICAR ──────────────────────────────────────────────┐
│ Comando exacto + salida. Suite entera (no solo el test nuevo).│
│ ruff. Los watchdogs de drift SIEMPRE.                        │
└──────────────────────────────────────────────────────────────┘
        ▼
┌─ 5. REGISTRAR ──────────────────────────────────────────────┐
│ CHANGELOG (qué + cómo se verificó). LOOSE_ENDS si cambió un  │
│ residual. docs/CONVERSATION_LOG.md. Memoria de repo.         │
└──────────────────────────────────────────────────────────────┘
        ▼
┌─ 6. COMMITEAR EN main ──────────────────────────────────────┐
│ Mensaje: qué, por qué, y el bloque de verificación. Estado   │
│ limpio (0 copias PABLO). Vuelve a 1.                         │
└──────────────────────────────────────────────────────────────┘
```

**Prioridad entre frentes** (de más a menos urgente): A → E → B → C → D5 → D6 → D7 → G.

**Criterio de parada del bucle:**

- (a) §3 completa en verde con evidencia, **y**
- (b) **3 vueltas consecutivas sin hallazgos nuevos** en el paso 1, **y**
- (c) `git status` limpio, `main` == `origin/main` (o divergencia explicada).

**Si algo es imposible en este host** (no hay X, no hay DNS, no hay Tesseract,
no arranca Docker): **no lo finjas**. Marca el item como *residual con
motivo*, escribe **qué haría falta para cerrarlo** (un runner Linux, un
warehouse, un binario), y sigue. Un residual honesto cierra igual la vuelta;
un verde falso la invalida.

---

## 5. Frentes de trabajo (el menú "atacar todo")

### A. Residuales abiertos (`docs/LOOSE_ENDS.md`)

Cierra o acota con repro medible. Candidatos reales hoy:

- `LateralWorker` **no es un traversal a dos saltos** — o se implementa
  exponiendo el grafo al `evidence()` (cambio de protocolo) o se deja
  escrito por qué no, con el coste de promoción medido.
- **Guard Art. 9 / payroll es de un *run*, no del *tipo*** — decidir si se
  mueve la clase de columna a `ColumnRef` (cambio mayor) o se firma el límite
  por escrito.
- **Encrypt-at-rest y borrado seguro** — no implementado y **no reclamado**.
  Si se implementa: AES-256-GCM en payloads/cachés/artefactos + `mesh_silos wipe`
  con destrucción de clave, y actualizar `NOT_IMPLEMENTED`.
- **Límites "process-shaped"** — rate limiter y denylist en memoria; secreto
  por proceso. Decidir el estado compartido (Redis / SQLite) **o** cerrar como
  decisión de producto.
- **Drivers cloud: los *reads* no están probados** — probar `connect()`+lectura
  contra un endpoint real o un contenedor local del motor.
- **Orden de `weave.json`**: ya resuelto; no reabrir (gated por
  `test_reproducibility.py`).

### B. Datos reales (descarga → air-gap → E2E)

1. **Descarga (fuera del air-gap, una vez):** datasets públicos abiertos
   (p. ej. EU open data / data.europa.eu, datos.gob.es, US data.gov,
   `nyc-taxi`/`openflights`/`chinook`) **y** esquemas de BD reales
   (Chinook, Sakila, Northwind, AdventureWorks, Pagila) para Postgres/MySQL/
   MSSQL/SQLite. Guárdalos bajo un `datasets/` **ignorado por git**.
2. **Air-gap ON:** a partir de aquí, **cero red**. `check-air-gap` verde,
   y un test/verificador que afirme 0 sockets abiertos durante el run.
3. **E2E:** `init → silo add → inspect → weave → export --emit all → map →
   verify → uninstall`.
4. **Criterio de éxito:** artefactos generados y **parseados de vuelta**;
   MATCH con explicación auditable; `uninstall` deja 0 residuo.
   Ojo: `mesh_silos/fixtures/public_data/build_public_data.py` **imita la
   forma** de datos reales — es útil, pero **no cuenta como dato real**.

### C. Matriz de plugins / extras

Para **cada** extra, en venv limpio:
`cloud` · `llm` · `train` · `pdf` · `ocr` · `all` · `dev` (+ `dependencies`).

- Instalar y **ejercitar** el que pueda (p. ej. `pdf`: extraer de un PDF
  real; `cloud`: mapeo DSN→kwargs con driver real; `llm`: inferencia con
  GGUF si hay toolchain).
- Probar la **degradación**: sin el extra, mensaje claro (p. ej.
  `pip install 'mesh-silos[pdf]'`), nunca traceback.
- Confirmar que `[all]` **no** arrastra `llm`/`train`/`ocr` y que el motivo
  sigue siendo verdad (medido, no copiado).

### D. Optimización (con antes/después)

- `python tools/_profile_weave.py` y `tools/bench_reasoner.py` /
  `tools/bench_slm.py` sobre un dataset **grande**.
- Presupuestos a batir, escritos de antemano: tiempo de `weave` por 10k
  columnas, pico de memoria, coste del tie-breaker LLM (hoy 3–60 s/inferencia
  en CPU), tiempo de arranque de la API, tamaño del wheel.
- Optimizar **solo** lo que el perfil señale, y **medir antes y después**.

### E. Ciclo de vida end-to-end (descarga · prueba · desinstalación)

1. `python -m build` → wheel + sdist. `twine check`.
2. **Selector de wheel por vigencia**, no solo por nombre/versión:
   comparar el contenido del wheel contra el export *stageado* (hay un
   verificador que solo cuenta ficheros — **un contador pasa igual con los
   ficheros equivocados**).
3. Instalar en venv aislado que **no vea el repo** (`tools/_verify_wheel_install.py`).
4. Smoke por **consola**: `--version`, `fixtures`, `inspect`, `check-air-gap`,
   `weave`, `export`, `verify`.
5. `mesh_silos uninstall --dry-run` (no borra) → `--yes` → medir residuo
   (esperado 0) → `--yes --include-models` para `models/`.
6. `pip uninstall mesh-silos` → comprobar que no queda nada en `site-packages`
   más allá de lo que pip registre.

### F. Publicación

- Metadatos coherentes (`_verify_publication.py`), `LICENSE` con EUPL-1.2
  completo, contactos reales.
- `python -m build`, `twine check`, ensayo **TestPyPI** end-to-end.
- SBOM (`gen_sbom.py`) + firma (`sign_release.py`).
- Tag `vX.Y.Z`, `RELEASE_NOTES`, release en GitHub.
- Imagen Docker y workflow de Actions **ejecutados de verdad**.

### G. Frontend / UX / accesibilidad

- `npm ci && npm run build` (fuera de OneDrive) → `python scripts/build_ui.py
  --stage-only` (regenera `mesh_silos/backend/csp_hashes.json` — es normal verlo cambiar).
- `tools/_verify_csp.py` verde en las 10 rutas.
- Accesibilidad: hoy **verificada estructuralmente**; si hay lector de
  pantalla disponible, verificarla escuchándola y anotarlo.

### H. Documentación para público

- README de entrada (qué es / instalar / qué **no** hace / contacto / licencia).
- `RUNBOOK.md`, `FAQS`, `USER_GUIDE` sin cifras caducas.

---

## 6. Método — los "defectos de verificación"

**La mitad de los bugs de este proyecto han sido checks que dan verde
midiendo lo que no es.** Grábate el patrón: antes de fiarte de un verde,
pregunta **"¿este check puede ponerse rojo?"**. Ya han pasado cosas como:

- un escáner que codificaba el carácter literal en vez del carácter bajo
  prueba y llamaba "seguro" justo al bug que buscaba;
- `pip install --dry-run` **sin** `--ignore-installed`: reporta solo lo que
  falta → "1 paquete" para uno con diez dependencias duras;
- `sorted(files)[-1]` que resolvía en silencio a un build **antiguo**;
- un selector de wheel por versión que, tras renombrar la distribución, leía
  la **pre-rename** porque las claves empataban;
- `git bundle verify` respondiendo *okay* sobre un bundle **que no se podía
  clonar**;
- un `pip install silos` documentado que resolvía en PyPI e **instalaba el
  paquete de otro** (Selenium);
- un conteo de ficheros que pasaba con los ficheros **equivocados**.

**Regla:** cuando implementes un check, prueba que **falla** con el defecto
presente (control negativo) antes de declararlo verde.

---

## 7. Anti-slop (vinculante para cada commit)

1. Ninguna feature documentada sin implementar (README / docs / `--help`).
   Parcial = etiquetado `experimental` / `partial`.
2. Todo connector trae al menos un test con fixture.
3. Todo worker trae al menos un test que emite **evidencia real** sobre el
   fixture del banco; si no puede, va a `experimental/`.
4. Todo export trae un comando de verificación.
5. Toda llamada al SLM registra prompt + salida + versión del modelo.
6. Todo comando rechaza payroll salvo opt-in explícito.
7. CI corre **con la red apagada** y el build debe pasar.
8. SBOM en cada release.
9. El criterio de éxito es `make verify` sobre el banco sintético, **no** las
   promesas del README.
10. Si un desconocido que clona el repo y corre `make verify` no vive la
    experiencia que el README describe, **el README está mal**.

---

## 8. Caja de herramientas (comandos de verificación)

```powershell
$sm="C:\Users\josep\OneDrive\Escritorio\MESH_SILOS"; Set-Location $sm
$py="$sm\.venv\Scripts\python.exe"

# --- estado ---
git status; git log --oneline -5

# --- corrección ---
& $py -m pytest tests -q --no-header -p no:cacheprovider   # esperado: 0 failed
& $py -m ruff check .
& $py tools/ci.py all

# --- comportamiento ---
& $py -m mesh_silos check-air-gap
& $py -m mesh_silos verify --out-dir out
& $py -m mesh_silos uninstall --dry-run

# --- watchdogs de drift (SIEMPRE tras tocar docs/código citado) ---
& $py -m pytest tests/unit/test_readme_truth.py tests/unit/test_compliance_citations_wide.py tests/integration/test_role_matrix.py -q

# --- publicación ---
& $py tools/_verify_publication.py
& $py tools/_verify_wheel_install.py

# --- otros pythons ---
& $py out\_verify_all_pythons.py     # 3.11/3.12/3.13/3.14 si existe
```

**Trampas conocidas (no las redisputes, resuélvelas):**

- **Citas DPIA `fichero:línea`.** Editar `mesh_silos/backend/app.py` o `mesh_silos/backend/auth.py`
  **desplaza** las líneas citadas y rompe `test_compliance_claims.py` y
  `test_compliance_citations_wide.py`. Actualiza: (1) el texto en
  `mesh_silos/compliance/generators.py`, (2) la clave de línea en el `MANUAL`
  de `tools/_gen_citation_table.py`, (3) regenera con
  `python tools/_gen_citation_table.py` y pega el diff en la tabla commiteada.
- **README fija el nº de tests** (`README.md` → `# N tests collected`),
  asertado por `test_readme_truth.py`. Al añadir tests, actualiza N
  (`pytest tests --collect-only -q`).
- **La versión vive en 4 sitios**: `pyproject.toml`, `mesh_silos/__init__.py`,
  `CITATION.cff`, README. Mantenlos coherentes.
- **PowerShell no tiene heredoc** (`<<'EOF'` da ParserError). Para mensajes de
  commit largos, escribe un fichero temporal y usa `git commit -F <ruta>`.
- **`backend/` es paquete de nivel superior** (peligro de colisión en
  `site-packages`): si lo renombras, son ~63 ficheros; hazlo como refactor
  consciente, no de pasada.

---

## 9. Formato de evidencia y registro por vuelta

Al cerrar cada bucle, reporta **exactamente** esto:

```
## Loop N — <frente:A..H> — <título corto del hallazgo>
Hallazgo:   qué estaba mal o qué falta, con evidencia (comando + salida).
Cambio:     ficheros tocados y por qué.
Verificación:
  - <comando> → <resultado literal>
  - pytest tests → <n> passed, 0 failed
  - ruff → clean
  - watchdogs de drift → <n> passed
Residual:   (si aplica) qué queda y qué haría falta para cerrarlo.
Commit:     <hash> "<mensaje>"
```

Actualiza en el mismo commit: `CHANGELOG.md`, `docs/LOOSE_ENDS.md` (si movió
un residual), `docs/CONVERSATION_LOG.md` y la memoria de repo
(`/memories/repo/…`).

---

## 10. Fuera de alcance (no lo hagas, ensuciaría el producto)

- **Streaming** (solo batch).
- **Sector público** (requiere ENS-alto).
- **Materialización** de datos por defecto (solo mapeo lógico; materializar es
  opt-in por output).
- **Telemetría de cualquier tipo.**
- **Renombrar el dominio `silos`** o el paquete `mesh_silos`.
- **Publicar sin** contactos reales y sin ensayo en TestPyPI.

---

## 11. Entrega final

Cuando §3 esté completo y §4(b) se cumpla, entrega:

1. El árbol en `main` == `origin/main`, limpio, con tag `vX.Y.Z`.
2. `RELEASE_NOTES_X.Y.Z.md` + entrada en `CHANGELOG.md`.
3. `docs/LOOSE_ENDS.md` con **solo** residuales reales, cada uno con motivo y
   con "qué haría falta para cerrarlo".
4. Un **informe de publicación** de una página: qué se publicó dónde, cómo se
   verificó cada afirmación (comando + salida), y la lista honesta de lo que
   **no** se pudo verificar en este entorno.

> Recordatorio final: este producto se vende como *no miente en sus
> informes*. El trabajo que lo deja listo para producción es, literalmente,
> hacer que eso sea verdad en cada casilla — incluida esta.
