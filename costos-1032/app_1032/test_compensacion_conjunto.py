# -*- coding: utf-8 -*-
"""Compensación de la base sobre el conjunto (art. 2.1.2.1.5.2.1.1), ejecución acreditada del POIR de
la 688 (num. iii del art. 2.1.2.1.3.5.5; par. 2 del art. 2.1.2.1.3.5.12) y obras por fuera del POIR
(VIDIF_688, art. 2.1.2.1.3.5.6). Todo dentro de una transacción que se revierte."""
import io
import re
from datetime import date
from sqlalchemy import text
from starlette.testclient import TestClient
import config, main, db
import bcr_service as bcr

EID = 1
PW = config.SEED_PASSWORD
_fail = []


def check(c, d):
    print(("  OK  " if c else "FALLA ") + d)
    if not c:
        _fail.append(d)


print("== Unidad: prelación de la compensación ==")
pos = [{"va0": 100.0, "prr": 3}, {"va0": 50.0, "prr": 1}, {"va0": 80.0, "prr": 1}, {"va0": 30.0, "prr": None}]
rem = bcr.compensar(pos, 150.0)
# menor PRR primero (1); a igual PRR, mayor valor (80 antes que 50); luego PRR 3.
check([p["orden"] for p in pos] == [3, 2, 1, 4], f"orden de prelación (menor PRR, luego mayor valor): {[p['orden'] for p in pos]}")
check(pos[2]["va0d"] == 0 and pos[1]["va0d"] == 0 and abs(pos[0]["va0d"] - 80.0) < 1e-9 and rem == 0,
      "absorción: PRR 1 (80 y 50) desaparecen, PRR 3 queda en 80")
rem2 = bcr.compensar([{"va0": 10.0, "prr": 2}], 25.0)
check(abs(rem2 - 15.0) < 1e-9, "desborde: el remanente sin absorber se informa (15)")

print("== Unidad: PRR₀ = PR − TO al 30-jun-2026 ==")
check(bcr.prr_por_operacion(45, date(2020, 6, 5)) == 39.0, f"PR 45, operación 5-jun-2020 (TO 6,07) → PRR₀ 39 ({bcr.prr_por_operacion(45, date(2020, 6, 5))})")
check(bcr.prr_por_operacion(3, date(2016, 7, 1)) == 1.0, "mínimo 1")
check(bcr.prr_por_operacion(33, None) == 33.0, "sin operación: PR (vida útil) como referencia")

with db.engine_owner.connect() as cn:
    tx = cn.begin()
    try:
        cn.execute(text("DELETE FROM cmi_proyecto WHERE empresa_id=:e"), {"e": EID})
        cn.execute(text("DELETE FROM bcr_activo WHERE empresa_id=:e"), {"e": EID})
        for s in ("acueducto", "alcantarillado"):
            bcr.param_set(cn, EID, s, {"r688": 0.1228, "ipc_dic_2014": 80.0, "ipc_dic_2025": 100.0,
                                       "fecha_inicio_688": "2016-07-01", "ccp_2025": 1_000_000.0})
        cn.execute(text("INSERT INTO indice_ipc(anio,mes,indice) VALUES (2019,8,50.0) "
                        "ON CONFLICT DO NOTHING"))
        fa0 = 100.0 / 80.0
        t = bcr._t_anios(date(2016, 7, 1))
        cap = (1.1228 ** t) * fa0
        # BCR: dos activos positivos (PRR 1 y PRR 10) y un terreno; POIR: uno no ejecutado (negativo).
        rows = [("bcr", "B1", "Bocatoma", 0.0, 400.0, 1), ("bcr", "B2", "Red", 0.0, 1000.0, 10),
                ("bcr", "T1", "TERRENO planta", 0.0, 300.0, 45)]
        for tipo, idv, nom, cmi, via, prr in rows:
            cn.execute(text(
                "INSERT INTO cmi_proyecto(empresa_id,tipo,servicio,tramo,id_activo,nombre,cmi,prr,valor_via688) "
                "VALUES (:e,:t,'acueducto',1,:i,:n,:c,:p,:v)"),
                {"e": EID, "t": tipo, "i": idv, "n": nom, "c": cmi, "p": prr, "v": via})
        cn.execute(text(
            "INSERT INTO cmi_proyecto(empresa_id,tipo,servicio,tramo,id_activo,nombre,cmi,prr,vida_util,"
            "valor_via688,vp_cmi_q) VALUES (:e,'poir','acueducto',1,'P1','Tanque',0,45,45,0,250)"), {"e": EID})

        print("== Compensación sobre el conjunto (por defecto) ==")
        cn.execute(text("UPDATE empresa SET compensacion_poir688='conjunto' WHERE id=:e"), {"e": EID})
        c = bcr.compensacion_conjunto(cn, EID, 0.09)["acueducto"]
        neg = 250.0 * cap
        check(abs(c["descuento"] - neg) < 1e-6, f"el POIR no ejecutado entra con VA₀ = −VP·(1+r688)^t·fa₀ = {-neg:,.1f}")
        b1 = next(a for a in c["activos"] if a["id"] == "B1")
        b2 = next(a for a in c["activos"] if a["id"] == "B2")
        t1 = next(a for a in c["activos"] if a["id"] == "T1")
        check(b1["orden"] == 1 and abs(b1["descuento"] - min(b1["va0"], neg)) < 1e-6,
              "lo absorbe primero el activo de menor PRR₀ (Bocatoma, PRR 1)")
        check(t1["descuento"] == 0 and abs(t1["va0d"] - 300.0 * fa0) < 1e-6,
              "el terreno no absorbe y entra por valor × fa₀")
        bcr0_esp = 400 * cap + 1000 * cap + 300 * fa0 - neg
        check(abs(c["bcr0"] - bcr0_esp) < 1e-6, f"BCR₀ compensada = Σ positivos − negativos ({c['bcr0']:,.1f})")
        cak_esp = b1["va0d"] / 1 + b2["va0d"] / 10 + t1["va0d"] / 45
        check(abs(c["cak"] - cak_esp) < 1e-6 and abs(c["cmi"] - (c["cak"] + 0.09 * c["bcr0"]) / 1_000_000) < 1e-9,
              "CI = Σ VA₀c/PRR₀ + r·BCR₀ y CMI = CI/CCP")
        pool = bcr.cmi_bcr0_pool(cn, EID, 0.09)["acueducto"]
        check(abs(pool["cmi"] - c["cmi"]) < 1e-12, "cmi_bcr0_pool (Costo de referencia) usa la misma compensación")

        print("== Paso 6: el CMI_POIR queda con lo ejecutado y la BCR₀ se descuenta ==")
        bi = bcr.cmi_inicio(cn, EID, "bcr", 0.09)
        pi = bcr.cmi_inicio(cn, EID, "poir", 0.09)
        bc = bcr.cmi_base_componentes(bi, pi, {}, 0.09, bcr.compensacion_conjunto(cn, EID, 0.09))["acueducto"]
        comp = {x["key"]: x for x in bc["comps"]}
        check(abs(comp["poir"]["base"]) < 1e-9 and comp["poir"]["neg"] > 0, "CMI_POIR con ejecución 0: base 0, negativo informado")
        check(abs(comp["bcr"]["base"] - (b1["va0d"] + b2["va0d"])) < 1e-6, "la base del CMI_BCR ya está descontada")
        check(abs(bc["total_ref"] - c["cmi"]) < 1e-9, "Σ componentes del Paso 6 = CMI del conjunto")

        print("== Criterio alternativo: arrastrar al POIR futuro ==")
        cn.execute(text("UPDATE empresa SET compensacion_poir688='arrastrar' WHERE id=:e"), {"e": EID})
        ca = bcr.compensacion_conjunto(cn, EID, 0.09)["acueducto"]
        check(ca["descuento"] == 0 and abs(ca["arrastrado"] - neg) < 1e-6 and ca["bcr0"] > c["bcr0"],
              "con «arrastrar» la BCR₀ no se descuenta y el negativo se informa como arrastrado")
        cn.execute(text("UPDATE empresa SET compensacion_poir688='conjunto' WHERE id=:e"), {"e": EID})

        print("== Obras por fuera del POIR (VIDIF_688) ==")
        csv = ("id_obra,servicio,contrato,descripcion,tipo_activo,pr,fecha_operacion,costo,en_operacion,contribuyo_metas\n"
               "V1,acueducto,C1,Bocatoma nueva,Captación,40,2019-08-15,200,SI,SI\n"
               "V2,acueducto,C2,Tanque,Almacenamiento,40,2019-08-15,100,SI,POR CONFIRMAR\n"
               "V3,acueducto,C3,Red,Distribución,40,2026-09-01,100,SI,SI\n")
        ok, err = bcr.vidif_cargar(cn, EID, csv, None)
        check(ok == 3 and not err, f"plantilla VIDIF cargada ({ok}, {err})")
        v = bcr.vidif_calculo(cn, EID)["acueducto"]
        o1 = next(o for o in v["obras"] if o["id"] == "V1")
        check(o1["incluida"] and abs(o1["va0"] - 200 * 97.0 / 50.0) < 1e-9,
              f"VA₀ = costo × IPC dic-2025 / IPC del mes de operación ({o1['va0']:,.2f})")
        check(o1["prr"] == bcr.prr_por_operacion(40, date(2019, 8, 15)), f"PRR₀ = PR − TO ({o1['prr']})")
        check(v["n"] == 1, "excluidas: «POR CONFIRMAR» (por parámetro) y la que entró después del 30-jun-2026")
        cn.execute(text("UPDATE empresa SET vidif_incluir_por_confirmar=true WHERE id=:e"), {"e": EID})
        check(bcr.vidif_calculo(cn, EID)["acueducto"]["n"] == 2, "con el parámetro, entra la «POR CONFIRMAR»")
        c2 = bcr.compensacion_conjunto(cn, EID, 0.09)["acueducto"]
        check(c2["por_origen"].get("vidif", {}).get("n") == 2 and c2["bcr0"] > c["bcr0"],
              "las obras VIDIF entran a la compensación del conjunto")

        print("== Registro de ejecución: VIA688 desde la entrada en operación ==")
        cn.execute(text("DELETE FROM poir_ejec_registro WHERE empresa_id=:e"), {"e": EID})
        cn.execute(text(
            "INSERT INTO poir_ejec_registro(empresa_id,id_activo,servicio,anio_tarifario,valor_ejecutado,"
            "fecha_operacion,vida_util) VALUES (:e,'P9','acueducto',4,1000,'2020-06-05',45)"), {"e": EID})
        bcr.poir_registro_computar(cn, EID)
        r = cn.execute(text("SELECT valor_via688, prr FROM cmi_proyecto WHERE empresa_id=:e AND tipo='poir' "
                            "AND id_activo='P9'"), {"e": EID}).mappings().first()
        years = (date(2020, 6, 5) - date(2016, 7, 1)).days / 365.0
        check(r and abs(r["valor_via688"] - 1000 / (1.1228 ** years)) < 1e-6,
              f"VIA688 = ejecutado / (1+r688)^(años desde 1-jul-2016) ({r['valor_via688'] if r else None})")
        check(r and r["prr"] == 39, f"PRR₀ = PR − TO = 39 ({r['prr'] if r else None})")

        print("== Las secciones renderizan ==")
    finally:
        tx.rollback()

c = TestClient(main.app)
m = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/login").text)
c.post("/login", data={"email": "mgomeza78@gmail.com", "password": PW, "csrf": m.group(1) if m else ""},
       follow_redirects=False)
for sec in ("vidif", "compensacion", "base", "poir_ejec"):
    rr = c.get(f"/empresa/{EID}/inversiones?sec={sec}")
    check(rr.status_code == 200, f"sec={sec} responde 200")
check("Obras por fuera del POIR" in c.get(f"/empresa/{EID}/inversiones?sec=vidif").text, "menú y sección VIDIF visibles")
check(c.get(f"/empresa/{EID}/plantilla/vidif").status_code == 200, "plantilla VIDIF descargable")

print("\n" + ("TODAS LAS PRUEBAS DE COMPENSACIÓN PASARON" if not _fail else f"FALLARON {len(_fail)}: {_fail}"))
