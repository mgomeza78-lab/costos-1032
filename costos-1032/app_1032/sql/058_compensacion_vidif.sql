-- =====================================================================
--  058_compensacion_vidif.sql — Compensación de la base sobre el conjunto y obras por fuera
--  del POIR de la 688 (VIDIF_688).
--
--  1) empresa.compensacion_poir688: cómo se tratan los VA₀ negativos del POIR de la 688.
--       'conjunto'  (por defecto) — art. 2.1.2.1.5.2.1.1: se descuentan de los VA₀ positivos
--                   del mismo servicio (BCR + POIR + obras por fuera del POIR + VI_AO), por
--                   menor PRR₀ y, a igual PRR₀, por mayor valor.
--       'arrastrar' — lectura alternativa: la sobre-recuperación del POIR no toca la BCR₀ y se
--                   arrastra para compensar el POIR futuro.
--  2) empresa.vidif_incluir_por_confirmar: si las obras marcadas «POR CONFIRMAR» (contribución
--     a las metas) entran a la base.
--  3) bcr_vidif: obras ejecutadas durante la 688, en operación al 30-jun-2026, no incluidas en
--     el POIR (VIDIF_688, art. 2.1.2.1.3.5.6). VA₀ = costo × IPC dic-2025 / IPC del mes de
--     operación (sin descuento de ingreso ni capitalización con r688); PRR₀ = PR − TO.
--  Rol dueño (postgres). Idempotente.
-- =====================================================================

ALTER TABLE empresa ADD COLUMN IF NOT EXISTS compensacion_poir688 text NOT NULL DEFAULT 'conjunto';
ALTER TABLE empresa DROP CONSTRAINT IF EXISTS empresa_compensacion_poir688_chk;
ALTER TABLE empresa ADD CONSTRAINT empresa_compensacion_poir688_chk
  CHECK (compensacion_poir688 IN ('conjunto', 'arrastrar'));
ALTER TABLE empresa ADD COLUMN IF NOT EXISTS vidif_incluir_por_confirmar boolean NOT NULL DEFAULT false;

COMMENT ON COLUMN empresa.compensacion_poir688 IS
  'VA₀ negativos del POIR 688: conjunto (art. 2.1.2.1.5.2.1.1, por defecto) o arrastrar al POIR futuro.';
COMMENT ON COLUMN empresa.vidif_incluir_por_confirmar IS
  'Si las obras VIDIF_688 con contribución a metas POR CONFIRMAR entran a la BCR₀.';

CREATE TABLE IF NOT EXISTS bcr_vidif (
  id               bigserial PRIMARY KEY,
  empresa_id       integer NOT NULL REFERENCES empresa(id) ON DELETE CASCADE,
  id_obra          text    NOT NULL,
  servicio         text    NOT NULL,           -- acueducto | alcantarillado
  contrato         text,
  descripcion      text,
  tipo_activo      text,
  pr               double precision,           -- plazo de recuperación PR (art. 2.1.2.1.3.5.13), años
  fecha_operacion  date,                        -- entrada en operación
  costo            double precision,           -- costo en el año de entrada en operación (pesos corrientes)
  en_operacion     boolean NOT NULL DEFAULT true,
  contribuyo_metas text    NOT NULL DEFAULT 'POR CONFIRMAR',   -- SI | NO | POR CONFIRMAR
  observacion      text,
  cargado_por      integer REFERENCES usuario(id),
  cargado_en       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT bcr_vidif_contrib_chk CHECK (contribuyo_metas IN ('SI', 'NO', 'POR CONFIRMAR')),
  CONSTRAINT bcr_vidif_serv_chk CHECK (servicio IN ('acueducto', 'alcantarillado'))
);
CREATE INDEX IF NOT EXISTS ix_bcrvidif ON bcr_vidif(empresa_id, servicio);

ALTER TABLE bcr_vidif ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS bcrvidif_all ON bcr_vidif;
CREATE POLICY bcrvidif_all ON bcr_vidif FOR ALL
  USING (app_allow_all() OR empresa_id = ANY (app_empresa_ids()))
  WITH CHECK (app_allow_all() OR empresa_id = ANY (app_empresa_ids()));

GRANT SELECT, INSERT, UPDATE, DELETE ON bcr_vidif TO app_user;
GRANT USAGE, SELECT ON SEQUENCE bcr_vidif_id_seq TO app_user;
