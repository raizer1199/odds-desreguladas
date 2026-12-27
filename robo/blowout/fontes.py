"""BLOWOUT ENGINE - fontes de dados. Só leitura, sem login e sem contornar nenhuma proteção: se um site recusar, a fonte fica marcada como fora do ar.

- ESPN (pública, sem chave): agenda, placar, estatísticas, quem está em quadra e jogada a jogada.
- Altenar (betrebels e outras marcas da mesma plataforma): mercados individuais ao vivo. É a leitura que o próprio site da casa faz no navegador
  e a mesma que o robô EV+ já usa; NÃO é uma API documentada nem um contrato. Se um dia fechar, a fonte sai do ar e o painel avisa.
- FanDuel: linhas individuais ao vivo, usadas só como referência (não gera entrada).
"""
import json, socket, ssl, time, urllib.parse, urllib.request, zlib, gzip, threading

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


def lesoes(f):
    """{id do jogador: (situação, texto)} da lista pública de lesões"""
    out = {}
    for t in f.json(f"{ESPN}injuries").get("injuries", []):
        for i in t.get("injuries", []):
            a = i.get("athlete") or {}
            jid = str(a.get("id") or "")
            if not jid:                                       # a lista às vezes só traz o link
                for l in a.get("links") or []:
                    p = str(l.get("href", "")).split("/id/")
                    if len(p) == 2:
                        jid = p[1].split("/")[0]; break
            if jid:
                out[jid] = (i.get("status", ""), (i.get("shortComment") or "")[:140])
    return out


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
        ext = str(e.get("extId") or "")
        out.append({"id": e["id"], "nome": e.get("name", ""), "times": [comp.get(i, "") for i in e.get("competitorIds", [])], "tempo": e.get("liveTime"), "parte": e.get("ls"),
                    "placar": [int(x) for x in pl[:2]] if len(pl) == 2 and all(str(x).isdigit() for x in pl) else None, "relogio": round((tm.get("playtime") or 0) / 1000) if tm.get("isTimerCountDown") else None,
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
