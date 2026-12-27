"""BLOWOUT ENGINE - fontes de dados. Só leitura, sem login e sem contornar nenhuma proteção: se um site recusar, a fonte fica marcada como fora do ar.

- ESPN (pública, sem chave): agenda, placar, estatísticas, quem está em quadra e jogada a jogada.
- Altenar (betrebels e outras marcas da mesma plataforma): mercados individuais ao vivo. É a leitura que o próprio site da casa faz no navegador
  e a mesma que o robô EV+ já usa; NÃO é uma API documentada nem um contrato. Se um dia fechar, a fonte sai do ar e o painel avisa.
- PulseScore (chave grátis em PULSESCORE_KEY): fornecedor que entrega a Stake ao vivo. O site da Stake tem barreira contra robôs e não é lido direto.
- FanDuel: linhas individuais ao vivo, usadas só como referência (não gera entrada).
"""
import calendar, json, re, socket, ssl, time, urllib.parse, urllib.request, zlib, gzip, threading

from .partida import Partida, segundos

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
ALT = "https://sb2frontend-altenar2.biahosted.com/api/widget/"
FD = "https://sbapi.nj.sportsbook.fanduel.com/api/"
FD_AK = "FhMFpcPWXMeyZxOx"
# mercados individuais ao vivo da Altenar -> estatísticas somadas
TIPOS = {768: ("pts",), 772: ("reb",), 770: ("ast",), 774: ("tri",), 30070: ("pts", "reb"), 30071: ("pts", "ast"), 30073: ("reb", "ast"), 30072: ("pts", "reb", "ast")}
NOME_STAT = {"pts": "Pontos", "reb": "Rebotes", "ast": "Assistências", "tri": "Cestas de 3", "pts+reb": "Pontos + Rebotes", "pts+ast": "Pontos + Assistências",
             "reb+ast": "Rebotes + Assistências", "pts+reb+ast": "Pontos + Rebotes + Assistências"}


class Fora(Exception):
    """A fonte recusou, mudou de formato ou não respondeu."""


class Fonte:
    """Controle de cada fonte: ritmo, espera crescente depois de falha e saúde para o painel."""

    def __init__(self, nome, pausa_max=300):
        self.nome, self.pausa_max = nome, pausa_max
        self.ok = self.erros = self.seguidos = 0
        self.ate = self.ultimo = self.demora = 0.0
        self.motivo = ""
        self.trava = threading.Lock()

    def livre(self):
        return time.time() >= self.ate

    def json(self, url, limite=12, cab=None):
        if not self.livre():
            raise Fora(f"{self.nome}: em pausa ({self.motivo})")
        t = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", "Accept-Encoding": "gzip", **(cab or {})})
            with urllib.request.urlopen(req, timeout=limite) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
            d = json.loads(b.decode("utf-8"))
        except urllib.error.HTTPError as e:
            self._falha(f"HTTP {e.code}", e.code in (401, 403, 429, 451))
            raise Fora(f"{self.nome}: HTTP {e.code}") from None
        except (OSError, ValueError, zlib.error, ssl.SSLError, socket.timeout) as e:
            self._falha(type(e).__name__)
            raise Fora(f"{self.nome}: {type(e).__name__}") from None
        with self.trava:
            self.ok += 1; self.seguidos = 0; self.motivo = ""
            self.ultimo = time.time(); self.demora = 0.8 * self.demora + 0.2 * (self.ultimo - t) if self.demora else self.ultimo - t
        return d

    def _falha(self, motivo, recusa=False):
        with self.trava:
            self.erros += 1; self.seguidos += 1; self.motivo = motivo
            if recusa:                                        # o site disse não: para e só tenta de novo bem depois
                self.ate = time.time() + 900
            elif self.seguidos >= 3:
                self.ate = time.time() + min(self.pausa_max, 5 * 2 ** (self.seguidos - 3))

    def saude(self):
        return {"nome": self.nome, "ok": self.ok, "erros": self.erros, "ultimo": round(self.ultimo), "demora": round(self.demora, 2), "situacao": "ok" if self.livre() and not self.seguidos else "pausada" if not self.livre() else "instável", "motivo": self.motivo}


# ------------------------------------------------------------------ ESPN
def agenda(f, dia):
    """dia: AAAAMMDD (noite nos EUA). Lista de partidas com placar e situação."""
    out = []
    for e in f.json(f"{ESPN}scoreboard?dates={dia}").get("events", []):
        try:
            c = e["competitions"][0]
            st = e["status"]
            ts = [{"id": str(x["team"]["id"]), "ab": x["team"]["abbreviation"], "nome": x["team"].get("displayName", ""), "casa": x["homeAway"] == "home", "pts": int(x.get("score") or 0),
                   "rec": (x.get("records") or [{}])[0].get("summary", "")} for x in c["competitors"]]
            out.append({"id": str(e["id"]), "inicio": e["date"], "situacao": st["type"]["state"], "nome_st": st["type"]["name"], "detalhe": st["type"].get("shortDetail", ""), "periodo": st.get("period", 0),
                        "relogio": st.get("displayClock", ""), "times": sorted(ts, key=lambda x: not x["casa"]), "tipo": (e.get("season") or {}).get("type", 2), "ano": (e.get("season") or {}).get("year"),
                        "nota": " ".join(n.get("headline", "") for n in c.get("notes") or []), "neutro": bool(c.get("neutralSite"))})
        except (KeyError, IndexError, ValueError, TypeError):
            continue
    return out


def enxugar(d):
    """summary da ESPN -> formato enxuto (o mesmo do histórico): jogadas, elenco, estatísticas oficiais e quem está em quadra."""
    pl = []
    for p in d.get("plays") or []:
        try:
            pl.append([p.get("sequenceNumber"), p["period"]["number"], (p.get("clock") or {}).get("displayValue", "0.0"), int(p["type"]["id"]), p.get("text", ""), (p.get("team") or {}).get("id"),
                       [x["athlete"]["id"] for x in p.get("participants") or [] if x.get("athlete")], p.get("homeScore"), p.get("awayScore"), p.get("scoreValue"), p.get("scoringPlay"), p.get("shootingPlay"), p.get("wallclock"), p.get("pointsAttempted")])
        except (KeyError, ValueError, TypeError):
            continue
    box, ativos, oficial, fora = [], [], {}, {}
    for t in (d.get("boxscore") or {}).get("players") or []:
        s = (t.get("statistics") or [{}])[0]
        nomes = s.get("names") or s.get("labels") or []
        js = []
        for a in s.get("athletes") or []:
            at = a.get("athlete") or {}
            i = str(at.get("id"))
            js.append([i, at.get("displayName", ""), (at.get("position") or {}).get("abbreviation", ""), bool(a.get("starter")), bool(a.get("didNotPlay")), a.get("reason", ""), bool(a.get("ejected")), a.get("stats") or []])
            if a.get("active"):
                ativos.append(i)
            if a.get("ejected"):
                fora[i] = "expulso"
            v = dict(zip(nomes, a.get("stats") or []))
            try:
                oficial[i] = {"min": float(v["MIN"]), "pts": int(v["PTS"]), "reb": int(v["REB"]), "ast": int(v["AST"]), "tri": int(v["3PT"].split("-")[0]), "fal": int(v["PF"])}
            except (KeyError, ValueError, AttributeError):
                pass
        box.append({"t": str((t.get("team") or {}).get("id")), "nomes": nomes, "j": js})
    st = ((d.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}
    return {"pl": pl, "box": box, "ativos": ativos, "oficial": oficial, "fora": fora, "periodo": st.get("period") or 0, "relogio": st.get("displayClock") or "", "situacao": (st.get("type") or {}).get("state", ""), "nome_st": (st.get("type") or {}).get("name", "")}


def partida(f, jid):
    return enxugar(f.json(f"{ESPN}summary?event={jid}"))


# ------------------------------------------------------------------ mercados
def q_altenar(marca, **k):
    return urllib.parse.urlencode({"culture": "pt-BR", "timezoneOffset": "180", "integration": marca, "deviceType": "1", "numFormat": "en-GB", "countryCode": "BR", **k})


def eventos_altenar(f, marca):
    """partidas da NBA ao vivo na casa, com o placar e o relógio DELA (servem para conferir se a ESPN está atrasada)"""
    d = f.json(ALT + "GetLiveEvents?" + q_altenar(marca, sportId="67", eventCount="0"))
    ch = {c["id"]: str(c.get("name", "")).strip().lower() for c in d.get("champs", [])}
    comp = {c["id"]: c.get("name", "") for c in d.get("competitors", [])}
    out = []
    for e in d.get("events", []):
        if ch.get(e.get("champId")) != "nba":
            continue
        tm, pl = e.get("timer") or {}, e.get("score") or []
        ext, ls = str(e.get("extId") or ""), str(e.get("ls") or "")
        rel = round((tm.get("playtime") or 0) / 1000) if tm.get("isTimerCountDown") else None
        q = int(ls[0]) if ls[:1] in ("1", "2", "3", "4") and "parte" in ls else 0
        out.append({"id": e["id"], "nome": e.get("name", ""), "times": [comp.get(i, "") for i in e.get("competitorIds", [])], "t": q * 720 - rel if q and rel is not None and 0 <= rel <= 720 else None,
                    "placar": [int(x) for x in pl[:2]] if len(pl) == 2 and all(str(x).isdigit() for x in pl) else None,
                    "parado": bool(tm.get("isPaused")), "n_mercados": e.get("mc") or 0, "dados": "Sportradar" if "_sr:" in ext else "Betgenius" if "_bg:" in ext else ""})
    return out


def mercados_altenar(f, marca, ev):
    """{'aberto', 'tempo', 'linhas': [{jogador, stats, linha, menos, mais, st}]} - só mercados individuais com linha"""
    d = f.json(ALT + "GetEventDetails?" + q_altenar(marca, eventId=ev))
    if "markets" not in d and "childMarkets" not in d:
        raise Fora(f"{f.nome}: formato mudou")
    odds = {o["id"]: o for o in d.get("odds", [])}
    out, vistos = [], {}
    for m in d.get("childMarkets", []):
        st = TIPOS.get(m.get("typeId"))
        if not st:
            continue
        # o mesmo mercado pode vir duas vezes: a versão normal e a que entra em "Criar Aposta" (múltipla da mesma partida)
        bb, ja = bool(m.get("isBB")), vistos.get(m.get("id"))
        if ja is not None:
            for l in ja:
                l["bb"], l["simples"] = l["bb"] or bb, l["simples"] or not bb
            continue
        ja = vistos[m.get("id")] = []
        par = {}
        for g in m.get("desktopOddIds") or m.get("oddIds") or []:
            for i in g if isinstance(g, list) else [g]:
                o = odds.get(i)
                if not o:
                    continue
                n = str(o.get("name", "")).lower()
                lado = "menos" if ("menos" in n or "under" in n) else "mais" if ("mais" in n or "over" in n) else None
                try:
                    if lado:
                        par.setdefault(float(o.get("sv") or 0), {})[lado] = (float(o["price"]), int(o.get("oddStatus") or 0), o["id"])
                except (KeyError, ValueError, TypeError):
                    continue
        for linha, l in par.items():
            if "menos" in l and l["menos"][0] > 1:
                ja.append({"bb": bb, "simples": not bb, "jogador": m.get("childName") or "", "rotulo": m.get("shortName") or "", "stats": st, "linha": linha, "menos": l["menos"][0], "aberto": l["menos"][1] == 0, "mais": l.get("mais", (None,))[0], "odd_id": l["menos"][2]})
        out += ja
    return {"nome": d.get("name", ""), "tempo": d.get("liveTime"), "placar": d.get("score"), "linhas": out}


# ------------------------------------------------------------------ PulseScore (fornecedor com plano grátis; traz a Stake ao vivo)
PS = "https://api.pulsescore.net/api/"
PS_ST = {"PLAYER_POINTS": ("pts",), "PLAYER_REBOUNDS": ("reb",), "PLAYER_ASSISTS": ("ast",), "PLAYER_THREES_MADE": ("tri",), "PLAYER_POINTS_REBOUNDS": ("pts", "reb"), "PLAYER_POINTS_ASSISTS": ("pts", "ast"),
         "PLAYER_REBOUNDS_ASSISTS": ("reb", "ast"), "PLAYER_POINTS_REBOUNDS_ASSISTS": ("pts", "reb", "ast")}
_RUIDO = re.compile(r"\b(over|under|points?|pts|rebounds?|reb|assists?|ast|threes?|three|pointers?|3-pointers?|3pt|made|total|player|props?|and|incl|including|overtime|ot|line|alternate|o/u|live)\b|[+&\d.,]+(?=\s|$)", re.I)


def _nomes_ps(*textos):
    """pedaços dos rótulos que podem ser o nome do jogador (o contrato não diz em qual campo ele vem)"""
    out = []
    for t in textos:
        for p in re.split(r"\s[-–|:]\s|[()\[\]:|]", str(t or "")):
            p = re.sub(r"\s+", " ", _RUIDO.sub(" ", p)).strip(" -+&/")
            if len(p.split()) >= 2 and p not in out:
                out.append(p)
    return out


def _slug_ps(e):
    s = str(e.get("slug") or "").strip("/").split("/")
    achado = next((x for x in s if re.match(r"\d{10,}-", x)), "")
    if achado:
        return achado
    try:
        ms = calendar.timegm(time.strptime(e["startTime"][:19], "%Y-%m-%dT%H:%M:%S")) * 1000
    except (KeyError, TypeError, ValueError):
        return ""
    return f"{ms}-" + re.sub(r"[^a-z0-9]+", "-", f"{e.get('home', '')} {e.get('away', '')}".lower()).strip("-")


def evento_ps(e):
    """Um evento do PulseScore no formato das outras casas. Só jogo inteiro e só mercado que tem o lado UNDER."""
    par = {}
    for m in e.get("markets") or []:
        st = PS_ST.get(m.get("canonicalMarket"))
        if not st or re.search(r"QUARTER|HALF|\bQ\d|_Q\d", str(m.get("period") or ""), re.I):
            continue
        for s in m.get("selections") or []:
            lado = {"UNDER": "menos", "OVER": "mais"}.get(str(s.get("canonicalOutcome") or "").upper())
            linha = s.get("line") if s.get("line") is not None else m.get("line")
            nomes = _nomes_ps(m.get("player"), m.get("participant"), s.get("player"), s.get("participant"), m.get("rawName"), s.get("rawName"))
            try:
                if lado and nomes:
                    par.setdefault((st, nomes[0], float(linha)), {"nomes": nomes})[lado] = (float(s["odds"]), s.get("isActive") is not False and m.get("isActive") is not False)
            except (KeyError, TypeError, ValueError):
                continue
    tipos = {}
    for m in e.get("markets") or []:                          # retrato do que veio, para descobrir mudança de formato
        t = tipos.setdefault(f"{m.get('canonicalMarket')}|{m.get('period')}", [0, str(m.get("rawName"))[:60], json.dumps((m.get("selections") or [None])[0], ensure_ascii=False)[:160]])
        t[0] += 1
    pl = e.get("score") or {}
    try:
        placar = [int(pl["home"]), int(pl["away"])]
    except (KeyError, TypeError, ValueError):
        placar = None
    return {"id": e.get("eventId"), "times": [str(e.get("home") or ""), str(e.get("away") or "")], "slug": _slug_ps(e), "placar": placar, "tipos": tipos, "atualizado": e.get("updatedAt"),
            "linhas": [{"jogador": n, "nomes": l["nomes"], "stats": st, "linha": li, "menos": l["menos"][0], "aberto": l["menos"][1], "mais": l["mais"][0] if "mais" in l else None, "bb": False, "simples": True}
                       for (st, n, li), l in par.items() if "menos" in l and l["menos"][0] > 1]}


def vivo_ps(f, marca, chave, ev=None):
    """Partidas de basquete ao vivo com todos os mercados. Um pedido traz todas; ev = só uma."""
    d = f.json(PS + marca + (f"/live-events/events/{urllib.parse.quote(str(ev))}" if ev else "/live-events?sport=basketball&limit=30"), limite=20, cab={"X-Secret": chave})
    l = [d.get("data")] if ev else d.get("events")
    if not isinstance(l, list):
        raise Fora(f"{f.nome}: formato mudou")
    return [evento_ps(e) for e in l if e]


def sondar_ps(marcas, chave):
    """Uma consulta por casa: quais trazem under de jogador ao vivo? Devolve {casa: [jogos da NBA, unders, abertos, jogadores] ou o erro}."""
    out = {}
    for m in marcas:
        try:
            ev = [e for e in vivo_ps(Fonte(m), m, chave) if any(t.split()[-1:] and t.split()[-1].lower() in NBA for t in e["times"])]
            l = [x for e in ev for x in e["linhas"]]
            out[m] = [len(ev), len(l), sum(x["aberto"] for x in l), len({x["jogador"] for x in l}), sorted({"+".join(x["stats"]) for x in l})]
        except Exception as x:  # noqa: BLE001
            out[m] = str(x)[:80]
    return out


NBA = set("hawks celtics nets hornets bulls cavaliers mavericks nuggets pistons warriors rockets pacers clippers lakers grizzlies heat bucks timberwolves pelicans knicks thunder magic 76ers suns blazers kings spurs raptors jazz wizards".split())


def formato_ps(f, marca, chave):
    """Prova única de que a chave funciona e os nomes são lidos, com as linhas de antes do jogo."""
    d = f.json(PS + marca + "/basketball/leagues/NBA/events?limit=5", limite=20, cab={"X-Secret": chave})
    l = d.get("events") if isinstance(d.get("events"), list) else []
    m = [m for e in l for m in e.get("markets") or [] if str(m.get("canonicalMarket", "")).startswith("PLAYER_")]
    ev = [evento_ps(e) for e in l]
    return {"jogos": len(l), "linhas": sum(len(e["linhas"]) for e in ev), "jogadores": sorted({x["jogador"] for e in ev for x in e["linhas"]})[:12], "link": ev[0]["slug"] if ev else "", "amostra": json.dumps(m[0], ensure_ascii=False)[:700] if m else ""}


FDQ = f"_ak={FD_AK}&timezone=America%2FNew_York"
FD_ST = {"points": ("pts",), "rebounds": ("reb",), "assists": ("ast",), "made threes": ("tri",), "threes": ("tri",), "pts + reb + ast": ("pts", "reb", "ast"), "pts + reb": ("pts", "reb"), "pts + ast": ("pts", "ast"), "reb + ast": ("reb", "ast")}


def eventos_fanduel(f):
    d = f.json(f"{FD}content-managed-page?page=CUSTOM&customPageId=nba&{FDQ}")
    ag = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    return [{"id": e["eventId"], "nome": e["name"]} for e in ((d.get("attachments") or {}).get("events") or {}).values() if " @ " in (e.get("name") or "") and "(" not in e["name"] and e.get("openDate", "9") < ag]


def mercados_fanduel(f, ev, abas=("player-points", "player-rebounds", "player-assists", "player-combos")):
    out = []
    for aba in abas:
        d = f.json(f"{FD}event-page?eventId={ev}&tab={aba}&{FDQ}")
        for m in ((d.get("attachments") or {}).get("markets") or {}).values():
            rs, nome = m.get("runners") or [], m.get("marketName", "")
            if len(rs) != 2 or " - " not in nome:
                continue
            jog, st = nome.rsplit(" - ", 1)
            st = FD_ST.get(st.strip().lower())
            if not st:
                continue
            r = {}
            for x in rs:
                n = str(x.get("runnerName", "")).lower()
                try:
                    r["menos" if "under" in n else "mais"] = (float(x["handicap"]), float(x["winRunnerOdds"]["trueOdds"]["decimalOdds"]["decimalOdds"]), x.get("runnerStatus"))
                except (KeyError, TypeError, ValueError):
                    pass
            if "menos" in r:
                out.append({"jogador": jog, "stats": st, "linha": r["menos"][0], "menos": r["menos"][1], "mais": r.get("mais", (0, None))[1], "aberto": m.get("marketStatus") == "OPEN" and r["menos"][2] == "ACTIVE"})
    return out
