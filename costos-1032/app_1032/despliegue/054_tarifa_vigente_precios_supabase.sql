-- 054_tarifa_vigente_precios_supabase.sql — Mes de precios de la tarifa vigente por canasta. Ejecutar en Supabase (editor SQL). Idéntico a sql/054_tarifa_vigente_precios.sql.

-- =====================================================================
--  054_tarifa_vigente_precios.sql — mes de precios de la tarifa vigente, por canasta.
--
--  El motor de indexación (operacion_service.calcular_tarifas) cubre ahora el período de
--  inicio y los años tarifarios 1–10 con la regla de precios de la 1032:
--    · costos del período a precios de diciembre del año anterior;
--    · actualización para la aprobación con los últimos IPC / IPCs disponibles;
--    · indexación posterior por el gatillo del 3 %, por canasta.
--  Cada fila registra a precios de qué mes (índice) están sus cargos:
--    precios_ipcs → CMA, CMO, CMICT (canasta IPC sin alimentos)
--    precios_ipc  → CMI            (canasta IPC)
--  `factor_acumulado` pasa a medirse respecto de los costos del período (precios de dic).
--  Sin cambios de RLS (la política de tarifa_vigente sigue igual): no requiere variante _supabase.
--  Idempotente.
-- =====================================================================

ALTER TABLE tarifa_vigente ADD COLUMN IF NOT EXISTS precios_ipcs date;
ALTER TABLE tarifa_vigente ADD COLUMN IF NOT EXISTS precios_ipc  date;

COMMENT ON COLUMN tarifa_vigente.precios_ipcs IS 'Mes del índice IPCs al que están expresados CMA, CMO y CMICT';
COMMENT ON COLUMN tarifa_vigente.precios_ipc  IS 'Mes del índice IPC al que está expresado el CMI';
COMMENT ON COLUMN tarifa_vigente.factor_acumulado IS 'Cargo fijo / CMA del período (a precios de dic del año anterior)';
