"""Sonda BMX Racing · versione 0.1 (08/12/2026) · Progetto LA28

SCOPO
    Prova di sola LETTURA, da lanciare su GitHub Actions, per capire se le tre
    fonti dei risultati BMX Racing rispondono ai server di GitHub:
      1. UCI DataRide (dataride.uci.ch)      -> classifiche finali di TUTTE le gare UCI
                                               (Coppa del Mondo, Mondiali, Europei, ...)
      2. Tissot Timing (prod.server.tissottiming.com) -> Mondiali, batteria per batteria,
                                               con il codice UCI del corridore
      3. ChronoRace (prod.chronorace.be)     -> Coppa del Mondo: indice JSON + file PDF/XLS
    Non usa segreti e NON scrive in Notion.

RISULTATO
    - rapporto_sonda.txt : il verdetto per ogni fonte e i numeri trovati
    - pagine/            : alcune risposte JSON salvate, per controllarle con calma

VARIABILI (facoltative, dal workflow)
    ANNI   anni da controllare, separati da virgola (predefinito "2025,2026")
"""

import json
import os
import re
import time
from datetime import datetime, timezone

import requests

# ---------------------------------------------------------------------------
# Impostazioni generali
# ---------------------------------------------------------------------------
ANNI = [int(a) for a in re.findall(r"\d{4}", os.environ.get("ANNI", "2025,2026"))] or [2025, 2026]
PAUSA = 1.0                      # secondi di attesa tra una richiesta e l'altra (cortesia)
CARTELLA_PAGINE = "pagine"
FILE_RAPPORTO = "rapporto_sonda.txt"

# Intestazioni "da browser": molti siti rispondono male a chi non si presenta
INTESTAZIONI = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept-Language": "en-GB,en;q=0.9",
}

# Classi UCI delle gare che ci interessano (DataRide, campo ClassCode)
#   CM = Campionati del Mondo · CDM = Coppa del Mondo · CC = Campionati continentali
#   JR = Giochi multisport (Giochi asiatici, panamericani...) · JO = Giochi Olimpici
CLASSI_PRINCIPALI = {"CM", "CDM", "CC", "JO", "JR"}

righe_rapporto = []              # qui si accumula il testo del rapporto


def scrivi(testo=""):
    """Stampa una riga nel log di GitHub e la aggiunge al rapporto."""
    print(testo, flush=True)
    righe_rapporto.append(testo)


def salva_json(nome_file, dati):
    """Salva una risposta JSON nella cartella pagine/ (per i controlli a mano)."""
    os.makedirs(CARTELLA_PAGINE, exist_ok=True)
    with open(os.path.join(CARTELLA_PAGINE, nome_file), "w", encoding="utf-8") as f:
        json.dump(dati, f, ensure_ascii=False, indent=1)


def data_dataride(testo):
    """Trasforma una data DataRide '/Date(1793487600000)/' in 'AAAA-MM-GG'."""
    m = re.search(r"-?\d+", testo or "")
    if not m:
        return ""
    # DataRide scrive la mezzanotte dell'ora europea: letta in UTC sarebbe il giorno prima,
    # quindi aggiungo 12 ore prima di convertire (es. Sarasota R10 = 01/11/2026, non 31/10)
    secondi = int(m.group()) / 1000 + 12 * 3600
    return datetime.fromtimestamp(secondi, tz=timezone.utc).strftime("%Y-%m-%d")


def richiesta(sessione, metodo, url, **kwargs):
    """Fa una richiesta con 3 tentativi. Restituisce (risposta, errore)."""
    ultimo_errore = ""
    for tentativo in range(1, 4):
        try:
            r = sessione.request(metodo, url, timeout=40, **kwargs)
            time.sleep(PAUSA)
            if r.status_code == 200:
                return r, ""
            ultimo_errore = f"HTTP {r.status_code}"
            # 403/401: il sito ci blocca, inutile insistere
            if r.status_code in (401, 403):
                break
        except requests.RequestException as e:
            ultimo_errore = f"{type(e).__name__}: {e}"
        time.sleep(3 * tentativo)
    return None, ultimo_errore


def leggi_json(risposta):
    """Legge il JSON di una risposta; se non è JSON restituisce None."""
    try:
        return risposta.json()
    except ValueError:
        return None


def lista_da(dati):
    """DataRide a volte risponde {'data': [...]} e a volte direttamente [...]."""
    if isinstance(dati, dict):
        return dati.get("data") or []
    return dati or []


# ---------------------------------------------------------------------------
# 1. UCI DataRide
# ---------------------------------------------------------------------------
def sonda_dataride():
    scrivi("=" * 70)
    scrivi("1. UCI DataRide (dataride.uci.ch) · BMX Racing = disciplina 1")
    scrivi("=" * 70)
    base = "https://dataride.uci.ch"
    s = requests.Session()
    s.headers.update(INTESTAZIONI)

    # 1a. Pagina iniziale: serve solo per ricevere i cookie, come farebbe un browser
    r, err = richiesta(s, "GET", f"{base}/iframe/results/1")
    if not r:
        scrivi(f"  ✗ Pagina iniziale NON raggiungibile: {err}")
        scrivi("  VERDETTO DataRide: BLOCCATO (servirà un'altra strada)")
        return {"esito": "bloccato"}
    scrivi(f"  ✓ Pagina iniziale: {len(r.text):,} caratteri")

    # Da qui in poi le chiamate sono quelle "interne" della pagina (risposte JSON)
    s.headers.update({
        "X-Requested-With": "XMLHttpRequest",
        "Origin": base,
        "Referer": f"{base}/iframe/results/1",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    })

    # 1b. Stagioni (per sapere l'Id della stagione di ogni anno)
    r, err = richiesta(s, "GET", f"{base}/iframe/GetRestrictedResultsDisciplineSeasons/?disciplineId=1")
    stagioni = leggi_json(r) if r else None
    if not stagioni:
        scrivi(f"  ✗ Elenco delle stagioni non letto: {err or 'risposta non JSON'}")
        scrivi("  VERDETTO DataRide: BLOCCATO o cambiato")
        return {"esito": "bloccato"}
    id_stagione = {st["Year"]: st["Id"] for st in stagioni if "Year" in st}
    scrivi(f"  ✓ Stagioni: {', '.join(f'{a} (Id {id_stagione[a]})' for a in ANNI if a in id_stagione)}")

    totali = {"gare": 0, "classifiche": 0, "righe": 0}
    esempi_salvati = 0
    for anno in ANNI:
        if anno not in id_stagione:
            scrivi(f"  ! Stagione {anno} non trovata")
            continue
        # 1c. Elenco delle gare dell'anno (stesso modulo inviato dalla pagina)
        modulo = {
            "disciplineId": "1", "take": "500", "skip": "0", "page": "1", "pageSize": "500",
            "sort[0][field]": "StartDate", "sort[0][dir]": "desc",
            "filter[filters][0][field]": "RaceTypeId", "filter[filters][0][value]": "0",
            "filter[filters][1][field]": "CategoryId", "filter[filters][1][value]": "0",
            "filter[filters][2][field]": "SeasonId", "filter[filters][2][value]": str(id_stagione[anno]),
        }
        r, err = richiesta(s, "POST", f"{base}/iframe/Competitions/", data=modulo)
        gare = lista_da(leggi_json(r)) if r else []
        if not gare:
            scrivi(f"  ✗ {anno}: elenco delle gare vuoto o non letto ({err})")
            continue
        conteggio_classi = {}
        for g in gare:
            conteggio_classi[g.get("ClassCode")] = conteggio_classi.get(g.get("ClassCode"), 0) + 1
        scrivi(f"\n  {anno}: {len(gare)} gare nell'elenco · per classe: "
               + ", ".join(f"{k} {v}" for k, v in sorted(conteggio_classi.items(), key=lambda x: str(x[0]))))
        principali = [g for g in gare if g.get("ClassCode") in CLASSI_PRINCIPALI]
        scrivi(f"  {anno}: {len(principali)} gare principali (classi {', '.join(sorted(CLASSI_PRINCIPALI))})")

        # 1d. Per ogni gara principale: prove (Races) -> classifiche (Events) -> risultati
        for g in sorted(principali, key=lambda x: data_dataride(x.get("StartDate"))):
            cid = g["CompetitionId"]
            totali["gare"] += 1
            r, err = richiesta(s, "POST", f"{base}/iframe/Races/",
                               data={"disciplineId": "1", "competitionId": str(cid),
                                     "take": "100", "skip": "0", "page": "1", "pageSize": "100"})
            prove = lista_da(leggi_json(r)) if r else []
            categorie = [p.get("CategoryCode", "") for p in prove]
            scrivi(f"\n  · {data_dataride(g.get('StartDate'))} {g.get('CompetitionName')} "
                   f"[{g.get('CountryIsoCode3')}, {g.get('ClassCode')}, Id {cid}]")
            scrivi(f"    categorie: {' / '.join(categorie) or '— nessuna (' + err + ')'}")
            for p in prove:
                if "Elite" not in p.get("CategoryCode", ""):
                    continue   # nella sonda leggiamo solo le categorie Elite
                r, err = richiesta(s, "POST", f"{base}/iframe/Events/",
                                   data={"disciplineId": "1", "raceId": str(p["Id"])})
                classifiche = lista_da(leggi_json(r)) if r else []
                for c in classifiche:
                    eid = c.get("EventId") or c.get("Id")
                    r, err = richiesta(s, "POST", f"{base}/iframe/Results/",
                                       data={"disciplineId": "1", "eventId": str(eid),
                                             "take": "500", "skip": "0", "page": "1", "pageSize": "500"})
                    risultati = lista_da(leggi_json(r)) if r else []
                    totali["classifiche"] += 1
                    totali["righe"] += len(risultati)
                    podio = " | ".join(f"{x.get('Rank') or x.get('Irm') or '-'}. {x.get('DisplayName')} ({(x.get('NationName') or '').strip()}) "
                                       f"{x.get('ResultValue') or ''}".strip() for x in risultati[:3])
                    italiani = ", ".join(f"{x.get('Rank') or x.get('Irm') or '?'} {x.get('DisplayName')}"
                                         for x in risultati if (x.get("NationName") or "").strip() == "ITA")
                    stati = sorted({x.get("Irm") for x in risultati if x.get("Irm")})
                    scrivi(f"    {p.get('CategoryCode')}: {len(risultati)} corridori · {podio}")
                    if italiani:
                        scrivi(f"      Italia: {italiani}")
                    if stati:
                        scrivi(f"      stati (IRM): {', '.join(stati)}")
                    if esempi_salvati < 3 and risultati:
                        salva_json(f"dataride_{cid}_{eid}.json", risultati)
                        esempi_salvati += 1
                    if not risultati:
                        scrivi(f"      ✗ classifica vuota ({err or 'nessun dato'})")

    scrivi(f"\n  Totale DataRide: {totali['gare']} gare principali, {totali['classifiche']} classifiche Elite, "
           f"{totali['righe']:,} righe")
    esito = "ok" if totali["righe"] > 0 else "vuoto"
    scrivi(f"  VERDETTO DataRide: {'FUNZIONA' if esito == 'ok' else 'NESSUN DATO'}")
    return {"esito": esito, **totali}


# ---------------------------------------------------------------------------
# 2. Tissot Timing (Mondiali)
# ---------------------------------------------------------------------------
def sonda_tissot():
    scrivi("\n" + "=" * 70)
    scrivi("2. Tissot Timing (prod.server.tissottiming.com) · Mondiali, batteria per batteria")
    scrivi("=" * 70)
    base = "https://prod.server.tissottiming.com"
    s = requests.Session()
    s.headers.update(INTESTAZIONI)
    s.headers.update({"Accept": "application/json", "Origin": "https://www.tissottiming.com",
                      "Referer": "https://www.tissottiming.com/"})
    totali = {"gare": 0, "batterie": 0, "righe": 0, "con_id_uci": 0}
    for anno in ANNI:
        r, err = richiesta(s, "GET", f"{base}/competitions", params={"year": anno})
        elenco = leggi_json(r) if r else None
        if elenco is None:
            scrivi(f"  ✗ {anno}: elenco delle gare non letto ({err or 'risposta non JSON'})")
            continue
        bmx = [g for g in elenco if g.get("sport") == "BMX"]
        scrivi(f"\n  {anno}: {len(elenco)} gare di ciclismo, di cui BMX: "
               + (", ".join(f"{g['code']}{anno} «{g.get('name')}» {g.get('start')}…{g.get('end')}" for g in bmx) or "nessuna"))
        for g in bmx:
            codice = f"{g['code']}{anno}"          # es. bmxwch2025
            totali["gare"] += 1
            if g.get("alert"):
                scrivi(f"    ⚠ avviso del sito: {g['alert']}")
            r, err = richiesta(s, "GET", f"{base}/competitions/{codice}/events")
            eventi = leggi_json(r) if r else []
            for ev in eventi or []:
                if "Elite" not in ev.get("name", ""):
                    continue
                r, err = richiesta(s, "GET", f"{base}/competitions/{codice}/events/{ev['number']}/phases")
                fasi = leggi_json(r) if r else []
                descr = []
                for fase in fasi or []:
                    r, err = richiesta(s, "GET",
                                       f"{base}/competitions/{codice}/events/{ev['number']}/phases/{fase['number']}/results")
                    dati = leggi_json(r) if r else None
                    batterie = (dati or {}).get("heats") or []
                    righe = [x for b in batterie for x in (b.get("results") or [])]
                    totali["batterie"] += len(batterie)
                    totali["righe"] += len(righe)
                    totali["con_id_uci"] += sum(1 for x in righe if (x.get("rider") or {}).get("uciRiderId"))
                    descr.append(f"{fase.get('name')} {len(batterie)}b/{len(righe)}r")
                    # la finale: mostro l'ordine d'arrivo
                    if fase.get("name") == "Final" and righe:
                        ordine = " | ".join(f"{x.get('rank')}. {x['rider'].get('name')} ({x['rider'].get('nation')}) {x.get('time')}"
                                            for x in righe[:3])
                        descr.append(f"finale: {ordine}")
                        salva_json(f"tissot_{codice}_ev{ev['number']}_finale.json", dati)
                scrivi(f"    {ev.get('name')}: " + " · ".join(descr))
    scrivi(f"\n  Totale Tissot: {totali['gare']} Mondiali, {totali['batterie']} batterie Elite, "
           f"{totali['righe']:,} righe (con codice UCI: {totali['con_id_uci']:,})")
    esito = "ok" if totali["righe"] > 0 else "vuoto"
    scrivi(f"  VERDETTO Tissot: {'FUNZIONA' if esito == 'ok' else 'NESSUN DATO / BLOCCATO'}")
    return {"esito": esito, **totali}


# ---------------------------------------------------------------------------
# 3. ChronoRace (Coppa del Mondo: indice JSON + file)
# ---------------------------------------------------------------------------
def sonda_chronorace():
    scrivi("\n" + "=" * 70)
    scrivi("3. ChronoRace (prod.chronorace.be) · Coppa del Mondo 2026, tappa 1 (Sarrians)")
    scrivi("=" * 70)
    s = requests.Session()
    s.headers.update(INTESTAZIONI)
    codice = "20260606_bmx"
    r, err = richiesta(s, "GET", f"https://prod.chronorace.be/api/results/uci/dh/cms/{codice}")
    indice = leggi_json(r) if r else None
    if not indice:
        scrivi(f"  ✗ Indice JSON non letto ({err or 'risposta non JSON'})")
        return {"esito": "bloccato"}
    salva_json(f"chronorace_{codice}.json", indice)

    # L'indice è un albero di cartelle e file: raccolgo tutti i link
    link = []

    def visita(nodo, percorso):
        nome = nodo.get("DisplayName") or nodo.get("Name") or ""
        if nodo.get("Link"):
            link.append((" > ".join(percorso + [nome]), nodo["Link"]))
        for figlio in nodo.get("Childs") or []:
            visita(figlio, percorso + [nome])

    visita(indice, [])
    pdf = [l for l in link if l[1].lower().endswith(".pdf")]
    xls = [l for l in link if l[1].lower().endswith((".xls", ".xlsx", ".csv"))]
    scrivi(f"  ✓ Indice: «{indice.get('DisplayName')}» · {len(link)} file ({len(pdf)} PDF, {len(xls)} XLS)")

    # Provo a scaricare la classifica finale Men Elite e il file «Analysis»
    prove = [l for l in link if re.search(r"_me_final_results\.pdf$|_analysis\.xls$", l[1])]
    for nome, url in prove[:2]:
        r, err = richiesta(s, "GET", url)
        if r:
            inizio = r.content[:8]
            tipo = "PDF" if inizio.startswith(b"%PDF") else ("Excel" if inizio.startswith(b"\xd0\xcf\x11\xe0") else
                                                              "HTML/testo" if b"<" in inizio else "altro")
            scrivi(f"  ✓ {nome}: {len(r.content):,} byte, formato {tipo}")
            os.makedirs(CARTELLA_PAGINE, exist_ok=True)
            with open(os.path.join(CARTELLA_PAGINE, os.path.basename(url)), "wb") as f:
                f.write(r.content)
        else:
            scrivi(f"  ✗ {nome}: {err}")
    scrivi("  VERDETTO ChronoRace: indice raggiungibile; i risultati sono in PDF/XLS (riserva, se DataRide non basta)")
    return {"esito": "ok"}


# ---------------------------------------------------------------------------
# Programma principale
# ---------------------------------------------------------------------------
def main():
    scrivi(f"Sonda BMX Racing 0.1 · {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC · anni {ANNI}")
    esiti = {}
    for nome, funzione in (("DataRide", sonda_dataride), ("Tissot", sonda_tissot), ("ChronoRace", sonda_chronorace)):
        try:
            esiti[nome] = funzione()
        except Exception as e:                      # la sonda non deve mai fermarsi a metà
            scrivi(f"\n  ✗ ERRORE imprevisto in {nome}: {type(e).__name__}: {e}")
            esiti[nome] = {"esito": "errore"}
    scrivi("\n" + "=" * 70)
    scrivi("RIEPILOGO: " + " · ".join(f"{k} = {v.get('esito')}" for k, v in esiti.items()))
    with open(FILE_RAPPORTO, "w", encoding="utf-8") as f:
        f.write("\n".join(righe_rapporto) + "\n")


if __name__ == "__main__":
    main()
