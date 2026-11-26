-- 055_bcr_alta_supabase.sql — Inversiones que entran a la BCR expost (CMI_BCR) en los años 1–10. Ejecutar en Supabase (editor SQL). Idéntico a sql/055_bcr_alta.sql.

-- =====================================================================
--  055_bcr_alta.sql — Inversiones que entran a la BCR expost (CMI_BCR) en los años 1–10.
--
--  En el período de inicio la BCR₀ sale del balance desde la aplicación de la 688. Desde el
--  año tarifario 1 la lógica es parecida pero solo sobre el PERÍODO ANTERIOR: al trabajar el
--  año k se cargan, por activo, las inversiones que entraron en operación en el período k−1.
--  Es la variable VAEOᵢ₋₁ del art. 2.1.2.1.3.5.10; la actualización de la base activo por activo
--  (recuperación, ajuste por CCP, salida sin saldo, PRR) la hace bcr_anual_service.py.
--
--  periodo   = período EN QUE se realizó la inversión ('inicio', 'a1'…'a10').
--  valor     = valor de adquisición soportado en los estados financieros (par. 2 del art.
--              2.1.2.1.3.5.10), en pesos de dic del año en que entró en operación.
--  fecha     = entrada en operación (sin fecha o posterior al cierre del período = obra en curso).
--  vida_util = plazo de recuperación regulado PR (art. 2.1.2.1.3.5.13) = PRR inicial (art. .12 par. 1).
--  Idempotente; RLS por empresa; grants a app_user.
-- =====================================================================

CREATE TABLE IF NOT EXISTS bcr_alta (
  id            bigserial PRIMARY KEY,
  empresa_id    integer NOT NULL REFERENCES empresa(id) ON DELETE CASCADE,
  periodo       text    NOT NULL,                 -- inicio | a1 … a10
  id_activo     text    NOT NULL,
  nombre        text,
  servicio      text    NOT NULL,                 -- acueducto | alcantarillado
  valor         numeric(18,2) NOT NULL,
  fecha         date,
  vida_util     numeric(6,2) NOT NULL,
  observacion   text,
  cargado_por   integer REFERENCES usuario(id),
  cargado_en    timestamptz NOT NULL DEFAULT now(),
  CHECK (servicio IN ('acueducto','alcantarillado')),
  CHECK (periodo = 'inicio' OR periodo ~ '^a([1-9]|10)$'),
  CHECK (valor >= 0 AND vida_util > 0)
);
CREATE INDEX IF NOT EXISTS ix_bcralta_emp ON bcr_alta (empresa_id, periodo);

ALTER TABLE bcr_alta ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS bcralta_all ON bcr_alta;
CREATE POLICY bcralta_all ON bcr_alta FOR ALL
  USING (app_allow_all() OR empresa_id = ANY (app_empresa_ids()))
  WITH CHECK (app_allow_all() OR empresa_id = ANY (app_empresa_ids()));

GRANT SELECT, INSERT, UPDATE, DELETE ON bcr_alta TO app_user;
GRANT USAGE, SELECT ON SEQUENCE bcr_alta_id_seq TO app_user;
