#!/usr/bin/env python3
"""Agente BMX-Race – risultati BMX Racing (UCI DataRide) -> Notion (scheda 71)

Versione 0.1 (08/12/2026)
-------------------------
Legge da UCI DataRide (dataride.uci.ch, BMX Racing = disciplina 1) la CLASSIFICA FINALE
delle gare principali e la scrive nel database Notion «🚲 Agente BMX-Race»:
UNA RIGA PER CORRIDORE E PER GARA (decisioni di Gualtiero dell'08/12/2026, scheda 71 §2).

Gare lette (classe UCI «ClassCode» della gara):
    CDM  Coppa del Mondo           -> Livello «Coppa del Mondo»
    CM   Campionati del Mondo      -> «Campionati del Mondo» (i «Challenge & Masters» non hanno Elite)
    CC   Campionati continentali   -> «Campionati continentali» (Europei, Americani, Asiatici, Africani, Oceania)
    JR   Giochi multisport         -> «Giochi multisport» (Giochi asiatici, SEA Games, Bolivariani…)
    JO   Giochi Olimpici           -> «Giochi Olimpici»
Categorie: solo Men Elite e Women Elite. Dal 1/1/2025 (DATA_INIZIO).

Regole:
- scrive SOLO righe nuove: non modifica e non cancella mai (regola 10 del README);
- l'«ID univoco» NON dipende dai codici interni di DataRide (che potrebbero cambiare, come è
  successo con il taekwondo, scheda 61 §11): DR|<CompetitionId>|<Gender>|<NOME senza accenti>|<data di nascita>;
- legge le righe già in Notion a blocchi (Livello × Gender) per il limite delle 10.000 righe (regola 11).

Variabili (Secrets del repository): NOTION_TOKEN, NOTION_DATABASE_ID.
Variabili del workflow: DRY_RUN ("true" = prova, non scrive), DATA_INIZIO (AAAA-MM-GG),
SOLO_GARA (facoltativo: testo contenuto nel nome della gara oppure il suo CompetitionId).
Risultati del lancio: rapporto_bmx.txt e prova_bmx.csv (punto e virgola, si apre con Excel).
"""

import csv
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

# ====================================================================== IMPOSTAZIONI
VERSIONE = "0.1"
CARTELLA = Path(".")
BASE = "https://dataride.uci.ch"
PAUSA = 1.0                 # secondi tra una richiesta e l'altra a DataRide (cortesia)
PAUSA_NOTION = 0.35         # secondi tra una scrittura e l'altra su Notion
TEMPO_MAX_MINUTI = float(os.getenv("TEMPO_MAX_MINUTI", "").strip() or 330)

NOTION_TOKEN = os.getenv("NOTION_TOKEN", "").strip()
_grezzo = os.getenv("NOTION_DATABASE_ID", "").strip().replace("-", "")
_trovato = re.search(r"[0-9a-fA-F]{32}", _grezzo)
DATABASE_ID = _trovato.group(0) if _trovato else _grezzo
DRY_RUN = os.getenv("DRY_RUN", "true").strip().lower() != "false"
DATA_INIZIO = (os.getenv("DATA_INIZIO", "") or "2025-01-01").strip()
# Nel campo va scritto solo il valore; tolgo comunque «solo_gara =», «SOLO_GARA:» e le virgolette
# (errore già capitato con taekwondo e shooting, README §5)
SOLO_GARA = re.sub(r"^\s*solo_gara\s*[:=]\s*", "", os.getenv("SOLO_GARA", ""), flags=re.I).strip().strip("'\"").strip()

# Classi UCI tenute e il «Livello» scritto in Notion
LIVELLI = {
    "JO": "Giochi Olimpici",
    "CM": "Campionati del Mondo",
    "CDM": "Coppa del Mondo",
    "CC": "Campionati continentali",
    "JR": "Giochi multisport",
}
# Categorie DataRide tenute -> valore di «Gender» in Notion
CATEGORIE = {"Men Elite": "Men", "Women Elite": "Women"}
# Stati di chi non è classificato (campo «Irm» di DataRide)
STATI_NOTI = {"DNF", "DNS", "DSQ", "REL"}

# Nomi ESATTI delle colonne del database (scheda 71 §7 e 01_schema_notion.md)
COLONNE = {
    "titolo": "Riga", "corridore": "Corridore", "noc": "NOC", "nascita": "Data di nascita",
    "gender": "Gender", "posizione": "Posizione", "stato": "Stato", "tempo": "Tempo",
    "risultato": "Risultato sito", "punti": "Punti UCI", "partenti": "Partenti",
    "torneo": "Torneo", "livello": "Livello", "data": "Data", "fonte": "Fonte", "uid": "ID univoco",
}

INTESTAZIONI = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept-Language": "en-GB,en;q=0.9",
}
NOTION_HEADERS = {
    "Authorization": f"Bearer {NOTION_TOKEN}",
    "Notion-Version": "2022-06-28",          # stessa versione degli altri agenti dei risultati
    "Content-Type": "application/json",
}

INIZIO_LANCIO = time.time()
righe_rapporto = []
sessione = requests.Session()
sessione.headers.update(INTESTAZIONI)
richieste_fatte = 0
errori_sito = []


# ====================================================================== PICCOLI AIUTI
def log(testo=""):
    """Stampa nel log di GitHub e conserva la riga per il rapporto."""
    print(testo, flush=True)
    righe_rapporto.append(str(testo))


def minuti():
    return (time.time() - INIZIO_LANCIO) / 60


def data_dataride(testo):
    """'/Date(1793487600000)/' -> 'AAAA-MM-GG'.
    DataRide scrive la mezzanotte europea: letta in UTC sarebbe il giorno prima,
    quindi aggiungo 12 ore prima di convertire (scheda 71, anomalia B7)."""
    m = re.search(r"-?\d+", testo or "")
    if not m:
        return ""
    secondi = int(m.group()) / 1000 + 12 * 3600
    try:
        return datetime.fromtimestamp(secondi, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def senza_accenti(testo):
    """'BUTTI Cédric' -> 'BUTTI CEDRIC' (serve all'ID univoco: lo stesso nome scritto
    con o senza accenti deve dare lo stesso codice, scheda 71 anomalia B4)."""
    t = unicodedata.normalize("NFKD", testo or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().upper()


def estrai_tempo(valore):
    """Il campo ResultValue arriva in 5 modi (scheda 71, anomalia B8): '31.105', '1st, 31.697',
    '1st', '1', ''. Tengo solo un vero tempo: numero con 3 decimali, oppure m:ss.ddd."""
    m = re.search(r"\b(\d{1,2}:\d{2}\.\d{2,3}|\d{2,3}\.\d{3})\b", valore or "")
    return m.group(1) if m else ""


def nome_torneo(nome, anno, paese):
    """Nome della gara per il select «Torneo»: senza virgole (non ammesse nei select),
    con l'anno se il nome non lo contiene (le tappe di Coppa hanno lo stesso nome ogni anno)
    e con il paese, es. «UCI BMX Racing World Cup - Round 10 2026 (USA)»."""
    n = re.sub(r"\s+", " ", (nome or "").replace(",", " ")).strip()
    if not re.search(r"\b(19|20)\d{2}\b", n):
        n = f"{n} {anno}"
    if paese:
        n = f"{n} ({paese})"
    return n[:100]


# ====================================================================== DATARIDE
def chiama(metodo, percorso, dati=None):
    """Una chiamata a DataRide con 3 tentativi. Restituisce il JSON (oppure None)."""
    global richieste_fatte
    url = BASE + percorso
    errore = ""
    for tentativo in range(1, 4):
        try:
            r = sessione.request(metodo, url, data=dati, timeout=60)
            richieste_fatte += 1
            time.sleep(PAUSA)
            if r.status_code == 200:
                try:
                    return r.json()
                except ValueError:
                    errore = "risposta non JSON"
            else:
                errore = f"HTTP {r.status_code}"
                if r.status_code in (401, 403):
                    break
        except requests.RequestException as e:
            errore = f"{type(e).__name__}: {e}"
        time.sleep(3 * tentativo)
    errori_sito.append(f"{percorso} {dati or ''}: {errore}")
    return None


def lista(dati):
    """DataRide risponde a volte {'data': [...]} e a volte direttamente [...]."""
    if isinstance(dati, dict):
        return dati.get("data") or []
    return dati or []


def prepara_sessione():
    """Apre la pagina dei risultati (per i cookie, come un browser) e imposta le intestazioni
    delle chiamate interne. Se DataRide non risponde, il lancio si ferma."""
    try:
        r = sessione.get(f"{BASE}/iframe/results/1", timeout=60)
    except requests.RequestException as e:
        sys.exit(f"ERRORE: DataRide non raggiungibile ({e}).")
    if r.status_code != 200:
        sys.exit(f"ERRORE: DataRide ha risposto {r.status_code} alla pagina iniziale.")
    sessione.headers.update({
        "X-Requested-With": "XMLHttpRequest",
        "Origin": BASE,
        "Referer": f"{BASE}/iframe/results/1",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    })


def elenco_gare():
    """Gare principali (classi di LIVELLI) dal DATA_INIZIO a oggi, ordinate per data."""
    stagioni = chiama("GET", "/iframe/GetRestrictedResultsDisciplineSeasons/?disciplineId=1") or []
    id_stagione = {s.get("Year"): s.get("Id") for s in stagioni if s.get("Year")}
    anno_inizio, oggi = int(DATA_INIZIO[:4]), date.today()
    gare = []
    for anno in range(anno_inizio, oggi.year + 1):
        if anno not in id_stagione:
            log(f"  ! Stagione {anno} non trovata su DataRide")
            continue
        modulo = {
            "disciplineId": "1", "take": "1000", "skip": "0", "page": "1", "pageSize": "1000",
            "sort[0][field]": "StartDate", "sort[0][dir]": "desc",
            "filter[filters][0][field]": "RaceTypeId", "filter[filters][0][value]": "0",
            "filter[filters][1][field]": "CategoryId", "filter[filters][1][value]": "0",
            "filter[filters][2][field]": "SeasonId", "filter[filters][2][value]": str(id_stagione[anno]),
        }
        tutte = lista(chiama("POST", "/iframe/Competitions/", modulo))
        log(f"  {anno}: {len(tutte)} gare BMX nell'elenco di DataRide")
        for g in tutte:
            if g.get("ClassCode") not in LIVELLI:
                continue
            inizio, fine = data_dataride(g.get("StartDate")), data_dataride(g.get("EndDate"))
            fine = fine or inizio
            if not fine or fine < DATA_INIZIO or inizio > oggi.isoformat():
                continue           # prima del DATA_INIZIO oppure non ancora disputata
            if SOLO_GARA and SOLO_GARA.lower() not in (g.get("CompetitionName") or "").lower() \
                    and SOLO_GARA != str(g.get("CompetitionId")):
                continue
            g["_inizio"], g["_fine"], g["_anno"] = inizio, fine, anno
            gare.append(g)
    gare.sort(key=lambda x: (x["_fine"], x["CompetitionId"]))
    return gare


def leggi_gara(g):
    """Tutte le righe (Men Elite e Women Elite) della classifica finale di una gara."""
    cid = g["CompetitionId"]
    torneo = nome_torneo(g.get("CompetitionName"), g["_anno"], g.get("CountryIsoCode3"))
    livello = LIVELLI[g["ClassCode"]]
    prove = lista(chiama("POST", "/iframe/Races/", {
        "disciplineId": "1", "competitionId": str(cid),
        "take": "100", "skip": "0", "page": "1", "pageSize": "100"}))
    righe, note = [], []
    for p in prove:
        gender = CATEGORIE.get((p.get("CategoryCode") or "").strip())
        if not gender:
            continue
        classifiche = lista(chiama("POST", "/iframe/Events/", {"disciplineId": "1", "raceId": str(p["Id"])}))
        if not classifiche:
            note.append(f"{p.get('CategoryCode')}: nessuna classifica")
            continue
        # di norma c'è una sola classifica, «General Classification»: se ce ne fossero di più, prendo quella
        scelta_ = next((c for c in classifiche if "general" in (c.get("EventName") or c.get("Name") or "").lower()),
                       classifiche[0])
        eid = scelta_.get("EventId") or scelta_.get("Id")
        if len(classifiche) > 1:
            note.append(f"{p.get('CategoryCode')}: {len(classifiche)} classifiche, letta {eid}")
        # risultati, a pagine da 500 (una classifica BMX ha di solito meno di 100 corridori)
        risultati, salto = [], 0
        while True:
            dati = chiama("POST", "/iframe/Results/", {
                "disciplineId": "1", "eventId": str(eid),
                "take": "500", "skip": str(salto), "page": str(salto // 500 + 1), "pageSize": "500"})
            blocco = lista(dati)
            risultati.extend(blocco)
            totale = dati.get("total") if isinstance(dati, dict) else None
            salto += 500
            if len(blocco) < 500 or (totale is not None and len(risultati) >= totale):
                break
        fonte = f"{BASE}/iframe/EventResults/{eid}?competitionId={cid}&disciplineId=1"
        for x in risultati:
            nome = re.sub(r"\s+", " ", (x.get("DisplayName") or x.get("IndividualDisplayName") or "")).strip()
            if not nome:
                continue
            noc = (x.get("NationName") or x.get("IndividualCountryName") or "").strip()
            nascita = data_dataride(x.get("BirthDate"))
            irm = (x.get("Irm") or "").strip().upper()
            rank = str(x.get("Rank") or "").strip()
            posizione = int(rank) if rank.isdigit() and not irm else None
            valore = str(x.get("ResultValue") or "").strip()
            punti = x.get("PointPcR")
            righe.append({
                "Riga": f"{nome} · {torneo}",
                "Corridore": nome, "NOC": noc, "Data di nascita": nascita,
                "Gender": gender, "Posizione": posizione, "Stato": irm,
                "Tempo": estrai_tempo(valore), "Risultato sito": valore,
                "Punti UCI": float(punti) if isinstance(punti, (int, float)) else None,
                "Partenti": len(risultati),
                "Torneo": torneo, "Livello": livello, "Data": g["_fine"], "Fonte": fonte,
                # ID univoco: NON va mai cambiato (creerebbe doppioni)
                "ID univoco": f"DR|{cid}|{gender}|{senza_accenti(nome)}|{nascita or noc}",
            })
    return righe, note


# ====================================================================== NOTION
def notion(metodo, percorso, **kwargs):
    """Chiamata all'API di Notion; riprova se Notion è occupato (429) o in errore (5xx)."""
    r = None
    for tentativo in range(5):
        r = requests.request(metodo, "https://api.notion.com/v1" + percorso,
                             headers=NOTION_HEADERS, timeout=60, **kwargs)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", 2)) + tentativo)
            continue
        break
    if r.status_code == 404:
        raise RuntimeError("Notion non trova il database: aprilo, ••• → Connessioni, "
                           "aggiungi la connessione «Agente Squash».")
    if not r.ok:
        raise RuntimeError(f"Notion ha risposto {r.status_code}: {r.text[:400]}")
    return r.json()


def controlla_colonne():
    """Si ferma se nel database manca una colonna con il nome esatto della scheda 71."""
    props = notion("GET", f"/databases/{DATABASE_ID}")["properties"]
    mancanti = [c for c in COLONNE.values() if c not in props]
    if mancanti:
        sys.exit("ERRORE: nel database non trovo le colonne: " + ", ".join(mancanti)
                 + ". Colonne presenti: " + ", ".join(props))


LIMITE_NOTION = 10000   # una ricerca dell'API restituisce al massimo 10.000 righe (regola 11 del README)


def id_gia_in_notion():
    """Tutti gli «ID univoco» già scritti. Lettura divisa per Livello × Gender (10 ricerche),
    più una per le righe senza Livello: nessuna arriva vicino al limite delle 10.000 righe."""
    gia = set()
    filtri = []
    for livello in LIVELLI.values():
        for gender in CATEGORIE.values():
            filtri.append({"and": [{"property": COLONNE["livello"], "select": {"equals": livello}},
                                   {"property": COLONNE["gender"], "select": {"equals": gender}}]})
    filtri.append({"property": COLONNE["livello"], "select": {"is_empty": True}})
    for filtro in filtri:
        n, cursore = 0, None
        while True:
            corpo = {"page_size": 100, "filter": filtro}
            if cursore:
                corpo["start_cursor"] = cursore
            dati = notion("POST", f"/databases/{DATABASE_ID}/query", json=corpo)
            for pagina in dati["results"]:
                parti = (pagina["properties"].get(COLONNE["uid"]) or {}).get("rich_text") or []
                uid = "".join(x.get("plain_text", "") for x in parti)
                if uid:
                    gia.add(uid)
                n += 1
            if not dati.get("has_more"):
                break
            cursore = dati["next_cursor"]
        if n >= LIMITE_NOTION:
            sys.exit(f"ERRORE: una lettura ha {n} righe, il limite di Notion. Va divisa ancora.")
    return gia


def testo(v):
    return {"rich_text": [{"text": {"content": str(v)[:2000]}}] if v else []}


def scelta(v):
    return {"select": {"name": str(v).replace(",", " ")[:100]} if v else None}


def numero(v):
    return {"number": v if v is not None else None}


def giorno(v):
    return {"date": {"start": v} if v else None}


def crea_riga(r):
    """Scrive una riga nuova (non modifica e non cancella mai righe esistenti)."""
    props = {
        COLONNE["titolo"]: {"title": [{"text": {"content": r["Riga"][:2000]}}]},
        COLONNE["corridore"]: testo(r["Corridore"]), COLONNE["noc"]: testo(r["NOC"]),
        COLONNE["nascita"]: giorno(r["Data di nascita"]), COLONNE["gender"]: scelta(r["Gender"]),
        COLONNE["posizione"]: numero(r["Posizione"]), COLONNE["stato"]: scelta(r["Stato"]),
        COLONNE["tempo"]: testo(r["Tempo"]), COLONNE["risultato"]: testo(r["Risultato sito"]),
        COLONNE["punti"]: numero(r["Punti UCI"]), COLONNE["partenti"]: numero(r["Partenti"]),
        COLONNE["torneo"]: scelta(r["Torneo"]), COLONNE["livello"]: scelta(r["Livello"]),
        COLONNE["data"]: giorno(r["Data"]), COLONNE["fonte"]: {"url": r["Fonte"] or None},
        COLONNE["uid"]: testo(r["ID univoco"]),
    }
    notion("POST", "/pages", json={"parent": {"database_id": DATABASE_ID}, "properties": props})


# ====================================================================== GIRO COMPLETO
COLONNE_CSV = ["ID univoco", "Torneo", "Livello", "Data", "Gender", "Posizione", "Stato", "Corridore",
               "NOC", "Data di nascita", "Tempo", "Risultato sito", "Punti UCI", "Partenti", "Fonte", "Esito"]


def main():
    log(f"Agente BMX-Race {VERSIONE} · {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC · "
        f"{'PROVA (non scrive su Notion)' if DRY_RUN else 'LANCIO VERO'} · dal {DATA_INIZIO}"
        + (f" · solo gara «{SOLO_GARA}»" if SOLO_GARA else ""))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", DATA_INIZIO):
        sys.exit(f"ERRORE: DATA_INIZIO deve essere AAAA-MM-GG (ho ricevuto «{DATA_INIZIO}»).")

    # 1. Notion: controllo colonne e lettura degli ID già scritti
    gia = set()
    if not DRY_RUN:
        if not NOTION_TOKEN or not DATABASE_ID:
            sys.exit("ERRORE: mancano NOTION_TOKEN o NOTION_DATABASE_ID (Secrets del repository).")
    if NOTION_TOKEN and DATABASE_ID:
        controlla_colonne()
        gia = id_gia_in_notion()
        log(f"Righe già in Notion: {len(gia):,}")
    else:
        log("Notion non letto (prova senza Secrets): tutte le righe risultano nuove.")

    # 2. DataRide: elenco delle gare
    prepara_sessione()
    gare = elenco_gare()
    log(f"Gare principali da leggere: {len(gare)}\n")
    if not gare:
        log("Nessuna gara scelta: controlla DATA_INIZIO e SOLO_GARA.")

    # 3. Lettura delle classifiche e scrittura delle righe nuove
    tutte, visti = [], Counter()
    per_livello, scritte, errori_notion, fermato = Counter(), 0, 0, False
    for g in gare:
        if minuti() > TEMPO_MAX_MINUTI:
            log(f"\n⏱ Limite di {TEMPO_MAX_MINUTI:.0f} minuti: mi fermo, il prossimo lancio riprende da qui.")
            fermato = True
            break
        righe, note = leggi_gara(g)
        nuove = 0
        for r in righe:
            visti[r["ID univoco"]] += 1
            if visti[r["ID univoco"]] > 1:
                r["Esito"] = "ripetuta nel lancio (non scritta)"
            elif r["ID univoco"] in gia:
                r["Esito"] = "già in Notion"
            else:
                r["Esito"] = "nuova"
                nuove += 1
                if not DRY_RUN:
                    try:
                        crea_riga(r)
                        scritte += 1
                        r["Esito"] = "scritta"
                        time.sleep(PAUSA_NOTION)
                    except RuntimeError as e:
                        errori_notion += 1
                        r["Esito"] = f"ERRORE: {e}"[:200]
                        log(f"      Errore Notion: {e}")
            per_livello[r["Livello"]] += 1
        tutte.extend(righe)
        uomini = [r for r in righe if r["Gender"] == "Men"]
        donne = [r for r in righe if r["Gender"] == "Women"]
        vince = lambda lst: next((r["Corridore"] for r in lst if r["Posizione"] == 1), "—")
        log(f"· {g['_fine']} {righe[0]['Torneo'] if righe else g.get('CompetitionName')} [{g['ClassCode']}] "
            f"· uomini {len(uomini)} (1° {vince(uomini)}) · donne {len(donne)} (1ª {vince(donne)}) · nuove {nuove}")
        for n in note:
            log(f"    nota: {n}")
        if not righe:
            log("    (nessuna classifica Elite: gara senza Elite oppure non ancora pubblicata)")

    # 4. Rapporto
    with open(CARTELLA / "prova_bmx.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE_CSV, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)
    ripetuti = sum(1 for v in visti.values() if v > 1)
    stati = Counter(r["Stato"] for r in tutte if r["Stato"])
    stati_nuovi = sorted(s for s in stati if s not in STATI_NOTI)
    log("\n" + "=" * 70)
    log(f"Gare lette: {len(gare)} · righe: {len(tutte):,} · nuove: {sum(1 for r in tutte if r['Esito'] in ('nuova', 'scritta')):,}"
        f" · scritte: {scritte:,} · errori Notion: {errori_notion}")
    log("Per livello: " + " · ".join(f"{k} {v:,}" for k, v in per_livello.most_common()))
    log(f"Uomini {sum(1 for r in tutte if r['Gender'] == 'Men'):,} · donne {sum(1 for r in tutte if r['Gender'] == 'Women'):,}")
    log("Stati dei non classificati: " + (" · ".join(f"{k} {v}" for k, v in stati.most_common()) or "nessuno"))
    if stati_nuovi:
        log(f"  ⚠ stati mai visti prima: {', '.join(stati_nuovi)} (Notion crea l'opzione da solo)")
    log(f"Righe con un tempo: {sum(1 for r in tutte if r['Tempo']):,} · senza data di nascita: "
        f"{sum(1 for r in tutte if not r['Data di nascita'])}")
    log(f"ID univoci ripetuti nel lancio: {ripetuti} (deve essere 0)")
    italiani = [r for r in tutte if r["NOC"] == "ITA"]
    log(f"Italiani: {len(italiani)} righe · migliori piazzamenti:")
    for r in sorted(italiani, key=lambda x: (x["Posizione"] or 999, x["Data"]))[:10]:
        log(f"  {r['Posizione'] or r['Stato']} · {r['Corridore']} · {r['Torneo']}")
    log(f"Richieste a DataRide: {richieste_fatte} · errori del sito: {len(errori_sito)}")
    for e in errori_sito[:20]:
        log(f"  ✗ {e}")
    log(f"Durata: {minuti():.1f} minuti" + (" (fermato per il limite di tempo)" if fermato else ""))
    with open(CARTELLA / "rapporto_bmx.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(righe_rapporto) + "\n")
    if errori_notion or (errori_sito and not tutte):
        sys.exit(1)       # lancio «rosso» su GitHub: c'è qualcosa da guardare nel rapporto


if __name__ == "__main__":
    main()
