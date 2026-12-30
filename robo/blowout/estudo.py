"""BLOWOUT ENGINE - estudo noturno (trabalhador separado do motor): põe no banco de dados tudo o que foi gravado na noite, com odds REAIS e
resultado oficial, mede quem erra menos (o modelo ou a casa) e diz o que ainda falta para o método ser considerado provado.

Roda sozinho no GitHub quando a rodada acaba (o motor chama) e, de reserva, toda manhã. Só biblioteca padrão.
Ele não mexe em regra nenhuma, com uma exceção: o PESO da opinião da casa na chance de under, e só quando o ganho estiver provado em partidas
que não foram usadas para escolher o peso. Sem prova, vale o peso do config.json (25%, escolhido em 468 jogos com odds reais).

Uso: python -m blowout.estudo <pasta com os .jsonl.gz> <banco.db> <estudo.json> [--avisar]"""
import glob, gzip, json, math, os, random, sqlite3, sys, time, urllib.request

from . import metodo

ESQUEMA = """
CREATE TABLE IF NOT EXISTS meta(chave TEXT PRIMARY KEY, valor TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS arquivos(nome TEXT PRIMARY KEY, lido INTEGER) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS partidas(jogo TEXT PRIMARY KEY, nome TEXT, dia TEXT, inicio TEXT, fechada INTEGER DEFAULT 0) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS resultados(jogo TEXT, jogador TEXT, pts INTEGER, reb INTEGER, ast INTEGER, tri INTEGER, min REAL, PRIMARY KEY(jogo, jogador)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS momentos(jogo TEXT, q INTEGER, hora INTEGER, pc INTEGER, pf INTEGER, segue10 REAL, fase TEXT, segura TEXT, lida INTEGER, vinha INTEGER, PRIMARY KEY(jogo, q)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS jogadores(jogo TEXT, q INTEGER, jogador TEXT, resta REAL, normal REAL, fica_fora REAL, sai3 REAL, em_quadra INTEGER, jogou REAL, faltas INTEGER, PRIMARY KEY(jogo, q, jogador)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS linhas(jogo TEXT, q INTEGER, casa TEXT, jogador TEXT, stats TEXT, linha REAL, odd REAL, p REAL, p_casa REAL, situacao TEXT, feito REAL, bb INTEGER, p_parelho REAL, alvo INTEGER, PRIMARY KEY(jogo, q, casa, jogador, stats)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS referencia(jogo TEXT, q INTEGER, jogador TEXT, stats TEXT, linha REAL, odd REAL, PRIMARY KEY(jogo, q, jogador, stats)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS sinais(jogo TEXT, chave TEXT, jogador TEXT, nome TEXT, stats TEXT, linha REAL, odd REAL, p REAL, p_casa REAL, ev REAL, classe TEXT, hora INTEGER, dif INTEGER, quando TEXT, final REAL, res TEXT, PRIMARY KEY(jogo, chave)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS multiplas(jogo TEXT, chave TEXT, vez INTEGER, hora INTEGER, q INTEGER, dif INTEGER, odd REAL, p REAL, unidades REAL, res TEXT, lista TEXT, PRIMARY KEY(jogo, chave)) WITHOUT ROWID;
"""
PESOS = [k / 20 for k in range(21)]
CEDO = 15                                                     # diferença no intervalo que faz a casa se preparar para o blowout
MIN_PARTIDAS_PESO = 30                                        # abaixo disso o sorteio por partida (bootstrap) não é confiável
META = {"partidas": 40, "sinais": 100}                        # régua escrita ANTES de haver resultado; só informa, não bloqueia nada
TEMPOS = (("3º quarto", 1440, 2160), ("4º, 12 a 9 min", 2160, 2340), ("4º, 9 a 6 min", 2340, 2520), ("4º, 6 a 3 min", 2520, 2700), ("4º, 3 min finais", 2700, 2881))
FAIXAS = (("menos de 10", 0, 10), ("10 a 14", 10, 15), ("15 a 19", 15, 20), ("20 ou mais", 20, 999))


def abrir(caminho):
    con = sqlite3.connect(caminho)
    con.executescript(ESQUEMA)
    if "lida" not in [c[1] for c in con.execute("PRAGMA table_info(momentos)")]:      # banco feito antes desta coluna
        con.execute("ALTER TABLE momentos ADD COLUMN lida INTEGER")
    if "vinha" not in [c[1] for c in con.execute("PRAGMA table_info(momentos)")]:     # menor vantagem do mesmo time há 4 e há 8 minutos (desde 29/12/2026)
        con.execute("ALTER TABLE momentos ADD COLUMN vinha INTEGER")
    if "p_parelho" not in [c[1] for c in con.execute("PRAGMA table_info(linhas)")]:
        con.execute("ALTER TABLE linhas ADD COLUMN p_parelho REAL")
    if "alvo" not in [c[1] for c in con.execute("PRAGMA table_info(linhas)")]:         # titular de quem está perdendo (desde 29/12/2026)
        con.execute("ALTER TABLE linhas ADD COLUMN alvo INTEGER")
    return con


def guardar(con, nome, L):
    """Um arquivo do motor -> banco. Pode vir em partes (troca de turno); a última parte traz o resultado oficial."""
    c = L[0]; g = str(c["jogo"]); w = con.execute
    w("INSERT OR IGNORE INTO partidas(jogo, nome, dia, inicio) VALUES(?,?,?,?)", (g, c.get("nome"), c.get("dia"), c.get("inicio")))
    for i, o in (c.get("oficial") or {}).items():
        w("INSERT OR REPLACE INTO resultados VALUES(?,?,?,?,?,?,?)", (g, i, o["pts"], o["reb"], o["ast"], o["tri"], o["min"]))
    if c.get("oficial"):
        w("UPDATE partidas SET fechada=1 WHERE jogo=?", (g,))
    for s in c.get("sinais") or []:
        w("INSERT OR REPLACE INTO sinais VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (g, s["chave"], *(s.get(k) for k in ("id", "nome", "stats", "linha", "odd", "p", "p_casa", "ev", "classe", "t", "dif", "quando", "final", "res"))))
    for m in c.get("multiplas") or []:
        w("INSERT OR REPLACE INTO multiplas VALUES(?,?,?,?,?,?,?,?,?,?,?)", (g, m["id"], *(m.get(k) for k in ("vez", "t", "q", "dif", "odd", "p", "unidades", "res")), json.dumps(m.get("lista"), ensure_ascii=False)))
    for m in L[1:]:
        q = m["q"]
        w("INSERT OR REPLACE INTO momentos(jogo, q, hora, pc, pf, segue10, fase, segura, lida, vinha) VALUES(?,?,?,?,?,?,?,?,?,?)", (g, q, m["h"], *m["pl"], m.get("seg"), m.get("fase"), m.get("segura"), m.get("lida"), m.get("vem")))     # lida: a casa respondeu naquele minuto?
        con.executemany("INSERT OR REPLACE INTO jogadores VALUES(?,?,?,?,?,?,?,?,?,?)", [(g, q, i, *v[:7]) for i, v in m["j"].items()])
        con.executemany("INSERT OR REPLACE INTO linhas VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [(g, q, a[9] if len(a) > 9 else "betrebels", *a[:7], a[7] if len(a) > 7 else None, a[8] if len(a) > 8 else None, a[10] if len(a) > 10 else None, a[11] if len(a) > 11 else None) for a in m["l"]])
        con.executemany("INSERT OR REPLACE INTO referencia VALUES(?,?,?,?,?,?)", [(g, q, *r[:4]) for r in m.get("ref") or []])
    w("INSERT OR REPLACE INTO arquivos VALUES(?,?)", (nome, int(time.time())))


def importar(con, pasta):
    """Só o que ainda não está no banco. Arquivo estragado não derruba os outros."""
    ja, novos, ruins = {n for n, in con.execute("SELECT nome FROM arquivos")}, 0, []
    for f in sorted(glob.glob(os.path.join(pasta, "*.jsonl.gz"))):
        n = os.path.basename(f)
        if n in ja:
            continue
        try:
            with gzip.open(f, "rt", encoding="utf-8") as a:
                L = [json.loads(l) for l in a if l.strip()]
            with con:
                guardar(con, n, L)
            novos += 1
        except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError, sqlite3.Error) as x:
            ruins.append(f"{n}: {type(x).__name__}")
    return novos, ruins


# ------------------------------------------------------------------ contas
def logit(p):
    p = min(1 - 1e-4, max(1e-4, p))
    return math.log(p / (1 - p))


def misturar(p, pc, w):
    """chance final com peso w para a opinião da casa (0 = só o modelo, 1 = só a casa)"""
    return 1 / (1 + math.exp(-((1 - w) * logit(p) + w * logit(pc))))


def perda(p, bateu):
    return -math.log(max(1e-4, p if bateu else 1 - p))


def sorteio(por, f, n=600, sem=7):
    """Margem de erro sorteando PARTIDAS inteiras (jogadores da mesma partida ganham e perdem juntos)."""
    ks = list(por)
    if len(ks) < 5:
        return None
    r = random.Random(sem); v = sorted(f([por[ks[r.randrange(len(ks))]] for _ in ks]) for _ in range(n))
    return [round(v[int(.025 * n)], 4), round(v[int(.975 * n) - 1], 4)]


def leituras(con, regra):
    """Linhas reais abertas de partidas encerradas, já com o que aconteceu. Empate com a linha não conta."""
    out = []
    for g, dia, q, casa, i, st, li, odd, p, pc, sit, feito, alvo, a, b, seg, vem, re, no, *of in con.execute(
            "SELECT l.jogo, t.dia, l.q, l.casa, l.jogador, l.stats, l.linha, l.odd, l.p, l.p_casa, l.situacao, l.feito, l.alvo, m.pc, m.pf, m.segue10, m.vinha, j.resta, j.normal, r.pts, r.reb, r.ast, r.tri FROM linhas l"
            " JOIN partidas t ON t.jogo=l.jogo AND t.fechada=1 JOIN momentos m ON m.jogo=l.jogo AND m.q=l.q JOIN resultados r ON r.jogo=l.jogo AND r.jogador=l.jogador"
            " LEFT JOIN jogadores j ON j.jogo=l.jogo AND j.q=l.q AND j.jogador=l.jogador"):
        v = sum(dict(zip(("pts", "reb", "ast", "tri"), of))[s] for s in st.split("+"))
        if v == li or sit in ("a linha já foi batida", "jogador fora da partida", "esperando a estatística") or not 0 < pc < 1:      # na espera, a linha já sabe de um lance que a conta não sabe
            continue
        x = {"g": g, "dia": dia or "", "alvo": alvo, "q": q, "k": (g, casa, i, st), "p": p, "pc": pc, "odd": odd, "bateu": v < li, "dif": abs(a - b), "seg": seg or 0, "vem": vem or 0, "queda": 1 - re / no if re is not None and no and no > .3 else 0.0, "sit": sit}
        if regra(x):
            out.append(x)
    return out


def resumo_zona(L):
    """Cada jogador-mercado conta uma vez só (a média das leituras dele), para 40 leituras da mesma linha não virarem 40 provas."""
    if not L:
        return {"leituras": 0, "mercados": 0, "partidas": 0}
    G = {}
    for x in L:
        G.setdefault(x["k"], []).append(x)
    m = lambda l, f: sum(f(x) for x in l) / len(l)
    por = {}
    for k, l in G.items():
        por.setdefault(k[0], []).append((m(l, lambda x: x["bateu"]), m(l, lambda x: x["p"]), m(l, lambda x: x["pc"]), m(l, lambda x: perda(x["p"], x["bateu"])), m(l, lambda x: perda(x["pc"], x["bateu"]))))
    med = lambda ps, n: sum(v[n] for l in ps for v in l) / sum(len(l) for l in ps)
    T = list(por.values())
    return {"leituras": len(L), "mercados": len(G), "partidas": len(por), "under": round(med(T, 0), 4), "modelo": round(med(T, 1), 4), "casa": round(med(T, 2), 4), "erro_modelo": round(med(T, 3), 4), "erro_casa": round(med(T, 4), 4),
            "vantagem": round(med(T, 4) - med(T, 3), 4), "ic": sorteio(por, lambda ps: med(ps, 4) - med(ps, 3))}


def calibracao(L):
    B = {}
    for x in L:
        B.setdefault(min(9, int(x["p"] * 10)), {}).setdefault(x["k"], []).append(x)
    out = []
    for b in sorted(B):
        G = B[b].values(); m = lambda f: sum(sum(f(x) for x in l) / len(l) for l in G) / len(G)
        out.append([b / 10, len(G), round(m(lambda x: x["p"]), 3), round(m(lambda x: x["pc"]), 3), round(m(lambda x: x["bateu"]), 3)])
    return out


def peso(L, base=0.0):
    """Quanto a opinião da casa deve pesar. base é o peso em uso; outro só entra com partidas suficientes e ganho que não seja acaso.
    O peso que cada partida testa é escolhido SEM ela."""
    G, b0 = {}, min(range(len(PESOS)), key=lambda n: abs(PESOS[n] - base))
    for x in L:
        G.setdefault(x["k"], []).append(x)
    S = {}
    for k, l in G.items():
        s = S.setdefault(k[0], [0.0] * len(PESOS))
        for n, w in enumerate(PESOS):
            s[n] += sum(perda(misturar(x["p"], x["pc"], w), x["bateu"]) for x in l) / len(l)
    if len(S) < 3:
        return {"partidas": len(S), "minimo": MIN_PARTIDAS_PESO, "adotado": False, "valor": base, "base": base}
    T = [sum(s[n] for s in S.values()) for n in range(len(PESOS))]
    por = {}
    for g, s in S.items():
        e = min(range(len(PESOS)), key=lambda n: T[n] - s[n]); por[g] = (s[b0], s[e])
    ganho = lambda l: 1 - sum(b for _, b in l) / sum(a for a, _ in l)
    ic = sorteio(por, ganho); m = PESOS[min(range(len(PESOS)), key=lambda n: T[n])]
    ok = len(S) >= MIN_PARTIDAS_PESO and bool(ic) and ic[0] > 0 and m != PESOS[b0]
    return {"partidas": len(S), "minimo": MIN_PARTIDAS_PESO, "melhor": m, "ganho": round(ganho(list(por.values())), 4), "ic": ic, "adotado": ok, "valor": m if ok else base, "base": base}


def lu(odd, res, u=1.0):
    return u * (odd - 1) if res == "ganhou" else -u if res == "perdeu" else 0.0


def sinais(con, dia=None, desde=""):
    """As individuais que o método mandou, com a odd real que estava na casa (1 unidade em cada)."""
    L = [dict(zip(("g", "dia", "p", "odd", "res"), r)) for r in con.execute("SELECT s.jogo, t.dia, s.p, s.odd, s.res FROM sinais s JOIN partidas t ON t.jogo=s.jogo WHERE s.res IN ('ganhou','perdeu')") if dia in (None, r[1]) and (r[1] or "") >= desde]
    if not L:
        return {"n": 0, "partidas": 0}
    por = {}
    for x in L:
        por.setdefault(x["g"], []).append(lu(x["odd"], x["res"]))
    roi = lambda ps: sum(sum(p) for p in ps) / sum(len(p) for p in ps)
    return {"n": len(L), "partidas": len(por), "acerto": round(sum(x["res"] == "ganhou" for x in L) / len(L), 4), "previsto": round(sum(x["p"] for x in L) / len(L), 4), "odd": round(sum(x["odd"] for x in L) / len(L), 3), "lucro": round(sum(map(sum, por.values())), 2), "retorno": round(roi(list(por.values())), 4), "ic": sorteio(por, roi)}


def multiplas(con, dia=None, desde=""):
    """As múltiplas de cada entrada. A odd é estimada (produto com o desconto que a casa dá em seleções do mesmo jogo), então o lucro também é."""
    L = [r for r in con.execute("SELECT m.jogo, t.dia, m.vez, m.odd, m.p, m.res, m.unidades FROM multiplas m JOIN partidas t ON t.jogo=m.jogo WHERE m.res IN ('ganhou','perdeu')") if dia in (None, r[1]) and (r[1] or "") >= desde]
    return {"n": len(L), "partidas": len({r[0] for r in L}), "ganhou": sum(r[5] == "ganhou" for r in L), "previsto": round(sum(r[4] for r in L) / len(L), 4) if L else None, "lucro": round(sum(lu(r[3], r[5], r[6]) for r in L), 2)}


def um_mercado(con, cfg, dia=None, desde=""):
    """As mesmas múltiplas com um mercado só por jogador (o de mais valor), para comparar com a de todos os mercados, noite a noite."""
    of = {(g, j): v for g, j, *v in con.execute("SELECT jogo, jogador, pts, reb, ast, tri FROM resultados")}; col = ("pts", "reb", "ast", "tri"); n = g1 = 0; lucro = 0.0
    for g, d, un, lista in con.execute("SELECT m.jogo, t.dia, m.unidades, m.lista FROM multiplas m JOIN partidas t ON t.jogo=m.jogo WHERE m.res IN ('ganhou','perdeu')"):
        por = {}
        for x in sorted(json.loads(lista or "null") or [], key=lambda x: -x[4] * x[3]):
            if (g, x[0]) in of:
                por.setdefault(x[0], x)
        L = list(por.values())
        if (d or "") < desde or dia not in (None, d) or len(L) < 2:
            continue
        bate = all(of[g, x[0]][col.index(x[1])] < x[2] for x in L)
        n += 1; g1 += bate; lucro += un * (metodo.odd_junta([(x[0], x[3]) for x in L], cfg) - 1) if bate else -un
    return {"n": n, "ganhou": g1, "lucro": round(lucro, 2)}


def minutos(con):
    """Minutos que faltavam: erro do modelo contra o erro de supor a rotação de um jogo parelho."""
    n = a = b = v = 0.0
    for re, no, jog, mi in con.execute("SELECT j.resta, j.normal, j.jogou, r.min FROM jogadores j JOIN momentos m ON m.jogo=j.jogo AND m.q=j.q JOIN partidas t ON t.jogo=j.jogo AND t.fechada=1 JOIN resultados r ON r.jogo=j.jogo AND r.jogador=j.jogador WHERE abs(m.pc-m.pf)>=10 AND j.normal>=1"):
        real = max(0.0, mi - jog); n += 1; a += abs(re - real); b += abs(no - real); v += re - real
    return {"n": int(n), "erro_modelo": round(a / n, 2), "erro_parelho": round(b / n, 2), "vies": round(v / n, 2)} if n else {"n": 0}


def abertos(con):
    """Até quando a casa deixa linha aberta: média de jogadores com pelo menos um mercado, por momento e diferença. Minuto em que a casa não foi lida não conta."""
    out = []
    for nt, a, b in TEMPOS:
        for nf, c, d in FAIXAS:
            r = con.execute("SELECT count(*), sum((SELECT count(DISTINCT l.jogador) FROM linhas l WHERE l.jogo=m.jogo AND l.q=m.q)), count(DISTINCT m.jogo) FROM momentos m WHERE m.q>=? AND m.q<? AND abs(m.pc-m.pf)>=? AND abs(m.pc-m.pf)<? AND (m.lida=1 OR EXISTS(SELECT 1 FROM linhas l WHERE l.jogo=m.jogo AND l.q=m.q))", (a, b, c, d)).fetchone()
            if r[0]:
                out.append([nt, nf, r[0], round((r[1] or 0) / r[0], 1), r[2]])
    return out


def aperto(con):
    """A casa aperta mais quando a vantagem abre cedo? Com 15+ agora, separa pela diferença no intervalo. Uma média por jogador-mercado.
    aperto = chance que a casa dá ao under menos a chance que ele teria em jogo parelho (0 = linha normal)."""
    S = "SELECT l.jogo g, l.p_casa pc, l.p_parelho pp, abs((SELECT x.pc-x.pf FROM momentos x WHERE x.jogo=l.jogo AND x.q<1560 ORDER BY x.q LIMIT 1)) meio, l.casa||l.jogador||l.stats k FROM linhas l JOIN momentos m ON m.jogo=l.jogo AND m.q=l.q WHERE l.p_parelho IS NOT NULL AND l.situacao!='a linha já foi batida' AND abs(m.pc-m.pf)>=?"
    r = {n: con.execute(f"SELECT count(*), count(DISTINCT g), avg(a) FROM (SELECT g, avg(pc-pp) a FROM ({S}) WHERE {c} GROUP BY g, k)", (CEDO, CEDO)).fetchone() for n, c in (("cedo", "meio>=?"), ("depois", "meio<?"))}
    return {n: {"mercados": v[0], "partidas": v[1], "aperto": round(v[2], 3)} for n, v in r.items() if v[0]}


def medir(con, cfg):
    n = lambda q, *a: con.execute(q, a).fetchone()[0] or 0
    desde = cfg["metodo_desde"]                                # a regra foi escolhida com as noites anteriores: só conta o que veio depois dela
    hora = lambda q, dif, vem: dif >= metodo.precisa(q, cfg) and metodo.janela(q, 1, cfg) and (q < metodo.FIM_3Q or (vem or 0) >= cfg["vinha4"])
    Z = leituras(con, lambda x: x["dia"] >= desde and x["alvo"] and hora(x["q"], x["dif"], x["vem"]))
    aberto = leituras(con, lambda x: x["dif"] >= 10)
    s, mu = sinais(con, desde=desde), multiplas(con, desde=desde); z = resumo_zona(Z); u = con.execute("SELECT max(dia) FROM partidas WHERE fechada=1").fetchone()[0]
    ult = {"dia": u, "partidas": n("SELECT count(*) FROM partidas WHERE dia=? AND fechada=1", u), "abertas": len({g for g, q, dif, vem in con.execute("SELECT m.jogo, m.q, abs(m.pc-m.pf), m.vinha FROM momentos m JOIN partidas t ON t.jogo=m.jogo WHERE t.dia=? AND t.fechada=1", (u,)) if hora(q, dif, vem)}),
           "linhas": n("SELECT count(*) FROM linhas l JOIN partidas t ON t.jogo=l.jogo WHERE t.dia=?", u), "sinais": sinais(con, u, desde), "multiplas": multiplas(con, u, desde)} if u else None
    falta = {"partidas": max(0, META["partidas"] - s["partidas"]), "sinais": max(0, META["sinais"] - s["n"])}
    return {"t": int(time.time()), "desde": desde, "noites": n("SELECT count(DISTINCT dia) FROM partidas WHERE fechada=1 AND dia>=?", desde), "partidas": n("SELECT count(*) FROM partidas WHERE fechada=1"), "linhas": n("SELECT count(*) FROM linhas"),
            "mercados": n("SELECT count(*) FROM (SELECT DISTINCT jogo, casa, jogador, stats FROM linhas)"), "ultima": ult, "zonas": {"parelho": resumo_zona(leituras(con, lambda x: x["dif"] < 10)), "aberto": resumo_zona(aberto), "metodo": z},
            "calibracao": calibracao(Z), "peso": peso([x for x in aberto if x["alvo"] and x["dia"] >= desde], cfg.get("peso_casa") or 0.0), "sinais": s, "multiplas": mu, "um_mercado": um_mercado(con, cfg, desde=desde), "minutos": minutos(con), "abertos": abertos(con), "aperto": aperto(con), "meta": META, "falta": falta,
            "provado": not any(falta.values()) and bool(s.get("ic")) and s["ic"][0] > 0}


def texto(e):
    """Resumo da noite para o Telegram, curto e em português simples."""
    v = lambda x: f"{x * 100:.0f}%"; d = lambda x: ("+" if x > 0 else "−" if x < 0 else "") + f"{abs(x):.1f}u".replace(".", ","); dt = lambda x: f"{x[6:]}/{x[4:6]}"
    u, s, m = e["ultima"], e["sinais"], e["multiplas"]
    def bloco(a, b):
        return [f"Individuais: {round(a['acerto'] * a['n'])} de {a['n']} certas · {d(a['lucro'])}" if a["n"] else "Nenhuma entrada", *([f"Múltiplas: {b['ganhou']} de {b['n']} certas · {d(b['lucro'])}"] if b["n"] else [])]
    L = [f"🧨 <b>BLOWOUT · Noite de {dt(u['dia'])}</b>", f"{u['partidas']} jogo{'s' if u['partidas'] != 1 else ''}, {u['abertas']} na situação do método", *bloco(u["sinais"], u["multiplas"])]
    if s["n"] > u["sinais"]["n"]:
        L += ["", f"<b>Desde {dt(e['desde'])}</b>", *bloco(s, m), f"Acerto das individuais: {v(s['acerto'])} (esperado {v(s['previsto'])})"]
    f = e["falta"]
    return "\n".join(L + ["", "✅ Régua cumprida: lucro fora do acaso com odds reais." if e["provado"] else f"Ainda em teste: faltam {f['partidas']} jogos com entrada para a conta ter peso." if any(f.values()) else "Já há amostra, mas o lucro ainda pode ser acaso."])


def avisar(t):
    tk, chat = os.environ.get("TELEGRAM_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tk or not chat:
        return False
    req = urllib.request.Request(f"https://api.telegram.org/bot{tk}/sendMessage", data=json.dumps({"chat_id": chat, "text": t, "parse_mode": "HTML", "disable_notification": True}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20):
        return True


def principal(pasta, banco, saida, manda=False):
    con = abrir(banco)
    novos, ruins = importar(con, pasta)
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    e = medir(con, cfg); e["arquivos"] = {"novos": novos, "ruins": ruins}
    con.execute("VACUUM"); e["banco_mb"] = round(os.path.getsize(banco) / 1e6, 2)
    with open(saida + ".tmp", "w", encoding="utf-8") as f:
        json.dump(e, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(saida + ".tmp", saida)
    print(f"{novos} arquivos novos, {len(ruins)} com problema {ruins[:3]} | {e['partidas']} partidas, {e['linhas']} linhas, banco {e['banco_mb']} MB")
    if e["ultima"]:
        t = texto(e); print(t)
        ja = con.execute("SELECT valor FROM meta WHERE chave='avisado'").fetchone()
        if manda and (not ja or ja[0] < e["ultima"]["dia"]) and avisar(t):
            with con:
                con.execute("INSERT OR REPLACE INTO meta VALUES('avisado', ?)", (e["ultima"]["dia"],))
            print("resumo enviado")
    con.close()
    return e


if __name__ == "__main__":
    a = [x for x in sys.argv[1:] if not x.startswith("--")]
    principal(a[0], a[1], a[2], "--avisar" in sys.argv)
