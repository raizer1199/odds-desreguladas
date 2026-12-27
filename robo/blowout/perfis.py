"""BLOWOUT ENGINE - perfis de jogadores, treinadores e times.

Memória que cresce jogo a jogo e só usa o PASSADO: antes de cada partida consulta-se `antes(...)`; depois dela, `atualizar(...)`.
O treino percorre os jogos em ordem de data com esta mesma classe, e o motor ao vivo continua de onde o treino parou.
"""
import json
from datetime import date, datetime, timedelta, timezone

FAIXAS = (10, 15, 20, 25, 30)            # faixas de diferença pedidas no projeto
PONTOS_CHAVE = (1800.0, 2160.0, 2340.0, 2520.0)   # 6:00 do 3º quarto e 12:00, 9:00 e 6:00 do 4º
# ponto de partida (por 36 min) de quem ainda não tem histórico: pontos, rebotes, assistências, cestas de 3
LIGA_POR36 = {"PG": (15.5, 4.0, 6.2, 2.1), "SG": (15.5, 4.2, 3.6, 2.3), "SF": (14.5, 5.4, 3.0, 2.0), "PF": (15.0, 7.6, 2.9, 1.7), "C": (15.5, 11.0, 2.7, 0.8),
              "G": (15.2, 4.1, 4.6, 2.2), "F": (14.8, 6.4, 3.0, 1.9)}
MEDIA_LIGA = (15.2, 6.2, 3.7, 1.9)
POSICAO = {"PG": 1, "G": 1, "SG": 2, "SF": 3, "F": 3, "PF": 4, "C": 5}


def faixa(m):
    """0 = menos de 10 · 1 = 10 a 14 · 2 = 15 a 19 · 3 = 20 a 24 · 4 = 25 a 29 · 5 = 30 ou mais"""
    m = abs(m)
    return sum(m >= f for f in FAIXAS)


def nota_texto(nota):
    return " ".join(map(str, nota)) if isinstance(nota, list) else str(nota or "")


def dia_jogo(iso):
    """Data da noite nos EUA (o jogo das 00:30 UTC pertence ao dia anterior)."""
    t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (t.astimezone(timezone.utc) - timedelta(hours=9)).date()


class Tecnicos:
    def __init__(self, mapa):
        self.mapa = {k: v for k, v in mapa.items() if not k.startswith("_")}

    def de(self, time_ab, dia):
        nome, d = None, str(dia)
        for desde, n in self.mapa.get(time_ab, ()):
            if desde <= d:
                nome = n
        return nome or f"técnico {time_ab}"


class Perfis:
    def __init__(self, dados=None):
        d = dados or {}
        self.j = d.get("j", {})          # jogadores
        self.c = d.get("c", {})          # treinadores
        self.t = d.get("t", {})          # times
        self.liga = d.get("liga", {})    # média da liga por situação (para medir o desvio de cada treinador/jogador)
        self.feitos = d.get("feitos", "")   # data do último jogo somado
        self.nasc = d.get("nasc", {})    # nascimento (ESPN)

    def exportar(self):
        r = lambda o: ({k: r(v) for k, v in o.items()} if isinstance(o, dict) else [r(v) for v in o] if isinstance(o, list) else round(o, 4) if isinstance(o, float) else o)
        return r({"j": self.j, "c": self.c, "t": self.t, "liga": self.liga, "feitos": self.feitos, "nasc": self.nasc})

    # ------------------------------------------------------------------ consulta (antes do jogo)
    def idade(self, i, dia):
        n = self.nasc.get(i)
        return (dia - date.fromisoformat(n)).days / 365.25 if n and dia else 26.5

    def jogador(self, i, ano, pos="", dia=None):
        p = self.j.get(i)
        base = LIGA_POR36.get(pos, MEDIA_LIGA)
        if not p:
            return {"idade": self.idade(i, dia), "pos": POSICAO.get(pos, 3), "parado": 30, "n": 0, "mpg": 14.0, "m5": 14.0, "m10": 14.0, "m15": 14.0, "tit": 0.0, "rot": None, "q4n": 5.0, "q4b": 4.0, "blg": 0.0, "blp": 0.0, "nbl": 0,
                    "ret": 0.55, "por36": base, "por36r": base}
        novo = p["ano"] != ano
        n, soma, prev = (0, 0.0, (p["soma"] / p["n"] if p["n"] else p.get("prev", 14.0))) if novo else (p["n"], p["soma"], p.get("prev"))
        ult = p["u"]
        med = lambda k: sum(ult[-k:]) / len(ult[-k:]) if ult else 14.0
        pri = prev if prev is not None else 16.0
        mpg = (soma + 4 * pri) / (n + 4)                       # começo de temporada: puxa para a anterior
        k = 120.0                                               # minutos de "crença inicial" nas taxas
        por36 = tuple((p["s"][x] + base[x] / 36 * k) / (p["s"][4] + k) * 36 for x in range(4))
        r = p["r"]                                              # últimos ~10 jogos
        por36r = tuple((r[x] + por36[x] / 36 * 90) / (r[4] + 90) * 36 for x in range(4))
        md = lambda par, pd, kk: (par[0] + pd * kk) / (par[1] + kk)
        q4n = md(p["q4n"], mpg * 0.24, 4)
        parado = min(30, (dia - date.fromisoformat(p["ult"])).days) if dia and p.get("ult") else 30
        return {"idade": self.idade(i, dia), "pos": POSICAO.get(pos, 3), "parado": max(0, parado), "n": n, "mpg": mpg, "m5": med(5), "m10": med(10), "m15": med(15), "tit": sum(p["ti"]) / max(1, len(p["ti"])), "rot": p["rot"], "q4n": q4n,
                "q4b": md(p["q4b"], q4n * 0.6, 3), "blg": p["blg"][0] / (p["blg"][1] + 5), "blp": p["blp"][0] / (p["blp"][1] + 5), "nbl": p["blg"][1] + p["blp"][1],
                "ret": md(p["ret"], 0.55, 6), "por36": por36, "por36r": por36r}

    def tecnico(self, nome):
        c = self.c.get(nome)
        if not c:
            return {"g": 0.0, "p": 0.0, "ng": 0, "np": 0}
        return {"g": c["g"][0] / (c["g"][1] + 6), "p": c["p"][0] / (c["p"][1] + 6), "ng": c["g"][1], "np": c["p"][1]}

    def time(self, tid, ano, dia):
        t = self.t.get(tid)
        if not t:
            return {"elo": 1500.0, "vit": 0.5, "n": 0, "desc": 3, "j4": 0, "j6": 0, "b2b": 0, "viagem": 0}
        elo = t["elo"] if t["ano"] == ano else 1505 + (t["elo"] - 1505) * 0.75
        w, l = (t["w"], t["l"]) if t["ano"] == ano else (0, 0)
        dias = [(dia - datetime.strptime(x, "%Y-%m-%d").date()).days for x in t["dias"]]
        dias = [x for x in dias if x > 0]
        desc = min(dias) if dias else 5
        return {"elo": elo, "vit": (w + 5) / (w + l + 10), "n": w + l, "desc": min(desc, 5), "j4": sum(x <= 3 for x in dias), "j6": sum(x <= 5 for x in dias), "b2b": int(desc == 1), "viagem": t.get("via", 0)}

    # ------------------------------------------------------------------ atualização (depois do jogo)
    def atualizar(self, r):
        """r: resumo do jogo feito por resumo(...)."""
        ano, dia = r["ano"], r["dia"]
        # times: força (Elo com margem), vitórias e calendário
        a, b = sorted(r["times"], key=lambda x: -x.get("casa", 0))      # mandante primeiro
        ea, eb = (self.time(x["id"], ano, datetime.strptime(dia, "%Y-%m-%d").date())["elo"] for x in (a, b))
        dif = a["pts"] - b["pts"]
        casa = 0 if r.get("neutro") else 60
        esp = 1 / (1 + 10 ** (-(ea - eb + casa) / 400))
        venc = 1 if dif > 0 else 0
        fav = (ea - eb + casa) * (1 if dif > 0 else -1)
        k = 20 * ((abs(dif) + 3) ** 0.8) / (7.5 + 0.006 * fav)
        d = k * (venc - esp)
        for x, e, s, v in ((a, ea, d, venc), (b, eb, -d, 1 - venc)):
            t = self.t.setdefault(x["id"], {"elo": 1500.0, "w": 0, "l": 0, "ano": ano, "dias": []})
            if t["ano"] != ano:
                t.update({"w": 0, "l": 0, "ano": ano})
            t["elo"] = e + s
            t["w" if v else "l"] += 1
            t["dias"] = (t["dias"] + [dia])[-8:]
            t["via"] = 0 if x.get("casa") else t.get("via", 0) + 1        # jogos seguidos fora de casa
        # liga: quanto do tempo restante os principais jogam em cada situação
        for ch, lado, fr, *_ in r["blow"]:
            x = self.liga.setdefault(ch, [0.0, 0.0])
            x[0], x[1] = x[0] * 0.9995 + fr, x[1] * 0.9995 + 1
        med = lambda ch: (self.liga[ch][0] / self.liga[ch][1]) if ch in self.liga else 0.5
        por_tec, por_jog = {}, {}
        for ch, lado, fr, i, tec in r["blow"]:
            por_tec.setdefault((tec, lado, ch), []).append(fr - med(ch))
            por_jog.setdefault((i, lado), []).append(fr - med(ch))
        for (tec, lado, ch), v in por_tec.items():
            c = self.c.setdefault(tec, {"g": [0.0, 0], "p": [0.0, 0]})
            c[lado][0] = c[lado][0] * 0.995 + sum(v) / len(v); c[lado][1] = round(c[lado][1] * 0.995 + 1, 3)
        for (i, lado), v in por_jog.items():
            p = self.j.get(i)
            if p:
                x = p["bl" + lado]
                x[0] = x[0] * 0.98 + sum(v) / len(v); x[1] = round(x[1] * 0.98 + 1, 3)
        # jogadores
        for i, g in r["jog"].items():
            p = self.j.get(i)
            if not p:
                p = self.j[i] = {"ano": ano, "n": 0, "soma": 0.0, "u": [], "ti": [], "rot": None, "s": [0.0] * 5, "r": [0.0] * 5, "q4n": [0.0, 0.0], "q4b": [0.0, 0.0],
                                 "blg": [0.0, 0], "blp": [0.0, 0], "ret": [0.0, 0.0]}
            if p["ano"] != ano:
                p["prev"] = p["soma"] / p["n"] if p["n"] else p.get("prev", 14.0)
                p.update({"ano": ano, "n": 0, "soma": 0.0})
            m = g["min"]
            p["n"] += 1; p["soma"] += m
            p["u"] = (p["u"] + [round(m, 1)])[-15:]
            p["ti"] = (p["ti"] + [g["tit"]])[-10:]
            p["nome"], p["t"], p["ult"] = g["nome"], g["t"], dia
            for x, v in enumerate((g["pts"], g["reb"], g["ast"], g["tri"], m)):
                p["s"][x] = p["s"][x] * 0.985 + v
                p["r"][x] = p["r"][x] * 0.88 + v
            p["ret"][0] = p["ret"][0] * 0.97 + g["volt"]; p["ret"][1] = p["ret"][1] * 0.97 + g["saiu"]
            ch = "q4b" if g["q4blow"] else "q4n"
            p[ch][0] = p[ch][0] * 0.95 + g["q4"]; p[ch][1] = p[ch][1] * 0.95 + 1
            if p["rot"] is None:
                p["rot"] = [round(x, 3) for x in g["rot"]]
            else:                                                # rotação habitual: só aprende com minutos de jogo aberto
                p["rot"] = [round(v if not ok else v + 0.12 * (x - v), 3) for v, x, ok in zip(p["rot"], g["rot"], g["ok"])]
        self.feitos = max(self.feitos, r["quando"])


def resumo(P, meta, tecnicos):
    """O que o jogo terminado ensina aos perfis. P: Partida; meta: {id, data, ano, times:[{id, ab, pts}], neutro}."""
    dia = dia_jogo(meta["data"])
    fim = max(2880.0, P.fim)
    casa = P.casa
    minutos = [P.margem(60.0 * m + 30) for m in range(48)]
    aberto = [abs(c - f) < 15 or m < 24 for m, (c, f) in enumerate(minutos)]
    m36 = P.margem(2160.0)
    q4blow = abs(m36[0] - m36[1]) >= 15
    jog = {}
    for i, tm in P.time_de.items():
        seg = P.jogado(i, 0, fim)
        if seg <= 0:
            continue
        pt, rb, ast, tri, _ = P.stat(i, 1e9)
        tr = sorted([a, b if b is not None else fim] for a, b in P.trechos.get(i, ()))
        saidas = [b for a, b in tr if 1440 <= b < fim - 1]
        jog[i] = {"nome": P.nome[i], "t": tm, "min": seg / 60, "tit": int(i in P.titular), "pts": pt, "reb": rb, "ast": ast, "tri": tri,
                  "q4": P.jogado(i, 2160, 2880) / 60, "q4blow": q4blow, "saiu": len(saidas), "volt": sum(any(a > b for a, _ in tr) for b in saidas),
                  "rot": [min(1.0, P.jogado(i, 60.0 * m, 60.0 * m + 60) / 60) for m in range(48)], "ok": aberto}
    blow = []
    ab = {t["id"]: t["ab"] for t in meta["times"]}
    for t in PONTOS_CHAVE:
        c, f = P.margem(t)
        if abs(c - f) < 15:
            continue
        for tm in P.times:
            dif = (c - f) if tm == casa else (f - c)
            lado = "g" if dif > 0 else "p"
            tec = tecnicos.de(ab.get(tm), dia)
            princ = sorted((i for i in jog if jog[i]["t"] == tm and P.jogado(i, 0, t) > 0), key=lambda i: -P.jogado(i, 0, t))[:5]
            for i in princ:
                blow.append((f"{int(t)}|{faixa(dif)}|{lado}", lado, P.jogado(i, t, 2880) / (2880 - t), i, tec))
    return {"id": meta["id"], "quando": meta["data"], "dia": str(dia), "ano": meta["ano"], "neutro": meta.get("neutro"), "nota": nota_texto(meta.get("nota")), "times": [{"id": str(x["id"]), "pts": int(x["pts"] or 0), "casa": int(str(x["id"]) == casa)} for x in meta["times"]],
            "jog": jog, "blow": blow, "pos": {i: P.posicao.get(i, "") for i in jog}}


def carregar_tecnicos(caminho):
    with open(caminho, encoding="utf-8") as f:
        return Tecnicos(json.load(f))
