# Revisión de diseño de SICTAAA (costos-1032) — noviembre 2026

**Alcance:** `costos-1032/app_1032/` (la app real). Se ignoraron los `.py` de la raíz del repo.
**Método:** lectura del código, SQL y plantillas (solo lectura). No se ejecutó la suite ni la app, y no se consultaron Render ni Supabase en vivo.
**Base:** commit `5b5c9b6` ("Provision"), 26-nov-2026.
Todas las rutas son relativas a `costos-1032/app_1032/`. Las líneas son aproximadas a ±2.

---

## 0. Resumen ejecutivo

1. **El "resultado del motor" no es un cálculo.** "Recalcular con el núcleo" (`main.py:515` → `nucleo_service.calcular`) guarda en `resultado_componente` las **cifras objetivo escritas a mano** en `nucleo/perfiles_empresa.py` (`nucleo/datos_empresa.py:31-34`: "No calcula nada nuevo"). `test_recalculo.py` valida contra esas mismas cifras, así que la verificación es circular. EMDUPAR y Manaure no tienen perfil.
2. **Las mismas fórmulas están implementadas varias veces y dan resultados distintos**:
   - La compensación de VA₀ negativos existe 4 veces, con 3 órdenes distintos.
   - El CCP existe 4 veces (unas con piso en 0, otras sin él).
   - CMA, CMO y CMICT existen 3 veces.
   - La factura con contribución existe 2 veces con fórmulas contradictorias.
   - Hay 7 lectores de números distintos, y uno convierte `782.69` en `78269`.

   Por eso el CMI depende de qué pantalla lo calcule.
3. **La seguridad depende de verificaciones pendientes**:
   - Hay secretos versionados en `despliegue/`.
   - El rol y el alcance van en una cookie firmada que no se revalida. Si `APP_ENV` no es `prod`, la clave de firma es una constante pública.
   - Es posible que los roles `anon`/`authenticated` de Supabase puedan ejecutar `app_authenticate`.
4. **No hay registro de qué migraciones están aplicadas**:
   - `inicializar.sh` solo llega a la 032, mientras el código usa columnas de la 051.
   - Falta la 033 y hay 2 migraciones sueltas sin número.
   - No hay tabla de control, así que nadie sabe qué está aplicado en producción.
5. **El período de inicio está fijado en código**: `PERIODOS=(2026, 7..12)`, IPC 2014/2025, `ccp_2025` y la aprobación siempre se compara contra 2026. Hay tres fuentes de "período activo" que no se coordinan.
6. **Las pruebas no son de pytest**: son scripts que se ejecutan al importarse, destruyen datos de la BD real y no hay CI. Los cálculos que más pesan en la tarifa no tienen prueba: CMI con BCR₀, CMICT y comparación 688 vs 1032.
7. **Dos formularios de carga están rotos** (`mensual.html`, `recalculo.html`).

### Verificaciones urgentes (minutos, sin tocar código)

| # | Qué verificar | Dónde | Por qué |
|---|---|---|---|
| V1 | `APP_ENV=prod` y `APP_SECRET_KEY` definidas | Panel de Render → Environment | Sin ellas se firma con `config.py:36` y cualquiera puede fabricar una cookie de admin (§7.1) |
| V2 | `SELECT has_function_privilege('anon','app_authenticate(text)','EXECUTE');` (y lo mismo para `authenticated`, `app_registrar_intento`, `app_scope`) | Editor SQL de Supabase | Si da `true`, la API REST de Supabase permite leer hashes y secretos MFA (§2.4) |
| V3 | Que la clave de `app_user` no sea la de `despliegue/supabase_setup.sql:777` y que la clave temporal del admin ya se haya cambiado | Supabase | Están en el repo (§7.2) |
| V4 | Root Directory del servicio = `costos-1032/app_1032` | Panel de Render | `render.yaml` no define `rootDir` (§7.9) |
| V5 | Hasta qué migración llega la BD de producción | Supabase (`\d` de tablas de la 048–053) | No hay tabla de control (§2.1) |

---

## 1. Arquitectura

### 1.1 Todo vive en `main.py`
- `main.py` tiene ~4.400 líneas y **135 rutas** (48 GET y 87 POST). `routers/` solo contiene un `__init__.py` vacío y no hay ningún `include_router`.
- El mismo preámbulo se copia en cada ruta: `if (r := _need_login(request))` aparece 126 veces y `"/panel?err=Empresa+no+disponible"` 69 veces. `SELECT * FROM empresa WHERE id=:e` aparece 30 veces en `main.py` y 10 en `bcr_service.py`, aunque ya existe `_emp_or_redirect` (`main.py:2048`).
- La lista de servicios de la empresa se arma copiando la misma línea en `main.py:433, 1737, 2165, 2287, 2519, 2845, 2974` y `comparacion_service.py:330`, y además hay una versión propia en `bcr_service._servicios_empresa` (`bcr_service.py:890`).

### 1.2 SQL y lógica de negocio dentro de las rutas
- Hay ~222 sentencias SQL en `main.py`. Ejemplos de escritura de negocio directa:
  - upsert de resultados: `main.py:517-535`
  - borrado/inserción de `carga_mensual`: `main.py:994-1020`
  - borradores de aprobación: `main.py:1111-1116`
- `validacion()` (`main.py:2078-2274`, ~200 líneas) hace unas 15 consultas propias.
- Las vistas también tienen SQL propio: `balance_view` (18), `ccp_view` (12), `costo_referencia_view` (11), `suscriptores_view` (10).
- **Cálculos dentro de rutas:**
  - simulador de factura: `main.py:2762-2777`
  - suficiencia: `main.py:2791-2900`
  - meses de la 688: `main.py:2224-2227`. Usa `+1` y `bcr_service._t_anios` (`:337`) no, así que para AMB da t = 9,9167 y no los 10 años que declara el perfil.
- **Cálculos dentro de plantillas:**
  - variaciones: `inversiones.html:208-210, 466-468, 822` y `comparacion.html:99-107`
  - sumatorias de TUA y TR: `cargar.html:969, 1025`
  - gatillo del 3 % fijo: `resultados.html:56` (aparte de `operacion_service.GATILLO`)

### 1.3 Duplicación que cambia resultados

| Concepto | Implementaciones | Diferencia |
|---|---|---|
| Compensación de VA₀ < 0 (art. 2.1.2.1.5.2.1.1) | `bcr_service.py:1223`, `:1430`, `:1741`, `nucleo/bcr0_cmi.py:68` | Orden solo por PRR vs. `(prr, -va0)`. Un PRR nulo va **al final** en el servicio (1e9) y **al principio** en el núcleo (0). Las tres funciones del servicio dicen ser "fuente única de verdad". |
| VP del POIR en el CMI | `cmi_inicio` (`bcr_service.py:1392`, `vp_cmi_q` guardado) vs. `cmi_bcr0_pool` (`:1722`, `cmi_a*vpq`) | Origen distinto del mismo término |
| CCP con IPUF\* | `bcr_service.ccp_desde_consumos:380-409` (sin piso), `recalculo_service.ccp_mes:83-90` (`max(…,0)` aunque el docstring dice "SIN tope"), `ccp_view.indicadores:118-123`, `ccp_service._ipuf/_isuf:146-169` | Con un CCP negativo, `cmi_bcr0_pool:1751` da un CMI negativo sin aviso |
| CMA/CMO/CMICT | `nucleo/componentes_cmx.py:47-63`, `recalculo_service._costos:116-123` (divide por `/N`), `costo_referencia_view._calc:316-341` | El docstring de `recalculo_service.py:4` dice usar "las MISMAS fórmulas del núcleo", pero las reimplementa |
| Factura con contribución | `main.py:2775` y `operacion_service.py:130`: factor solo sobre el consumo básico. `comparacion_service.py:255-256`: factor sobre **todo** el consumo | Para los estratos 5 y 6, comercial e industrial con más de 16 m³, el simulador, la operación y la comparación dan facturas distintas. Hay que decidir cuál aplica según la Ley 142, arts. 89, 99 y 100 |
| Indexación | `operacion_service.py:19` `MES_BASE=(2026,7)` vs. `comparacion_service.py:327` base dic-2025 | Mismos componentes indexados desde meses distintos |
| Lectura de números | 7 `_num`/`_pnum` (ver §5.4) | Resultados silenciosamente distintos |
| `MESES`, `CLASES` y formato numérico | `MESES` ×7, `CLASES` ×2, formato colombiano ×3 (`main.py:86-108`, `ccp_view.py:175-186`, `suscriptores_view.py:32`) | Mantenimiento |

Además, **se repite el mismo cómputo en cada petición**:
- `main.py:1740-1741` llama a `bcr0_calculo`, que ya llama a `compensacion_detalle`, y luego vuelve a llamar a `compensacion_detalle`. `cmi_inicio` puede llamarlo una tercera vez (`bcr_service.py:1440`).
- `comparacion_service._componentes_1032` ejecuta `cmi_bcr0_pool` dos veces (vía `crv.variables`, `costo_referencia_view.py:209`, y directamente en `comparacion_service.py:119`).

### 1.4 `nucleo/` es puro pero no se usa
- No importa la BD (bien).
- Ni `bcr0_cmi.py`, ni `componentes_cmx.py`, ni `numerador_cac_coc.py`, ni `arnes_reconciliacion.py` se importan desde la web. Solo los usa `seed_recalculo.py`.
- `nucleo_service.py:12-14` mete `nucleo/` en `sys.path` para importarlo.
- **Consecuencia:** el código "validado al peso" está separado del código que calcula lo que ve el usuario.

### 1.5 Acoplamiento y errores silenciados
- **Funciones privadas usadas desde otros módulos:**
  - `bcr_service` importa `ingesta` de forma diferida 6 veces y usa `_ing._num`, `_rows`, `_norm_serv`, `_int` y `_mes_cell`.
  - `suscriptores_view.py:17` usa `ccp_view._barras`.
  - `costo_referencia_view.py:202` usa `ccp_view._ipuf_de_periodo`.
  - `comparacion_service.py:133,135` usa `crv._calc`.
  - `main.py:2992` usa `cmict._recon`.
- **Cadena de llamadas más profunda:** `empresa_comparacion → comparacion_service.resumen → crv.variables → ccp_view.indicadores → ccp_service.get` y, además, `→ bcr.cmi_bcr0_pool → cmi_tramos_componente / _vp_q / ccp_desde_consumos`.
- **Errores tragados:** `costo_referencia_view.py:211` y `comparacion_service.py:109, 122` usan `except Exception` sin registrar nada. Si el CMI falla, la pantalla muestra "—".

### 1.6 Funciones más largas (aprox.)
`validacion` (`main.py:2078`, 199 líneas) · `comparacion_service.resumen` (`:320`, 175) · `bcr_service.cmi_inicio` (`:1309`, 165) · `compensacion_detalle` (`:1131`, 140) · `poir_registro_computar` (`:1919`, 136) · `costo_referencia_view.variables` (`:187`, 129) · `main.cargar_info` (`:2905`, 126) · `recalculo_service.recalcular` (`:126`, 117) · `main.suficiencia` (`:2791`, 112) · `cmi_bcr0_pool` (`:1651`, 111).

---

## 2. Modelo de datos y migraciones

### 2.1 Control de migraciones
- **Numeración:** falta la **033** y existe una **053** (CLAUDE.md dice 001–052).
- **No hay tabla de control** (`schema_migrations` o similar). Para compensarlo, el código pregunta al esquema en tiempo de ejecución: `bcr_service.py:446-453` (guarda la respuesta en una caché global `_SERIE_COLS` para siempre), `:707-713, 991, 1773`. Algunas de esas consultas a `information_schema` no filtran por `table_schema`.
- **`inicializar.sh` solo aplica hasta la 032** (`inicializar.sh:13-44`). Una instalación nueva falla:
  - `main.py:624-629` inserta en `empresa(... metodologia_anterior)`, columna de la 051.
  - `ccp_service.py:266` usa `ON CONFLICT (empresa_id)`, que necesita la PK de la 050.
- **Migraciones sueltas sin número** en la raíz de app_1032: `migracion_cmi_proyecto_metadata.sql` y `migracion_serie_terrenos_proyeccion.sql` (esta crea `bcr_proyeccion_688`).
- **Scripts de despliegue incompletos:** `despliegue/setup_supabase_completo.sql` llega a la 018. No hay script para 019–049. Los archivos `*_supabase.sql` existentes son iguales a `sql/` salvo la cabecera. `fix_rls_*` y `reparar_permisos_rls_supabase.sql` muestran que la RLS ya se aplicó mal alguna vez.

### 2.2 Migraciones defectuosas
- **042 no hace nada:** `ADD COLUMN IF NOT EXISTS fecha_inicio_1032 ... NOT NULL DEFAULT '2026-07-01'` (`sql/042:14`), pero la columna ya existe como nullable (`001_schema.sql:39`), así que ni el NOT NULL ni el DEFAULT se aplican.
- **050 borra datos:** `DELETE FROM ccp_fap WHERE servicio <> 'acueducto'` (`sql/050:34`). Una empresa que solo preste alcantarillado pierde su Fap.
- **053 repite** las columnas de la 052 (`053:16-17`). Es inocuo.

### 2.3 Tipos, índices y FKs
- **Dinero en `double precision`:** `valor_planeado` y `avance_financiero` (`007:26,50`), `factura_total`, `cf_facturado` y `subsidio_contribucion` (`005:74-77`), `valor` (`013:20`), `valor_bruto` y `cuota_anual` (`013:40-43`), `valor_pagado` (`035:25,43`), `total_cfr` (`035:62`), `valor_ejecutado` (`048:20`, `049:21`) y `resultado_componente.valor` (`001:69`). Solo `indice_ipc`, `salario_minimo` y las migraciones sueltas usan `numeric`.
- **Índices que faltan:**
  - `auditoria(en)` y `auditoria(empresa_id)` (`001:94-103`), aunque `/auditoria` ordena por `en DESC` (`main.py:4363`).
  - `aprobacion_costos(empresa_id)` (`021:35-44`).
  - `aprobacion_archivo(aprobacion_id, empresa_id)` (`021:53-63`).
  - `meta_archivo` no tiene ningún índice (`024:63-73`).
- **Índices redundantes:** `ix_rc_empresa`, `ix_cm_empresa` (`001:105-106`), `ix_em_empresa` (`010:32`), `ix_aps_emp` (`012:73`), el trío `ix_bcr_*` (`013:52-53`, `015:15`), `costo_ref688_idx` (`038:36`), `acuerdo_subsidio_idx` (`039:29`).
- **FKs:**
  - Las FKs entre tablas de una misma empresa no incluyen `empresa_id`: `avance_inversion.proyecto_id` (`007:46`), `aps_archivo.aps_id` (`012:79`), `aprobacion_archivo.aprobacion_id` (`021:55`). Solo la app impide que un hijo apunte a un padre de otra empresa.
  - `cod_dane` es `text` sin FK en `macromedicion`, `carga_mensual`, `carga_mensual_detalle` (`026:13-16`) y `bcr_serie` (`043:15`), pero `char(5)` con FK en `aps` (`012:19`).
  - `carga_mensual_detalle` tiene a la vez `municipio` y `cod_dane`.
  - `meta_seguimiento(origen, ref_id)` es polimórfica, sin FK (`041:68`).
  - No hay CHECK sobre `mes` (1..12) ni sobre `servicio`.

### 2.4 RLS y aislamiento
**Lo que está bien:**
- `db.scope_conn` (`db.py:19-46`) fija el contexto con `set_config(...,true)`, local a la transacción, así que funciona con el pooler en cualquier modo.
- Si no hay contexto, no se ve nada (`app_empresa_ids()` devuelve `'0'`).
- Todas las tablas con `empresa_id` tienen política.
- `engine_owner` solo se usa en semillas y pruebas.

**Riesgos:**
- **(Alta, verificar con V2)** Las funciones `SECURITY DEFINER` solo revocan `PUBLIC` (`002_rls.sql:109,134`, `003_hardening.sql:28,62,73,82`, `despliegue/supabase_setup.sql:227…337`). En Supabase, `anon` y `authenticated` reciben EXECUTE por defecto. Si es así, `/rest/v1/rpc/app_authenticate` devuelve `password_hash` y `mfa_secret` de cualquier correo, y `app_registrar_intento` permite bloquear cuentas.
- Las políticas no llevan `TO app_user`. Por ejemplo, `aud_ins ... WITH CHECK (true)` (`002_rls.sql:91`) también aplicaría a `anon`.
- **Sin `FORCE ROW LEVEL SECURITY`** en las 60 tablas. El dueño (editor SQL, semillas, pruebas) se salta la RLS sin darse cuenta.
- **La BD no distingue roles:**
  - Las políticas son `FOR ALL` (p. ej. `002_rls.sql:55-57`), así que el auditor puede escribir a nivel de BD. Solo lo impide `rbac.py:16-29`.
  - Un analista sin empresas asignadas recibe `allow_all=true` (`002_rls.sql:127`, `main.py:874`), es decir, ve **todo**. Si se le quitan todas las asignaciones por error, el acceso se abre en lugar de cerrarse.
- `usuario_sel` (`002_rls.sql:68-69`) expone `password_hash` y `mfa_secret` de los usuarios de la misma empresa. No hay permisos por columna.
- Ni `app_scope` ni las políticas comprueban `usuario.activo` (ver §7.3).

---

## 3. Trazabilidad regulatoria

### 3.1 Lo que existe
- Hay 272 citas `2.1.2.1.x` en 45 archivos. Las más densas están en `nucleo/numerador_cac_coc.py`, `cmict_service.py`, `costo_referencia_view.py` y `bcr_service.py`.
- `resultado_componente.articulo` (`001_schema.sql:73`) se muestra en `resultados.html:32` y `empresa.html:106`.
- `costo_referencia_mensual` (`recalculo_service.py:215-238`) guarda los intermedios del mes (n, af, ap, pérdidas, ccp, acumulados, `origen_numerador`).
- `ccp_fap` guarda los insumos del Fap.

### 3.2 Lo que impide rastrear un número hasta su insumo
- **Se sobrescribe sin versión:**
  - `resultado_componente` es `UNIQUE(empresa_id, servicio, componente)` (`001:75`) y se reemplaza en cada recálculo (`main.py:521`). Solo guarda `calculado_en`, sin usuario, sin versión de fórmulas y sin insumos.
  - `resultado_componente_anio` funciona igual (`021:12-25`).
  - La bitácora solo registra `"N componentes"` (`main.py:536`).
- **Valores mostrados que no se guardan:** el CMA, CMO y CMICT de "Costo de referencia" se calculan en vivo (`costo_referencia_view.py:369`). Tampoco se guardan `cmi_inicio`, `cmi_bcr0_pool`, `compensacion_detalle` ni `poir_provision`.
- **Verificación circular:**
  - `/recalcular` guarda `perfil.objetivos`.
  - `seed_recalculo.py:22-24` (`_lc_cmict_lump`) deduce el ICTA de Las Ceibas a partir del CMICT objetivo (`:31`), y luego el recálculo "reproduce" ese objetivo.
- **La bitácora puede perder eventos:** `db.audit` corre en una transacción aparte y traga cualquier error (`db.py:96-105`).
- **Citas que se contradicen:**
  - IPUF\* = 6: `perfiles_empresa.py:108` cita "2.1.2.1.3.3.1 parág. 1", mientras `bcr_service.py:355` y `ccp_view.py:29` citan "2.1.2.1.3.5.2 par. 1", que está en la sección del CMI.
  - Tope del CCP: `ccp_view.py:7` y `recalculo.html:12` dicen "con tope IPUF\*"; `ccp_view.py:76` y `recalculo_service.py:18,74` dicen "sin tope".
  - VPR₀: `bcr_service.py:1096` dice "ya capitalizado", pero `:1374-1376` y `:1723` dicen "sin capitalizar".
  - Fap: `ccp_view.py:30` cita "parágrafo 3 del art. del CCP", sin número de artículo.

### 3.3 Parámetros en código duro
- **Por empresa:**
  - `nucleo/perfiles_empresa.py` solo tiene LAS_CEIBAS, ESSMAR y AMB (`:352-353`). Contiene:
    - objetivos fijos: `:193-207`, `:257-268`, `:330-338`
    - numeradores fijos: `:211-219`, `:269-297`, `:339-346`
    - rutas de archivos locales: `:178-182`, `:249-250`, `:317-318`
    - fechas de la 688
  - **EMDUPAR y Manaure no tienen perfil.** `/recalcular` responde "Sin perfil" (`main.py:508`) y `recalculo_service.recalcular` devuelve 0 sin `base_calculo` (`:129-130`), que solo se carga por semilla para las tres empresas con perfil.
  - La migración `sql/048:42-70` incluye la semilla del POIR de Las Ceibas, buscada con `ILIKE '%ceibas%'`.
  - El catálogo de cuentas por defecto es el de Las Ceibas (`main.py:1369, 1515`).
  - El componente 1 se fija "por el POIR de EMDUPAR" (`bcr_service.py:1099-1105`).
- **Valores que no cuadran entre archivos:**
  - CCP de AMB: 53.545.843 (`perfiles_empresa.py:327`, `bcr0_cmi.py:136`), 53.545.833 (`componentes_cmx.py:42`) y 51.468.023 (`componentes_cmx.py:36`).
  - r de AMB: "POR_CONFIRMAR" en `perfiles_empresa.py:123-124` y "VALIDADA" en `:322`.
  - `R688=0.1228` (`bcr0_cmi.py:24`) frente a `r_heredada_825=0.1485` de Neiva (`perfiles_empresa.py:254`).
- **Constantes regulatorias escritas en código:**
  - IPUF\*: `IPUF_INICIO=6.0` (`bcr_service.py:355`), el respaldo `6.0` (`recalculo_service.py:48`) y la senda `SENDA_IPUF={2:[6,6,6,5,5,4]}` / `ESTANDAR_IPUF=4.0` (`ccp_view.py:24-27`, duplicada en `perfiles_empresa.py:110-113`). La senda solo cubre 6 de los 10 años.
  - Tasas y segmentos:
    - `R688_SEG` (`bcr_service.py:354`).
    - r por defecto `0.0903` (`main.py:1739`). Es la del 2.º segmento; AMB es del 1.º.
    - `r_emp=0.0` si es nulo (`bcr_service.py:1675`): el CMI queda sin remuneración y nadie avisa.
    - r y kct por segmento aparecen en 3 sitios (`sql/010:63-64`, `seed.py:16-18`, `perfiles_empresa.py:103-125`) y además se copian a `empresa` al crearla (`main.py:610`).
  - Otros valores fijos:
    - `get_pct_ac(default=0.52)` (`ingesta.py:758`) se aplica aunque la empresa no preste alcantarillado.
    - Tablas regulatorias: `FAP` (`ccp_service.py:30-39`), `ETA_*` (`energia_quimicos_service.py:25-27`), `UMBRAL_POIR=0.80` (`inversiones_service.py:21`), `FREC=1.0` (`cmict_service.py:22`).
    - Consumo básico de 16 m³ en dos sitios (`main.py:2747`, `comparacion_service.py:54`).
    - Factores de actualización (Fa): `FA_CMICT` (`seed_recalculo.py:18`) y los Fa de `componentes_cmx.py:21-43`. Además, `costo_referencia_view.py:133` redondea el Fa a 4 decimales.
  - **SMMLV:** la tabla `salario_minimo` se carga (`main.py:4330`), pero ningún cálculo la lee. El "impacto SMMLV" de AMB está fijo en `componentes_cmx.py:35`.

---

## 4. Período de inicio vs. años tarifarios

### 4.1 Modelo
- `periodos.py:14-24` es la fuente canónica: `ANIO_INICIO=2026`, `MES_INICIO=7`, `ANIO_BASE_A1=2027` y claves `inicio`, `a1`…`a10`. Este módulo está bien.
- La tabla `ano_tarifario` (`sql/008_periodos.sql:7-35`) duplica ese catálogo y **ningún `.py` la lee**.
- **`anio_tarifario` significa dos cosas distintas:**
  - un índice de la 688 (1..10) en `bcr_serie`, `poir_ejec_anual` y `poir_ejec_registro` (`014:32`, `048:19`, `049:20`);
  - el año calendario (2026…) en `aprobacion_costos` (`021:38`) y `meta_seguimiento` (`041:62`).

### 4.2 Fechas fijas fuera de `periodos.py`
- `operacion_service.py:16,19` y `recalculo_service.py:28` usan `PERIODOS=[(2026,m) for m in 7..12]` y `MES_BASE=(2026,7)`. **La operación y el recálculo no cubren los años 1–10.**
- Si `fecha_inicio_1032` es nula, se toma 2026: `main.py:514, 2226, 2291` y `bcr_service.py:335, 1561`. ESSMAR tiene `NULL` (`perfiles_empresa.py:221`).
- IPC dic-2014/dic-2025 y `ccp_2025` fijos sin importar el período: `bcr_service.py:204, 380, 1151, 1166, 1330, 1361, 1554, 1678, 1702, 2371` y `main.py:2139`.
- `comparacion_service.py:325` compara siempre el período de inicio (`POR_CLAVE["inicio"]`). `bcr_service.proyeccion(anio0=2027)` también es fijo (`:2354`).
- **Aprobación:** `_estudio_aprobado` usa por defecto `ANIO_INICIO` (`main.py:3386`) y se llama sin año en todos los casos (`main.py:3104, 3133, 3183, 3411, 3437, 3461`). Aprobar el período de inicio bloquea todo; aprobar el año 1 no bloquea nada.
- **Etiquetas de período:**
  - `ANIOS_TAR` (`main.py:2045`) solo nombra 2026 y 2027; desde 2028 usa `f"Año tarifario {a}"` con el año calendario (`main.py:2334`).
  - Si una empresa empieza tarde, su período de inicio aparece como "Primer año tarifario (2027)" (`main.py:512, 2289`).
- Comparaciones de texto con `"2026-07-01"`: `main.py:604-605, 713`, `empresa_editar.html:122`.

### 4.3 En la interfaz
- **Tres fuentes de período que no se coordinan:**
  - `emp.periodo_activo` en el menú lateral (`base.html:26`);
  - `?at=` en "Costo de referencia" (`main.py:435`, por defecto `inicio`) y en CCP (`main.py:467`);
  - `?per=` en suscriptores (`main.py:453`).

  La página puede mostrar un año distinto del que indica el menú.
- `empresa.html:103-105` muestra, junto al valor del año elegido, el "motor:" guardado, que siempre es el objetivo del período de inicio.
- Hay textos fijos del período de inicio que no siguen al período activo:
  - el pie de página `base.html:149-150`;
  - `mensual.html:7, 109` y `recalculo.html:102-104`;
  - `inversiones.html:211, 469`.

  Además, el CMI que usa `crv.variables` es siempre el de inicio (`costo_referencia_view.py:207-210, 275-278`).

---

## 5. Pruebas

### 5.1 Cómo están montadas
- **No son pruebas de pytest.** Ningún `test_*.py` define `def test_`: el código corre al importarse, usa un `check()` casero y termina con `raise SystemExit` (p. ej. `test_recalculo.py:22-25,135`). Si se corre `pytest` como dice CLAUDE.md, se ejecutan durante la recolección, escriben en la BD y terminan el proceso.
- No hay `conftest.py`, `pytest.ini`, `pyproject.toml` ni CI (`.github/workflows`). `render.yaml` no corre pruebas.
- `requirements.txt` no incluye `pytest` ni `httpx`, y `TestClient` necesita `httpx`.
- **Usan la BD real y la destruyen:**
  - Dependen de la BD con semillas (ids 1, 2, 3, admin y clave de semilla). Si `DB_APP_URL` apunta a Supabase, **corren contra producción**.
  - Hay 67 `DELETE`/limpiezas en 17 archivos. `test_bcr0_inicio.py:39-42` borra `bcr_activo`, `bcr_param` y `bcr_serie` de la empresa 1 y no los restaura.
  - Dependen del orden de ejecución.
- **Pruebas HTTP:** 20 de 21 archivos usan `TestClient` para login, CSRF, RLS y redirecciones (eso está bien). Casi nunca revisan el HTML devuelto, y no hay GET de `/empresa/{id}`, `/comparacion`, `/validacion`, `/balance`, `/suficiencia`, `/metas`, `/aprobaciones`, `/simulador` ni `/resultados`.

### 5.2 Pruebas "al peso"
- Ninguna lee un Excel. Las cifras del estudio están escritas en código (`nucleo/bcr0_cmi.py:26-28,128-138`, `componentes_cmx.py:19-44`, `numerador_cac_coc.py:111,188-189`, `perfiles_empresa.py:194-336`).
- Tolerancias: 0,1 % por defecto, 0,2 % para ESSMAR/AMB y 0,5 % para Las Ceibas.
- **Las autopruebas del núcleo nunca fallan:**
  - El `__main__` ignora el `ok` y siempre sale con código 0 (`bcr0_cmi.py:171-173`, `componentes_cmx.py:88-89`, `numerador_cac_coc.py:232-234`).
  - `autoprueba_multiempresa` solo imprime "DIF" (`bcr0_cmi.py:161-168`).
  - `arnes_reconciliacion.py:21` solo funciona ejecutándolo desde `nucleo/`.

### 5.3 Cobertura de los cálculos críticos

**Cubiertos (al menos parcialmente):**
- `recalculo_service.ccp_mes`, `_costos` (CMA y CMO al 0,1 %; el CMICT no se compara) y `recalcular` (solo comprueba > 0): `test_recalculo.py`.
- `ccp_view.indicadores/senda` y `ccp_service.fap_resuelto/cumplimiento_meta`: `test_ccp_view.py`, `test_ccp_fap.py`.
- Energía y químicos: `test_energia_quimicos.py`.
- `bcr0_calculo` y `ingresos_vp`: `test_bcr0_inicio.py`.
- `resumen`, `cumplimiento` y `proyeccion` del BCR: `test_cargue_bcr.py`.
- `poir_cmi_service.cmi_aplicable/cmi_por_codigo`: `test_poir_cmi.py` (débil: solo comprueba `>0` y `not None` en `:105`).
- `costos_service.ajuste_coc`: `test_costos_coc.py`.
- `subsidios_service.balance`: solo signos, sin montos esperados.
- `indices_service`, `balance_view.resumen` y `clasificador`.

**Sin ninguna prueba (orden de riesgo):**
1. `bcr_service.cmi_bcr0_pool` (`:1651`), la fuente del CMI que se muestra en "Costo de referencia" y en "Comparación". También `cmi_inicio` (`:1309`), `compensacion_detalle` (`:1131`), `cmi_base_componentes` (`:1474`) y `poir_provision` (`:1537`).
2. `cmict_service.py` completo: `calc_retributiva` (`:67`), `_recon`, `_comp_total`, `ta_de`, `cmict_de`.
3. `comparacion_service.py` completo: `_cargos_1032`, `_cargos_688`, `_factura_neta`, `_icuf_por_clase`, `resumen`.
4. `costo_referencia_view._calc` (`:316`), `variables` (`:187`) y `fa_componente` (`:114`).
5. `ccp_service._computar/_ipuf/_isuf/_k688` (`test_ccp_fap.py:70-71` admite que no fija el IPUFreal).
6. `bcr_service.poir_registro_computar`, `poir_desviacion`, `poir_cumplimiento`, `comparacion_688`, `cmi_tramos*`, `ccp_desde_consumos`, `segmento_688`, y todas las cargas del POIR y del CMI de proyecto.
7. `metas_service.evaluar`, `inversiones_service._estado`, `subsidios_service._tarifa_base`, `energia_quimicos_service.series_mensuales/energia_lista`.

### 5.4 Casos borde con defectos en código sin prueba
- **Lectores de números:**

  | Entrada | `ingesta._num:136` | `lector_balance._num:41` | `energia._pnum:182` | `cmict._pnum:244` | `poir_cmi._num:52` | `bcr._num_x:101` |
  |---|---|---|---|---|---|---|
  | `"1.234"` (mil) | 1,234 | 1,234 | 1,234 | 1,234 | 1234 | 1,234 |
  | `"1.234.567"` | **ValueError → 500** | **None** | None | 1234567 | 1234567 | 1234567 |
  | `"782.69"` | 782,69 | 782,69 | 782,69 | 782,69 | **78269** | 782,69 |

  Además, `cmict_service.py:59` y `energia_quimicos_service.py:31` devuelven **0.0** cuando falta el dato. `cmict_service.calc_retributiva:73-74` trata un Fr = 0 como ausente (`_num(...) or ...`).
- **Los faltantes cuentan como cero:**
  - `costo_referencia_view._calc:328` suma CE, CIQ y COIR faltantes como 0, así que el CMO sale subestimado sin aviso. En cambio, el CMA y el CMICT devuelven None.
  - `subsidios_service._tarifa_base:58-59` cae a 0.
- **Carga parcial:** `ingesta.cargar_comercial` (`:216-223`) borra el mes antes de validar, y las filas que fallan después solo se reportan. El mes queda cargado a medias.
- **Límites sin probar:** IPUF en 6, 8, 11,5 y 15 (`ccp_service._rango:46-53`); cumplimiento al 20 % (`:60`); `segmento_688` con ≤ 5.000 suscriptores, que devuelve None (`bcr_service.py:358-367`); `ccp_mes` con N = 0; `metas.evaluar` con objetivo 0.

---

## 6. Experiencia de usuario

### 6.1 Errores que el usuario puede encontrar
- **Formularios rotos:** `templates/mensual.html:128` y `templates/recalculo.html:117` envían `name="archivo"` a `/cargar-csv`, pero la ruta exige `archivos` (`main.py:1128`, `File(..., alias="archivos")`). Lo más probable es que respondan **422 en JSON**. Las pruebas no lo detectan porque envían `archivos` directamente (`test_cargue.py:43`).
- **Indicador de paso incorrecto:** la lista `pasos` de `cargar.html:56-60` no incluye `ref688` ni `subsidios`. En esas pestañas muestra "Paso 2 de 6 · Comercial", y el botón final salta de CMICT a Validación sin pasar por Subsidios.
- **Tres numeraciones para los mismos pasos:**
  - el menú lateral (contadores CSS, `style.css:44-48`; "Punto de partida" solo aparece en el período de inicio, así que la numeración cambia según el período);
  - las pestañas de `inversiones.html:19-24` (07–10);
  - los títulos h2 (`inversiones.html:733, 809, 1005, 1151`: "Paso 4–7").
- **Mensajes que contradicen o no sirven:**
  - `recalculo.html:12` dice "con tope IPUF\*".
  - `recalculo.html:26-27` pide al usuario final correr `seed_recalculo.py`.
  - `validacion.html:126` muestra "Módulo por implementar".

### 6.2 Mensajes tras cargar archivos
- **Nombres de excepción en lugar de explicaciones.** El usuario ve el nombre técnico del error (p. ej. "fila 7: DataError"):
  - `ingesta._ins:180` devuelve `type(ex).__name__`.
  - ~30 rutas de `main.py` arman `err=...({type(e).__name__})` (p. ej. `:1027, 1073, 1557, 3261`).
  - Lo mismo en `bcr_service.py:154, 606, 771, 1034, 1850, 1896, 2104-2108`.
- **Se muestra solo parte de los errores:**
  - `errs[:3]` (`main.py:1155`), `errores[:4]` (`:1220`) y `err[:2]` (`:1246`);
  - energía y químicos solo dan el conteo (`:1416, 1486`);
  - factores solo dicen "con avisos" (`:3263`).
- **Mensajes armados mal en la URL:** se construyen con `.replace(" ", "+")` sin codificar (`main.py:1155, 1220, 1246`), así que un `&`, `#` o `%` los corta.
- **Avisos que cualquier enlace puede fabricar:** `msg` y `err` se leen del query string (`main.py:126-127`) y se muestran como avisos oficiales (`base.html:144-145`). Están escapados, pero cualquier enlace puede mostrar un texto falso, y el aviso reaparece al recargar.
- **Sin manejador global de errores:** un error no capturado (p. ej. `ingesta._num` en `cargar_csv`, `main.py:1148`) muestra un "Internal Server Error" genérico.

### 6.3 Coherencia visual y código de plantillas
- **Estilos y scripts dentro de las plantillas:**
  - 357 atributos `style=` (191 en `inversiones.html`, 62 en `cargar.html`).
  - Bloques `<style>` en 12 plantillas, incluido `base.html:161-166`.
  - Bloques `<script>` en línea: `cargar.html:1097-1271` (~175 líneas, con un graficador SVG), `suficiencia.html:82-148`, `empresa_nueva.html` / `empresa_editar.html` (código duplicado entre ambas) y otros.
- **Código duplicado:** la macro `bchart` con su CSS (`ccp.html:24-39,175-189` = `suscriptores.html:7-22,137-147`), la macro `n2` (`ccp.html:4`, `suscriptores.html:4`) y el JS de pestañas (`cargar.html:1163-1177` vs `1180-1194`).
- **Clases CSS en conflicto:**
  - `.checks` definida dos veces (`style.css:139, 248`).
  - `.pos` es neutra en `style.css:272` y verde en `:188`.
  - `.up`/`.dn` son rojo y verde en `comparacion.html:250` pero cobre y verde en `style.css:197`.
  - `.chart-wrap`, `.tbl-wrap`, `.chip` y `.mut` se redefinen por página.
  - `.tabla .form` (`style.css:301`) choca con `.form{display:flex}` (`:131`).
- **Restos de una paleta anterior:**
  - colores de respaldo viejos (`#faf8f2`, `#15604f`) en `empresa.html`, `ccp.html` y `cargar.html`;
  - variables que no existen: `--fg`, `--info-bg`, `--info-ln`, `--teal-bg`;
  - colores escritos directamente: `#1f8a70`, `#b5342b` (`inversiones.html:216,225`).

### 6.4 Formato de números
- **Pesos y $/m³:** el filtro `valor` con unidad `'$'` no pone el símbolo y usa 0 decimales (`main.py:94-96`). El CMI se ve como "832 /m³" (`inversiones.html:215,220`), mientras `recalculo.html:51-53` lo muestra con 2 decimales.
- **Punto decimal en lugar de coma:** `empresa.html:19-20` ("9.03%"), `inversiones.html:216,225`, `ipc.html:4`, `recalculo.html:48`.
- **Coma decimal pero sin separador de miles:** `ccp.html:4`, `suscriptores.html:4-6`, `comparacion.html:6-8` ("12345,67").
- **Otras inconsistencias:**
  - el espacio antes del % ("3,1 %" vs "3,1%");
  - la escala del JS ("MM" y "M" en `cargar.html:1202-1206`) frente al filtro `millones` de Python;
  - inputs que se precargan con el número en formato Python (`580000000.0`, `cargar.html:899,903`).

### 6.5 Navegación, accesibilidad y pantallas pequeñas
- **Navegación:**
  - El menú tiene 9 grupos y hasta 3 niveles ("POIR 688" está anidado, `base.html:53-62`).
  - "Subsidios y contribuciones" aparece dos veces para páginas distintas (`base.html:42, 114`).
  - `/dashboard`, `/recalculo` y `/mensual` no están en el menú.
  - El período activo solo se ve en el menú lateral, que en móvil queda arriba de todo (`style.css:228-231`).
- **Accesibilidad:**
  - Tablas sin `<th>`: `aprobaciones.html:52`, `validacion.html:121`, `inversiones.html:844`.
  - SVG con `role="img"` pero sin `aria-label`/`<title>`: `ccp.html:9,27`, `suscriptores.html:10`, `comparacion.html:146`.
  - Campos sin etiqueta: `cargar.html:899,903,1155`.
  - Falta `aria-current` en el menú y `role="tab"` en las pestañas.
  - Contraste bajo: `.tab .num` (~2,6:1, `style.css:98`) y texto de 7 px en `ccp.html:182`.
  - 7 `onchange="this.form.submit()"` que cambian de página al mover el foco con el teclado.
  - `confirm('…{{ x.municipio }}…')` dentro de atributos (`cargar.html:23,410`, `usuarios.html:79`): un valor con `'` rompe el JS.
- **Pantallas pequeñas:**
  - `style.css` solo tiene 2 puntos de corte (breakpoints) y `.tabla` no tiene `overflow-x`.
  - Solo 12 de 21 tablas en `inversiones.html` y 8 de 20 en `cargar.html` van dentro de un contenedor con scroll horizontal.
  - Las tablas de 10–12 columnas de `recalculo.html` se desbordan.

---

## 7. Seguridad, rendimiento y despliegue

### 7.1 Clave de sesión y autorización en la cookie (crítica si se cumple la condición)
- Si `APP_ENV` no es `prod`, la clave de sesión es la constante `dev-insecure-change-me-en-produccion` (`config.py:36-43`). `config.py:4-5` promete además exigir la clave de la BD en producción, y no lo hace.
- El rol, `allow_all` y `empresa_ids` se calculan al iniciar sesión y se guardan en la cookie (`main.py:226-235`). **Con la clave por defecto, cualquiera puede firmar una cookie de administrador.** → V1.

### 7.2 Secretos en el repositorio (alta)
- `despliegue/reset_password_admin_supabase.sql:2-9`: clave temporal del admin en texto plano, su hash y el correo del administrador.
- `despliegue/supabase_seed.sql:46-51`: usuarios reales con el mismo hash y `debe_cambiar_pass=false`.
- `config.py:54` y `README.md:135`: la clave de las semillas.
- `despliegue/supabase_setup.sql:777`: la clave de `app_user`, que hay que confirmar si se cambió.
- `nucleo/activos_bcr0_*.csv` y `numerador_lasceibas.json`: datos de empresas reales en el repo.

Además de borrarlos, hay que **rotar** esas claves: el historial de git los conserva.

### 7.3 Sesión, login y MFA
- **La sesión no se revalida (alta):** desactivar un usuario, cambiarle el rol o reasignarle empresas (`main.py:906-939`) no afecta a las sesiones abiertas. `SESSION_MAX_AGE=3600` (`config.py:46`) se renueva con cada petición, así que funciona por inactividad y no hay un vencimiento absoluto.
- **La cookie va firmada pero no cifrada:** durante el alta de MFA lleva el secreto TOTP (`main.py:365`).
- **Login (media):**
  - Solo hay bloqueo por cuenta (`003_hardening.sql:32-61`), sin límite por IP.
  - Se puede saber qué correos existen por el mensaje "Cuenta bloqueada" (`main.py:260-263`) y porque bcrypt solo corre si el usuario existe (`:264`), lo que cambia el tiempo de respuesta.
- **MFA (media):**
  - Es opcional, también para el admin.
  - `/mfa` POST no limita los intentos (`main.py:292-306`).
  - Activarla o desactivarla no pide reautenticarse (`:359-395`).
  - `debe_cambiar_pass` solo redirige una vez (`:280`).
- **Lo que está bien:** el CSRF está en los 135 POST; las cookies son `httponly` y `samesite=strict`. `/logout` es GET (impacto bajo).

### 7.4 Cabeceras y plantillas
- La CSP (`main.py:61-74`) usa `'unsafe-inline'` en script y style, lo que anula buena parte de su protección. **Además, bloquea Google Fonts**, que `base.html:8-10` carga sin que `fonts.googleapis.com` ni `fonts.gstatic.com` estén en `style-src`/`font-src`. En producción no se cargan las tipografías.
- `|safe` solo en `ipc.html:63` y `suficiencia.html:81`. Este último usa `json.dumps`, que no escapa `</script>`; conviene `|tojson`.
- No hay inyección SQL: los f-strings solo interpolan nombres fijos.
- `/docs`, `/redoc` y `/openapi.json` son públicos (`main.py:57`). No hay manejador de excepciones ni logging.

### 7.5 Carga de archivos (media)
- No hay límite global de tamaño. Los archivos se leen enteros en memoria y el tamaño se revisa después (`main.py:1984-1990, 2430-2436, 2666-2671`), o nunca (`_leer_csv` `:212`, catálogos, balance, cargas masivas).
- `/tasa-soporte` (`main.py:3686-3712`) no limita ni el tamaño ni la extensión, y no deja rastro en la bitácora.
- openpyxl abre los `.xlsx` sin límite (riesgo de bomba zip; Render free tiene 512 MB).
- Los adjuntos se guardan como `bytea` (hasta 25 MB) en una BD con límite de 500 MB.
- Un nombre de archivo con caracteres fuera de latin-1 en `Content-Disposition` provoca un error 500 (`main.py:2023-2025, 2466-2468, 2701, 3319`).

### 7.6 Endpoints `async` que bloquean el servidor (alta)
- `main.py:1160` (lote SUI de 12 archivos), `1920`, `3543`, `3687`, `4168` y `4201` son `async def`, pero llaman a SQLAlchemy síncrono y a openpyxl.
- Con un solo worker, **la app entera se congela para todos** mientras dura una carga.
- Arreglo: declararlos como `def` (FastAPI los corre en un hilo aparte) o usar `run_in_threadpool`.

### 7.7 Rendimiento
- `/empresa/{eid}/inversiones` (`main.py:1720-1789`) hace ~23 llamadas a servicios en cada GET, sin importar la pestaña: `bcr0_calculo` y `cmi_inicio` corren dos veces. `/cargar` (`main.py:2904-3031`) hace ~21. No hay caché.
- **Consultas N+1 y escrituras fila a fila:**
  - `aps_service.lista` hace una consulta por municipio (`aps_service.py:94-95`).
  - Hay INSERT fila a fila con un SAVEPOINT por fila (`ingesta.py:176`, `bcr_service.py:600, 762, 1005, 1834, 1888, 2095`).
  - `operacion_service` recalcula todo el histórico en cada carga (`main.py:1151, 1210, 1281`).
- Las políticas RLS llaman a `app_allow_all()` sin `(SELECT …)`, así que la función puede evaluarse fila a fila.

### 7.8 Pool de conexiones (media)
- `create_engine` usa el pool por defecto (5 + 10 = 15 conexiones), sin `pool_size` ni `pool_recycle` (`db.py:15-16`). Contra el pooler de Supabase free, y con la instancia vieja y la nueva conviviendo durante un deploy, puede agotar las conexiones.
- Si se pasa al puerto 6543 (modo transaction), hay que poner `prepare_threshold=None` en psycopg3.

### 7.9 Despliegue
- `render.yaml` de app_1032 es igual al de la raíz y **no define `rootDir`**: si alguien sincroniza el Blueprint, se despliega el `main.py` viejo.
- `render.yaml` no define `healthCheckPath` (aunque existe `/salud` en `main.py:4395`), `--proxy-headers` ni `PYTHON_VERSION`.
- `requirements.txt` fija las 12 dependencias directas, pero no las transitivas (pydantic, anyio…), y no hay lock.
- No hay `.gitignore` en la raíz del repo, solo en app_1032. Hoy no hay `__pycache__` ni `.env` versionados.
- Plan free: arranque en frío en Render y pausa de Supabase tras una semana sin uso.

---

## 8. Lista priorizada de mejoras

Escalas: **Impacto** alto/medio/bajo · **Esfuerzo** S (≤ ½ día), M (1–3 días), L (1–2 semanas), XL (> 2 semanas) · **Riesgo** de romper algo al hacer el cambio.

### 8.1 Arreglos rápidos

| # | Mejora | Hallazgos | Impacto | Esfuerzo | Riesgo |
|---|---|---|---|---|---|
| R1 | Verificar `APP_ENV=prod` y `APP_SECRET_KEY` en Render; hacer que `config.py` falle si no es prod y `PORT`/`RENDER` está definido | §7.1 | Alto | S | Bajo |
| R2 | En Supabase: `REVOKE EXECUTE ... FROM anon, authenticated` sobre las funciones `app_*`; `REVOKE ALL ON ALL TABLES ... FROM anon, authenticated`; añadir `TO app_user` a las políticas (nueva migración + `_supabase.sql`) | §2.4 | Alto | S | Bajo |
| R3 | Retirar del repo `reset_password_admin_supabase.sql`, los hashes de `supabase_seed.sql` y la clave de `app_user`; **rotar** las claves del admin y de `app_user`; `.gitignore` en la raíz | §7.2 | Alto | S | Bajo |
| R4 | `name="archivo"` → `name="archivos"` en `mensual.html:128` y `recalculo.html:117`, y una prueba HTTP que envíe exactamente lo que manda la plantilla | §6.1 | Alto | S | Bajo |
| R5 | Decidir **una** regla para la factura con contribución y aplicarla en `main.py:2775`, `operacion_service.py:130` y `comparacion_service.py:255` | §1.3 | Alto | S | Medio (cambia cifras) |
| R6 | Los 6 `async def` → `def` | §7.6 | Alto | S | Bajo |
| R7 | Límite de tamaño por carga (middleware + chequeo antes de `read()`), y validar extensión y tamaño en `/tasa-soporte` | §7.5 | Medio | S | Bajo |
| R8 | Arreglar la CSP: agregar `fonts.googleapis.com`/`fonts.gstatic.com`, o servir las fuentes desde `static/` | §7.4 | Medio | S | Bajo |
| R9 | `inicializar.sh` hasta la 053 (bucle sobre `sql/0*.sql` sin `_supabase`); numerar las dos `migracion_*.sql` (054, 055); documentar el hueco de la 033 | §2.1 | Alto | S | Bajo |
| R10 | Corregir la 042 (`ALTER COLUMN ... SET DEFAULT/NOT NULL`) y revisar el `DELETE` de la 050 en las empresas que solo prestan alcantarillado | §2.2 | Medio | S | Medio |
| R11 | `ingesta._num` debe devolver un error legible en lugar de un 500; arreglar `poir_cmi._num` (`782.69` → 78269) | §5.4 | Alto | S | Medio |
| R12 | Lista `pasos` completa en `cargar.html:56-60` (con `ref688` y `subsidios`) | §6.1 | Medio | S | Bajo |
| R13 | Mensajes de carga: texto en español en vez del nombre de la excepción, todos los errores (lista desplegable), codificar con `urllib.parse.quote` | §6.2 | Medio | M | Bajo |
| R14 | Límite de intentos en `/mfa`; MFA obligatoria para Administrador; mismo mensaje y tiempo de respuesta en el login | §7.3 | Medio | S | Bajo |
| R15 | `FastAPI(docs_url=None, redoc_url=None, openapi_url=None)` en prod; manejador global de excepciones con logging | §7.4 | Medio | S | Bajo |
| R16 | `render.yaml`: `rootDir: costos-1032/app_1032`, `healthCheckPath: /salud`, `PYTHON_VERSION`; borrar el `render.yaml` de la raíz | §7.9 | Medio | S | Bajo |
| R17 | Pool explícito (`pool_size=3, max_overflow=2, pool_recycle=300`) | §7.8 | Medio | S | Bajo |
| R18 | Textos del período sacados de `periodos.py`/`periodo_activo` (pie de `base.html`, `mensual.html`, `recalculo.html`); quitar "corre `seed_recalculo.py`" y "Módulo por implementar" | §4.3, §6.1 | Medio | S | Bajo |
| R19 | Unificar las citas contradictorias (IPUF\*, tope del CCP, VPR₀) tras confirmarlas contra el PDF de la Res. 1032 | §3.2 | Medio | S | Bajo |
| R20 | Hacer que las autopruebas del núcleo salgan con código ≠ 0 cuando fallan (`sys.exit(0 if ok else 1)`) | §5.2 | Medio | S | Bajo |
| R21 | Índices que faltan (`auditoria(en)`, `aprobacion_costos(empresa_id)`, `aprobacion_archivo(aprobacion_id)`, `meta_archivo`) y borrar los redundantes | §2.3 | Bajo | S | Bajo |
| R22 | Analista sin empresas: que no vea nada (en lugar de `allow_all`) | §2.4 | Medio | S | Medio |
| R23 | `|tojson` en `suficiencia.html:81`; sacar los `confirm()` con datos del usuario a `data-*` | §6.5, §7.4 | Bajo | S | Bajo |

**Orden sugerido:** primero R1–R3 (seguridad, hoy); después R4, R5, R6 y R11 (errores que afectan a usuarios y cifras); y luego el resto.

### 8.2 Refactorizaciones de fondo

| # | Mejora | Hallazgos | Impacto | Esfuerzo | Riesgo |
|---|---|---|---|---|---|
| F1 | **Motor de cálculo único:** una implementación por fórmula (compensación VA₀, CCP, CMA/CMO/CMICT, CMI, factura) en un paquete puro (`nucleo/` o `motor/`) que reciba insumos y devuelva resultado + traza. Servicios y vistas solo leen insumos y llaman al motor. `/recalcular` deja de guardar `perfil.objetivos`; los objetivos pasan a ser **solo** valores esperados en las pruebas | §1.3, §1.4, §3.2 | Alto | XL | Alto: cambia cifras. Mitigar con F3 antes |
| F2 | **Persistencia auditable:** tabla `corrida_calculo` (id, empresa, período, usuario, fecha, versión del motor/commit, hash de insumos) + `resultado_*` versionado por corrida + traza (insumo → artículo → valor). La aprobación apunta a una corrida concreta | §3.2 | Alto | L | Medio |
| F3 | **Suite pytest real:** `conftest.py` con BD efímera (Postgres en contenedor o esquema temporal), fixtures por empresa, `def test_*`, `pytest`+`httpx` en `requirements-dev.txt`, CI en GitHub Actions. Pruebas "al peso" parametrizadas de Las Ceibas/ESSMAR/AMB para **CMI (`cmi_bcr0_pool`), CMICT y la comparación 688/1032**, y pruebas de borde (§5.4). Prohibir que las pruebas apunten a Supabase | §5 | Alto | L | Bajo |
| F4 | **Parámetros regulatorios en BD con vigencia:** IPUF\*/senda (10 años), r/kct por segmento, R688, FAP, ETA, básico, umbral POIR, pct_ac por empresa, SMMLV. Una sola fuente (eliminar las copias de `seed.py`/`perfiles_empresa.py`/`sql/010`). Fichas de parámetros por empresa para EMDUPAR y Manaure | §3.3 | Alto | L | Medio |
| F5 | **Modelo de período único:** `periodos.py` como única fuente y eliminar `ano_tarifario` (o usarla); renombrar `anio_tarifario` según su significado (`anio_688` vs `anio_calendario`); sacar `PERIODOS`/`MES_BASE`/IPC/`ccp_2025` como función del período; `_estudio_aprobado(anio)` por período; un solo selector de período (`periodo_activo` + override explícito y visible en el encabezado) | §4 | Alto | L | Medio |
| F6 | **Partir `main.py`** en `routers/` por dominio (auth, empresa, cargue, inversiones/BCR, CCP, subsidios, aprobaciones, admin) con una dependencia FastAPI `empresa_ctx` (login + empresa + scope + período) que reemplace los 126 preámbulos. **Capa de repositorio**: mover el SQL de rutas y vistas a `repos/`. Partir `bcr_service.py` (BCR₀, CMI, POIR, cargas) | §1.1, §1.2, §1.5 | Medio | L | Medio (mecánico; hacerlo después de F3) |
| F7 | **Migraciones con control:** tabla `schema_migrations` + script de aplicación idempotente (o Alembic con SQL crudo) que también sirva para Supabase; eliminar la introspección de `information_schema` en `bcr_service`; consolidar `despliegue/` | §2.1 | Alto | M | Bajo |
| F8 | **Sesión server-side o revalidada:** guardar solo `user_id` + versión de sesión en la cookie y resolver rol/alcance por petición (cacheado unos segundos); invalidar al desactivar o cambiar rol; vencimiento absoluto; comprobar `usuario.activo` en `app_scope` | §7.3, §2.4 | Alto | M | Medio |
| F9 | **RLS más fina:** políticas separadas SELECT vs INSERT/UPDATE/DELETE por rol (auditor solo lectura en BD), `FORCE ROW LEVEL SECURITY`, FKs compuestas `(empresa_id, id)`, vista `usuario_publico` sin hash/secret | §2.3, §2.4 | Medio | M | Medio |
| F10 | **Dinero en `numeric`** y CHECKs (`mes`, `servicio`), `cod_dane` con tipo y FK únicos | §2.3 | Medio | M | Medio (afecta redondeos al peso) |
| F11 | **Sistema de UI:** un único `fmt` (pesos, $/m³, %, miles) usado en Jinja y JS; CSS en `static/` sin `style=` ni `<style>` por página; JS en `static/js/` (permite una CSP sin `unsafe-inline`); macros compartidas (`bchart`, tablas con `overflow-x`); una numeración de pasos generada desde una sola lista; accesibilidad (th/scope, aria, contraste) | §6.3–6.5, §7.4 | Medio | L | Bajo |
| F12 | **Rendimiento de pantallas pesadas:** calcular solo la sección pedida en `/inversiones` y `/cargar`; cachear por (empresa, período, versión de insumos) o leer de la corrida persistida (F2); cargas en bloque (`executemany`/`COPY`) con validación previa **antes** de borrar | §7.7, §5.4 | Medio | M | Bajo |
| F13 | **Adjuntos fuera de la BD** (Supabase Storage) con límite y tipo validados | §7.5 | Bajo | M | Bajo |

**Secuencia recomendada:** F3 → F7 → F1 (+F4) → F2 → F5 → F6 → F8/F9 → F10–F13.

Las pruebas (F3) y el control de migraciones (F7) protegen todo lo demás. F1 es la que más valor regulatorio aporta, pero cambia cifras, así que necesita F3 antes.

---

## 9. Anexo

### 9.1 Cómo se hizo
- Lectura estática de `main.py`, servicios, `nucleo/`, `sql/`, `despliegue/`, plantillas y `static/style.css`.
- Verificación directa de: el campo `archivo`/`archivos`, las fórmulas de factura en `main.py:2775`/`comparacion_service.py:255`, `PERIODOS` fijos, los `async def`, la CSP frente a Google Fonts, `inicializar.sh` hasta la 032, la clave por defecto en `config.py` y los secretos en `despliegue/`.

### 9.2 Qué no se verificó
- Configuración real de Render (variables, Root Directory) y estado/permisos reales de Supabase.
- Ejecución de la suite y de la app (no hay Python configurado en esta máquina).
- La interpretación regulatoria de las contradicciones (tope del CCP, regla de la contribución, citas de artículos): queda **pendiente de confirmar contra el PDF de la Res. CRA 1032/2026** y la Ley 142.

### 9.3 Consultas sugeridas en Supabase (solo lectura)
```sql
-- Permisos de anon/authenticated sobre funciones app_*
SELECT p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'EXECUTE') AS puede
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
CROSS JOIN (VALUES ('anon'),('authenticated')) r(rolname)
WHERE n.nspname = 'public' AND p.proname LIKE 'app\_%';

-- Tablas con RLS y si está forzada
SELECT relname, relrowsecurity, relforcerowsecurity
FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r' ORDER BY 1;

-- Permisos de tabla para anon/authenticated
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND grantee IN ('anon','authenticated');

-- ¿Llegó la BD a la 051–053?
SELECT column_name FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'empresa' AND column_name = 'metodologia_anterior';
```
