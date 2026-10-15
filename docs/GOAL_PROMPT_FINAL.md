# Goal prompt — MESH_SILOS, autonomous finalisation

> **Historical snapshot (version 0.8.38, 2026).** Kept as the record of a
> one-off "finalise" brief; **not** a description of the tree today. The repo
> has since been renamed to `PABLO-BOLADO/MESH_SILOS` and is at 0.8.57+. Several
> items below are now closed — notably **`mesh_silos uninstall` exists** (see
> point 4 and the README *Uninstall* section) and the repository URL is the
> renamed one. Read it as history, not as current state.

**Para qué sirve este documento.** Está escrito para sobrevivir a una
compactación de contexto: lleva dentro el estado actual, de modo que un
agente en una sesión nueva pueda reconstruirlo sin haber vivido la
conversación. Pégalo como objetivo en una sesión nueva de MiniMax Code.

Rama `main`. Distribución `mesh-silos`. Versión `0.8.38`. Remoto
`https://github.com/PABLO-BOLADO/MESH_SILOS.git` (entonces `MESH_SILOS`; el repositorio
fue renombrado después).

---

## Objetivo

Dejar MESH_SILOS en un estado que pueda publicarse en
`github.com/PABLO-BOLADO/MESH_SILOS` y presentarse en LinkedIn sin que nada falle
a la vista de nadie. Concretamente, cerrar estos puntos, que a fecha de
hoy **no existen o no están hechos**:

1. **Apollo.** No hay ninguna referencia a Apollo en el repositorio
   (`grep -ri apollo` sobre `mesh_silos/` y `backend/` → 0). Definir qué es
   Apollo en este proyecto, implementarlo, y que sea una pieza del
   producto y no una nota en un TODO.
2. **Crawler / descubrimiento de tablas.** No existe nada que enumere las
   tablas de cada silo y suba ese catálogo hasta el nivel de metadata
   (`information_schema`, `SHOW TABLES`, listado de buckets…). Hoy el
   operador declara cada silo a mano.
3. **Conectores de mercado.** Hay 24 esquemas registrados, pero solo 8
   son de mercado real: `bigquery`, `databricks`, `snowflake`,
   `sqlalchemy` (+`mssql`, `mysql`, `oracle`, `postgresql`), `sqlite`,
   `excel`/`xlsx`. **Faltan** S3, Athena, Trino, Impala, Delta Lake,
   ClickHouse, REST/HTTP, SAP y Salesforce.
4. **Desinstalación sin residuos.** No existe comando `uninstall`. Tras
   ejecutar el proyecto quedan **3,65 GB en `out/`**, **997 MB en
   `models/`** y **7,3 MB en `.silos/`**. Hace falta un camino de
   desinstalación que se pueda ejecutar y **comprobar** que no deja
   nada.
5. **End-to-end con datos que no son los del proyecto.** Todo lo
   verificado hasta ahora usa el fixture sintético que genera el propio
   MESH_SILOS. Falta el ejercicio completo contra esquemas de bases de datos
   reales, descargados de fuentes públicas, desde la instalación hasta
   el apagado.
6. **Documentación para público.** La documentación es técnicamente
   honesta y está bien —ese fue el trabajo de estos días— pero está
   escrita para quien ya conoce el proyecto. Falta una capa de entrada:
   qué hace, cómo se instala, qué NO hace, y un README con la
   información de contacto y licencia arriba del todo.

---

## Qué está verificado hoy, y cómo se verificó

Todo lo siguiente se comprobó **ejecutando**, no leyendo. Los comandos
están en `out/` y `tools/`.

- **Suite**: 1326 tests verdes en 3.12, 3.13 y 3.14. En 3.11 falla un
  flake (`PermissionError` en la limpieza de
  `tests/unit/test_outputs.py::TestParquetExport`) con tres explicaciones
  ya probadas y refutadas —el `mmap` de pyarrow, un `pip install`
  previo, y la captura de stdout por tubería— y **sin causa
  establecida**.
- **Linux**: 1309 tests verdes, 0 fallos, ejecutados dentro de la imagen
  `mesh_silos:local` (953 MB). `GET /` devuelve 200 con la UI montada y
  `/version` devuelve `outbound_network_blocked: true`.
- **Wheel**: `mesh_silos-0.8.38`, 223 entradas, 112 ficheros de UI,
  **0 fugas**, MATCH exacto con la exportación stageada, y
  `FRESH_INSTALL_OK` con siete comandos exit 0.
- **`ruff check .`** limpio.
- Las tres promesas de compliance (air-gap, solo-lectura, honestidad
  del informe) reverificadas por ejecución, con la capa que rechaza
  cada vector y control negativo por vector.
- `python tools/_verify_publication.py` →
  `THE PUBLISHED METADATA IS COMPLETE AND COHERENT`.

**Residuales abiertos**, todos escritos con su motivo en
`docs/LOOSE_ENDS.md`: el cuelgue de los conectores de almacén (un DSN
inalcanzable **se cuelga** en vez de fallar; un timeout de conexión se
probó y **no funcionó**, así que se revirtió), el flake de 3.11, el
workflow de CI sin estrenar en un runner Linux real, y la vigencia del
wheel, que ningún gate commiteado comprueba.

---

## Restricción que define el proyecto

Es air-gapped y para datos regulados de la UE. De ahí se derivan
decisiones que parecen límite pero no lo son:

- **Cero red saliente en tiempo de ejecución.** Un artefacto que
  reclame un control que no existe es peor que no reclamar ninguno.
- Los exportadores se validan **estructuralmente**: aquí no hay Power
  BI, Tableau, Looker, OpenMetadata ni warehouses reales. Se dice en
  cada documento que los menciona.
- **Un residual documentado es correcto; uno oculto no.** Si un control
  no cierra, se dice con sus palabras y su motivo.
- El fallo de red de un conector **tiene que ser un error, no un
  cuelgue**. Para un operador en entorno air-gapped, colgarse es peor
  que negarse.

---

## Método — lo que este proyecto ya ha demostrado

La mitad de los defectos encontrados hasta ahora han sido **defectos de
verificación**: checks que dan verde midiendo lo que no es. Ya han
pasado:

- un escáner que codificaba un `"x"` literal en vez del carácter bajo
  prueba, y llamaba «seguro» justo al bug que buscaba;
- `pip install --dry-run` sin `--ignore-installed`, que reporta solo lo
  que falta y titula «1 paquete» para uno con diez dependencias duras;
- `sorted(files)[-1]`, que resolvió en silencio a un build antiguo;
- un test 404 demasiado estricto que afirmaba el código exacto cuando
  la propiedad real es «no 404»;
- un selector de wheel por versión, que después de renombrar la
  distribución_LEÍA la pre-rename porque las claves empataban;
- un `git bundle verify` que respondía *okay* sobre un bundle que
  **no se podía clonar**;
- un `pip install` documentado que resolvía en PyPI e **instalaba el
  paquete de otro**.

**Regla: prueba que un check puede fallar.** Inyecta el defecto y míralo
romperse, o afirma la propiedad y no un proxy. Y cuando un check
sostenga una afirmación de compliance, **nombra la capa**: «la petición
falló» y «el control se sostuvo» no son la misma frase.

Igual de importante: **la documentación obsoleta es tan falsa como la
exagerada.** Una auditoría de 74 afirmaciones encontró un FAQ
anunciando una fuga de PII cerrada tres versiones antes.

Y el hábito que más hallazgos ha dado: **usa el artefacto como lo haría
un desconocido.** Clonar el bundle, comparar el wheel con lo stageado en
vez de contar ficheros, ejecutar el comando que pone el README. Un check
que contesta una pregunta distinta de la que importa es un check que no
protege nada.

---

## Cómo trabajar

- **Autónomo y en paralelo.** Lanza varios subagentes a la vez hasta el
  límite de concurrencia, con propiedad de ficheros **disjunta**, y
  repón uno en cuanto termine otro.
- **Un mensaje de commit por commit**, explicando la causa, no el
  síntoma, y anotando los errores propios.
- **Mide antes de afirmar.** Lo que no se ha medido se dice como no
  medido. No se admite «debería funcionar».
- **Ante la duda entre arreglar el código y bajar el claim: arregla el
  código** cuando el claim es de compliance.
- **PowerShell**: nunca `&&`, `ls -la`, `head`, `tail`, `grep`, `wc`.
  Escribe los scripts en ficheros; las comillas y las tuberías inline se
  rompen. Cada mensaje de commit va en un fichero, no inline.
- **No hagas push** salvo que el usuario lo pida explícitamente. Hasta
  entonces, mirror local en `C:\Users\josep\Desktop\MESH_SILOS-v0.8.38.bundle`
  y árbol limpio. El mirror se crea con `git bundle create <f> --all`
  y **se comprueba clonando e importando desde el clon**, no solo con
  `git bundle verify`.

---

## Orden de trabajo sugerido

Cada bloque es independiente y puede ir en paralelo con el siguiente
siempre que los ficheros no se solapen.

### FASE 1 — Cerrar los huecos que pueden colgar la demostración

1. **Instalación autónoma en un solo paquete.** Hoy `pip install
   mesh-silos[all]` trae el runtime, pero el LLM opcional y el OCR
   necesitan herramientas del sistema. Definir el conjunto mínimo
   autocontenido y comprobarlo en una máquina limpia, o declararlo con
   esas palabras en el README. **Criterio**: un `pip install` + una
   invocación, en un venv vacío, produce un producto funcional, o el
   README dice exactamente qué falta y por qué.
2. **`mesh_silos uninstall`.** Borra lo que el producto creó y nada más. Con
   lista de lo que toca y `--dry-run`. **Criterio**: ejecutar el ciclo
   completo —instalar, usar, desinstalar— y comprobar con un inventario
   antes/después que no queda `out/`, `.silos/` ni `models/` salvo que
   el operador lo pida explícitamente.
3. **El cuelgue de los conectores.** Resolverlo por encima del driver:
   cubrir la familia `gethostbyname`, o fallar el conector antes de
   marcar. **Criterio**: apuntar a una dirección que nadie enruta y
   comprobar que falla en segundos, no que se queda esperando.

### FASE 2 — Lo que el usuario pidió y no existe

1. **Apollo.** Primero responde **qué es** en este proyecto y déjalo
   escrito; si necesita una decisión del usuario, plantéala y sigue con
   lo que no dependa de ella. **Criterio**: módulo propio, con tests, y
   mentioned en README y CHANGELOG.
2. **Crawler de tablas.** Recorrer cada silo hasta el nivel de metadata
   y construir el catálogo automáticamente. **Criterio**: dado un silo
   con 5 tablas unbekannt, `mesh_silos inspect` las lista todas con esquema y
   tipos, y un test lo cubre con un almacén real en un contenedor.
3. **Conectores que faltan.** S3, Athena, Trino, Delta Lake, ClickHouse,
   REST. Prioriza por lo que se pueda **verificar**: S3 con LocalStack y
   Trino/Presto con su imagen oficial son verificables hoy; Athena y
   Salesforce, no, y se declaran como «verificados solo
   estructuralmente».

### FASE 3 — La demostración de extremo a extremo

1. **E2E con datos reales.** Descargar esquemas de bases de datos
   públicas (SQLite sample databases, datasets abiertos en CSV/Parquet).
   Instalar → cargar → mapear → exportar → apagar → desinstalar.
   **Criterio**: un solo comando que lo ejecute y un log que lo
   demuestre, sin intervention manual.
2. **Recorrer todos los caminos del programa.** No solo el `verify`
   feliz: sin credenciales, con credenciales malas, con un silo
   inalcanzable, con un directorio sin permisos, con datos sucios.
   **Criterio**: una matriz de escenarios en `tests/` y su resultado en
   el CHANGELOG.

### FASE 4 — Lo que se ve

1. **README de público.** Qué hace, cómo se instala en cinco líneas,
   qué **no** hace, licencia, contacto, y el estado real de las pruebas.
   Los límites van **dentro**, no escondidos: es lo que hace el resto
   creíble.
2. **CHANGELOG y release notes** al día de cada fase.

---

## Reglas que no se rompen

- **Ningún documento afirma una capacidad que el código no tiene, ni
  omite una limitación que el código sí tiene.** Es el criterio quinto
  del objetivo y el más difícil de mantener.
- **Ningún check se da por bueno sin haberlo visto ponerse rojo** en las
  dos direcciones.
- **Nada de supresiones** (`eslint-disable`, `pytest.mark.skip` sin
  motivo escrito, `# noqa`) para que un gate pase. Si un test no puede
  correr, se dice por qué en el propio test.
- **Lo que no se puede verificar aquí se declara no verificado**, con el
  motivo, en `docs/LOOSE_ENDS.md`. Ya hay cinco entradas; mantenlas
  vivas en vez de dejar que envejezcan.
- **No subas nada a PyPI** sin que el usuario lo pida. El nombre
  `mesh-silos` está libre (404 en la API de PyPI, comprobado), pero
  publicarlo es decisión suya.
