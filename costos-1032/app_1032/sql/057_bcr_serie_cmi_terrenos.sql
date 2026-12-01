-- =====================================================================
--  057_bcr_serie_cmi_terrenos.sql — CMI de terrenos en la serie de agua facturada 688.
--
--  Cada estudio de la 688 tuvo su propio inventario y sus propios terrenos, así que el CMI de
--  terrenos cambia de un tramo a otro. La serie mensual (Paso 1) puede traerlo en la columna
--  `cmi_terrenos`; en ese caso `cmi_bcr` va SIN terrenos y el CMI cobrado es
--  cmi_poir + cmi_bcr + cmi_terrenos. Si no se reporta, se sigue tomando del detalle por activo.
--  El código ya leía esta columna si existía; esta migración la crea.
--  Sin cambios de RLS (la política de bcr_serie sigue igual): no requiere variante _supabase.
--  Idempotente.
-- =====================================================================

ALTER TABLE bcr_serie ADD COLUMN IF NOT EXISTS cmi_terrenos numeric;

COMMENT ON COLUMN bcr_serie.cmi_terrenos IS 'CMI688 de terrenos ($/m³ dic-2014), aparte de cmi_bcr';
