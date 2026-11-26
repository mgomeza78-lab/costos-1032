-- 056_poir1032_vcost_supabase.sql — Costo incurrido de los activos del POIR 1032 (VCost). Ejecutar en Supabase (editor SQL). Idéntico a sql/056_poir1032_vcost.sql.

-- =====================================================================
--  056_poir1032_vcost.sql — Costo incurrido de los activos del POIR 1032 (VCost).
--
--  Para el balance anual del CMI_POIR (art. 2.1.2.1.3.5.14 par. 3 y art. 2.1.2.1.3.5.17):
--      VPR_ACT_POIRⱼ,ᵢ₋₁ = VCostⱼ,ᵢ₋₁ − VRecⱼ,ᵢ₋₁
--  VCost = valor del costo incurrido en el activo que entró en operación en el año en que se
--  proyectó, SIN aportes bajo condición (se carga ya descontado), en pesos de diciembre de ese año.
--  La fecha real de entrada en operación ya existe (proyecto_inversion.fecha_real_operacion).
--  Sin cambios de RLS (la política de proyecto_inversion no cambia). Idempotente.
-- =====================================================================

ALTER TABLE proyecto_inversion ADD COLUMN IF NOT EXISTS vcost numeric(18,2);

COMMENT ON COLUMN proyecto_inversion.vcost IS
  'POIR 1032: costo incurrido sin aportes bajo condición, pesos de dic del año de entrada en operación (art. 2.1.2.1.3.5.17)';
