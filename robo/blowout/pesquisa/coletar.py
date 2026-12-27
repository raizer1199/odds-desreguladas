"""Baixa da ESPN (a mesma fonte pública que o projeto já usa) o lance a lance das temporadas, enxuto e comprimido.
Uso: python coletar.py <pasta dos dados> 2022,2023,...     (ano = o do fim da temporada; o que já foi baixado não é pedido de novo)
Os arquivos ficam só na máquina que treina: nada disso é publicado."""
import calendar, concurrent.futures as cf, datetime, gzip, json, os, sys, threading, time, urllib.request

B = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
ATLETA = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/athletes/{}?lang=en"
RITMO = 1 / 7                                                  # no máximo umas 7 consultas por segundo, somando tudo
trava, prox = threading.Lock(), [0.0]


def pega(u, n=4):
    for i in range(n):
        with trava:
            agora = time.time(); esp = max(0, prox[0] - agora); prox[0] = max(agora, prox[0]) + RITMO
        time.sleep(esp)
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "gzip"}), timeout=30) as r:
                b = r.read()
                return json.loads(gzip.decompress(b) if r.headers.get("Content-Encoding") == "gzip" else b)
        except Exception:  # noqa: BLE001
            if i == n - 1:
                raise
            time.sleep(2 ** i * 2)


def temporada(d=None):
    d = d or datetime.date.today()
    return d.year + (d.month >= 9)


def lista(D, ano):
    fn = f"{D}/lista_{ano}.json"
    if os.path.exists(fn) and ano < temporada():
        with open(fn) as f:
            return json.load(f)
    out = {}
    for a, m in [(ano - 1, m) for m in (10, 11, 12)] + [(ano, m) for m in range(1, 7)]:
        if datetime.date(a, m, 1) > datetime.date.today():
            continue
        for e in pega(B + f"scoreboard?dates={a}{m:02d}&limit=600").get("events", []):
            c = e["competitions"][0]
            out[e["id"]] = {"id": e["id"], "data": e["date"], "tipo": e["season"]["type"], "ano": e["season"]["year"], "st": e["status"]["type"]["name"], "nota": [n.get("headline") for n in c.get("notes", [])],
                            "neutro": c.get("neutralSite"), "t": [(x["homeAway"], x["team"]["id"], x["team"].get("abbreviation"), x.get("score")) for x in c["competitors"]]}
    r = sorted(out.values(), key=lambda x: x["data"])
    with open(fn, "w") as f:
        json.dump(r, f)
    return r


def valem(L):
    return [g for g in L if g["st"] == "STATUS_FINAL" and g["tipo"] in (2, 3, 5)]


def jogo(D, g):
    pasta = f"{D}/jogos/{g['ano']}"; os.makedirs(pasta, exist_ok=True); fn = f"{pasta}/{g['id']}.json.gz"
    if os.path.exists(fn):
        return 0
    d = pega(B + "summary?event=" + g["id"]); comp = d["header"]["competitions"][0]
    o = {"id": g["id"], "data": g["data"], "tipo": g["tipo"], "ano": g["ano"], "nota": g["nota"], "neutro": g["neutro"],
         "times": [{"id": x["team"]["id"], "ab": x["team"].get("abbreviation"), "casa": x["homeAway"] == "home", "pts": x.get("score"), "rec": [r.get("summary") for r in x.get("record", [])], "q": [l.get("displayValue") for l in x.get("linescores", [])]} for x in comp["competitors"]],
         "box": [{"t": t["team"]["id"], "nomes": t["statistics"][0]["names"], "j": [[a["athlete"]["id"], a["athlete"]["displayName"], (a["athlete"].get("position") or {}).get("abbreviation"), a.get("starter"), a.get("didNotPlay"), a.get("reason"), a.get("ejected"), a.get("stats")] for a in t["statistics"][0]["athletes"]]} for t in d.get("boxscore", {}).get("players", []) if t.get("statistics")],
         "pl": [[p.get("sequenceNumber"), p["period"]["number"], p["clock"]["displayValue"], int(p["type"]["id"]), p.get("text"), (p.get("team") or {}).get("id"), [x["athlete"]["id"] for x in p.get("participants", []) if x.get("athlete")], p.get("homeScore"), p.get("awayScore"), p.get("scoreValue"), int(bool(p.get("scoringPlay"))), int(bool(p.get("shootingPlay"))), p.get("wallclock"), p.get("pointsAttempted")] for p in d.get("plays", [])]}
    with gzip.open(fn + ".tmp", "wt", encoding="utf8", compresslevel=6) as f:
        json.dump(o, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(fn + ".tmp", fn)
    return 1


def coletar(D, anos):
    """devolve (jogos que deveriam existir, erros)"""
    os.makedirs(D, exist_ok=True); tot = er = 0
    for ano in anos:
        L = valem(lista(D, ano)); n = 0; tot += len(L)
        with cf.ThreadPoolExecutor(8) as ex:
            for f in cf.as_completed([ex.submit(jogo, D, g) for g in L]):
                try:
                    n += f.result()
                except Exception as e:  # noqa: BLE001
                    er += 1
                    if er < 6:
                        print("  erro", repr(e)[:120], flush=True)
        print(time.strftime("%H:%M:%S"), ano, "jogos", len(L), "baixados agora", n, "erros até aqui", er, flush=True)
    return tot, er


def idades(D, conhecidas=None):
    """nascimento de quem ainda não está na lista (o motor já traz os conhecidos nos perfis)"""
    fn = f"{D}/jogadores.json"
    try:
        with open(fn, encoding="utf8") as f:
            J = json.load(f)
    except (OSError, ValueError):
        J = {}
    J = {**{i: {"nasc": n} for i, n in (conhecidas or {}).items()}, **J}; ids = set()
    for p, _, fs in os.walk(f"{D}/jogos"):
        for x in fs:
            if x.endswith(".gz"):
                with gzip.open(os.path.join(p, x), "rt", encoding="utf8") as f:
                    ids |= {str(j[0]) for b in json.load(f)["box"] for j in b["j"]}
    falta = sorted(ids - set(J))

    def um(i):
        try:
            a = pega(ATLETA.format(i), 2)
            return i, {"n": a.get("displayName"), "nasc": (a.get("dateOfBirth") or "")[:10], "pos": (a.get("position") or {}).get("abbreviation")}
        except Exception:  # noqa: BLE001
            return i, None
    with cf.ThreadPoolExecutor(6) as ex:
        J.update({i: a for i, a in ex.map(um, falta) if a})
    with open(fn, "w", encoding="utf8") as f:
        json.dump(J, f, ensure_ascii=False)
    print("jogadores", len(ids), "| nascimentos buscados agora:", len(falta), flush=True)


if __name__ == "__main__":
    coletar(sys.argv[1], [int(a) for a in sys.argv[2].split(",")])
    idades(sys.argv[1])
