"""BLOWOUT ENGINE - atributos de cada jogador em um instante da partida (mesma conta no treino e ao vivo)."""
from .partida import REGULAR, QUARTO, TEMPO
from .perfis import nota_texto

# ordem fixa: o modelo foi treinado com estas colunas nesta ordem
JOGO = ["resta", "margem", "abs_m", "d2", "d4", "d8", "max_m", "ritmo", "tit_q", "tit_adv", "princ_fora", "princ_fora_adv", "tempos", "tempos_adv", "ate_obrig", "parada_ha",
        "elo_dif", "vit", "vit_adv", "n_time", "b2b", "j4", "j6", "desc", "prox_b2b", "casa", "playoff", "tec", "tec_n", "m_resta",
        "fundo", "fundo_adv", "viagem", "copa"]
JOGADOR = ["em_q", "trecho", "min_j", "min_4q", "faltas", "titular", "ent", "mpg", "m5", "m15", "dif_min", "rot_resta", "rot_3", "rot_ja", "q4n", "q4b", "blj", "nbl", "ret", "rank", "min_norm", "n_j",
           "idade", "pos", "parado"]
BASE = JOGO + JOGADOR
STATS = ["pts", "reb", "ast", "tri"]
PROD = [f"{k}_{s}" for k in ("at", "r", "rr", "h") for s in STATS]      # já feito hoje · taxa habitual · taxa recente · taxa de hoje (por 36 min)
COLUNAS = BASE + PROD
# o que é igual em todas as linhas do mesmo jogo (ou muda devagar) entra arredondado: com valores exatos o modelo decora jogos em vez de aprender o padrão
PASSO = {"elo_dif": 60, "vit": .1, "vit_adv": .1, "n_time": 15, "tec": .03, "tec_n": 10, "mpg": 2, "m5": 3, "m15": 3, "q4n": 1, "q4b": 1, "blj": .04, "nbl": 3, "ret": .08,
         "idade": 3, "parado": 3, "n_j": 10, "ritmo": .2, "max_m": 3}


def vetor(x, colunas):
    """Valores na ordem do modelo, já arredondados como no treino."""
    return [round(x[c] / PASSO[c]) * PASSO[c] if c in PASSO else x[c] for c in colunas]


def rotacao(rot, mpg):
    """Curva habitual por minuto; quem não tem histórico ganha uma curva plana do tamanho da sua minutagem."""
    return rot if rot else [min(1.0, mpg / 48)] * 48


def soma_rot(rot, a, b):
    """Minutos habituais entre os instantes a e b (segundos)."""
    a, b, s = max(0.0, a) / 60, min(REGULAR, b) / 60, 0.0
    m = int(a)
    while m < b and m < 48:
        s += rot[m] * max(0.0, min(b, m + 1) - max(a, m))
        m += 1
    return s


def do_time(P, t, tm, pre):
    """Valores do time tm no instante t (margem sempre do ponto de vista dele)."""
    adv = P.fora if tm == P.casa else P.casa
    s = 1 if tm == P.casa else -1
    m = lambda x: s * (lambda p: p[0] - p[1])(P.margem(max(0.0, x)))
    ag = m(t)
    c, f = P.margem(t)
    resta = max(0.0, REGULAR - t)
    pq = QUARTO - (t % QUARTO) if t < REGULAR else 0.0       # segundos até o fim do quarto
    per = int(min(3, t // QUARTO))
    paradas_q = [x for x in P.paradas if x[2] == TEMPO and per * QUARTO <= x[0] <= t]
    n_obr = len(paradas_q)                                    # a pausa obrigatória vem na 1ª bola morta abaixo de 6:59 e de 2:59 se ninguém pediu tempo antes
    ate = pq - 419 if n_obr == 0 and pq > 419 else 0.0 if n_obr == 0 else (pq - 179 if n_obr == 1 and pq > 179 else 0.0 if n_obr == 1 and pq <= 179 else 720.0)
    ult = max((x[0] for x in P.paradas if x[0] <= t), default=0.0)
    ult = max(ult, per * QUARTO)
    princ = lambda x: [i for i in sorted((i for i in P.time_de if P.time_de[i] == x and P.jogado(i, 0, t) > 0), key=lambda i: -pre[i]["mpg"])[:5]]
    mx = 0
    for q, a, b in P.placar:
        if q > t:
            break
        d = s * (a - b)
        if abs(d) > abs(mx):
            mx = d
    A, B = pre["_times"][tm], pre["_times"][adv]
    lado = "g" if ag >= 0 else "p"
    fundo = lambda y: sum(1 for i in P.time_de if P.time_de[i] == y and i in pre and pre[i]["mpg"] < 15 and P.em_quadra(i, t))   # reservas de pouca minutagem em quadra
    return {"fundo": fundo(tm), "fundo_adv": fundo(adv), "viagem": min(8, A["viagem"]), "copa": pre["_copa"], "resta": resta / 60, "margem": ag, "abs_m": abs(ag), "d2": ag - m(t - 120), "d4": ag - m(t - 240), "d8": ag - m(t - 480), "max_m": mx, "ritmo": (c + f) / max(1.0, t / 60),
            "tit_q": sum(1 for i in P.titular if P.time_de[i] == tm and P.em_quadra(i, t)), "tit_adv": sum(1 for i in P.titular if P.time_de[i] == adv and P.em_quadra(i, t)),
            "princ_fora": sum(1 for i in princ(tm) if not P.em_quadra(i, t)), "princ_fora_adv": sum(1 for i in princ(adv) if not P.em_quadra(i, t)),
            "tempos": 7 - P.tempos_usados(tm, t), "tempos_adv": 7 - P.tempos_usados(adv, t), "ate_obrig": ate / 60, "parada_ha": (t - ult) / 60,
            "elo_dif": A["elo"] - B["elo"], "vit": A["vit"], "vit_adv": B["vit"], "n_time": A["n"], "b2b": A["b2b"], "j4": A["j4"], "j6": A["j6"], "desc": A["desc"], "prox_b2b": A.get("prox", 0),
            "casa": int(tm == P.casa), "playoff": pre["_playoff"], "tec": A["tec"][lado], "tec_n": A["tec"]["n" + lado],
            "m_resta": abs(ag) / max(0.5, (resta / 60) ** 0.5)}


def do_jogador(P, t, i, g, pre, ranks):
    x = pre[i]
    dentro = P.em_quadra(i, t)
    tr = P.trechos.get(i, [])
    ult = max([a for a, b in tr if a <= t] + [b for a, b in tr if b is not None and b <= t] + [0.0])
    jog = P.jogado(i, 0, t) / 60
    rot = rotacao(x["rot"], x["mpg"])
    *feito, fl = P.stat(i, t)
    r, rr = x["por36"], x["por36r"]
    lado = "blg" if g["margem"] >= 0 else "blp"
    k = 12.0                                                  # taxa de hoje, puxada para a habitual (12 minutos de crença)
    hoje = [(v + r[n] / 36 * k) / (jog + k) * 36 for n, v in enumerate(feito)]
    d = {"em_q": int(dentro), "trecho": (t - ult) / 60, "min_j": jog, "min_4q": P.jogado(i, 2160, t) / 60 if t > 2160 else 0.0, "faltas": fl, "titular": int(i in P.titular),
         "ent": sum(1 for a, b in tr if a <= t), "mpg": x["mpg"], "m5": x["m5"], "m15": x["m15"], "dif_min": jog - soma_rot(rot, 0, t), "rot_resta": soma_rot(rot, t, REGULAR),
         "rot_3": soma_rot(rot, t, t + 180), "rot_ja": rot[min(47, int(t // 60))], "q4n": x["q4n"], "q4b": x["q4b"], "blj": x[lado], "nbl": x["nbl"], "ret": x["ret"], "rank": ranks[i],
         "min_norm": max(0.0, x["mpg"] - jog), "n_j": x["n"], "idade": x["idade"], "pos": x["pos"], "parado": x["parado"]}
    for n, s in enumerate(STATS):
        d["at_" + s], d["r_" + s], d["rr_" + s], d["h_" + s] = feito[n], r[n], rr[n], hoje[n]
    return d


def retrato(P, t, pre):
    """Todos os jogadores que já entraram na partida, com os atributos no instante t. Devolve (times, {id: atributos})."""
    g = {tm: do_time(P, t, tm, pre) for tm in P.times}
    out = {}
    for tm in P.times:
        ativos = [i for i in P.time_de if P.time_de[i] == tm and P.jogado(i, 0, t) > 0]
        ordem = sorted(ativos, key=lambda i: -pre[i]["mpg"])
        ranks = {i: n + 1 for n, i in enumerate(ordem)}
        for i in ativos:
            out[i] = {**g[tm], **do_jogador(P, t, i, g[tm], pre, ranks)}
    return g, out


def pre_jogo(P, perfis, meta, tecnicos, dia, proximos=()):
    """O que se sabe ANTES da bola subir: perfis dos jogadores, força dos times, calendário e treinadores."""
    pre = {i: perfis.jogador(i, meta["ano"], P.posicao.get(i, ""), dia) for i in P.time_de}
    ab = {str(x["id"]): x["ab"] for x in meta["times"]}
    pre["_times"] = {}
    for tm in P.times:
        x = perfis.time(tm, meta["ano"], dia)
        nome = tecnicos.de(ab.get(tm), dia)
        pre["_times"][tm] = {**x, "tec": perfis.tecnico(nome), "tecnico": nome, "prox": int(tm in proximos)}
    pre["_playoff"] = int(meta.get("tipo") == 3)
    pre["_copa"] = int("Cup" in nota_texto(meta.get("nota")))      # na Copa NBA o saldo de pontos desempata a fase de grupos
    return pre
