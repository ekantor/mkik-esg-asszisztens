from poc.company import PROFILE_FIELDS


def contribution(code, *values, unit, place="oldal:1", quote=None, start=None, end=None, heat=None):
    return dict(kod=code, forrasertekek=list(values), egyseg=unit, forrashely=place,
                idezet=quote or " ".join(values), idoszak_kezdete=start, idoszak_vege=end,
                hoertek_mj_m3=heat)


def extraction(*items, **fields):
    result = dict(ceg="02", ceg_forrashely="dokumentum", bizonylatszam=None, helyesbiti=None,
                  profil=dict.fromkeys(PROFILE_FIELDS),
                  arbevetel=dict(ertek=None, egyseg=None, forrashely=None, idezet=None),
                  dolgozok=[], mezok=list(items), anomaliak=[], ellenorizendo=[],
                  tankolo_rendszamok=[], ev_vegi_flotta=None,
                  villanymero=dict.fromkeys(("azonosito", "idoszak_kezdete", "idoszak_vege",
                                             "nyito_kwh", "zaro_kwh")),
                  szkennelt_tankolasok=[])
    return dict(result, **fields)
