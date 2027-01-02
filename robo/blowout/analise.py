"""BLOWOUT ENGINE - leitura da partida: situação do placar, janelas de substituição e projeção individual de cada jogador."""
import os

from . import atributos as A
from .modelo import Pausa
from .partida import REGULAR, QUARTO, TEMPO, SUBSTITUICAO, segundos
from .perfis import faixa

FAIXA_TXT = {0: "menos de 10", 1: "10 a 14", 2: "15 a 19", 3: "20 a 24", 4: "25 a 29", 5: "30 ou mais"}


try:
    PAUSA = Pausa(os.path.join(os.path.dirname(os.path.abspath(__file__)), "modelos", "pausa.json.gz"))
except (OSError, ValueError, KeyError, EOFError):
    PAUSA = None                                              # sem o arquivo, a foto fica sem a porcentagem e o resto segue igual


def fase_blowout(m, segura, tit_total, resta):
    """Fase do blowout pela CHANCE de a diferença não voltar a menos de 10 (não por um número fixo de pontos)."""
    if m < 10:
        return "normal"
    if resta <= 12 and tit_total <= 2 and segura >= 0.7:
        return "banco em quadra"                              # quase todos os titulares dos dois times já saíram
    return "consolidado" if segura >= 0.75 else "provável" if segura >= 0.5 else "atenção"


def relogio_txt(t):
    if t >= REGULAR:
        return "prorrogação"
    q, s = int(t // QUARTO) + 1, QUARTO - t % QUARTO
    return f"{q}º quarto, {int(s // 60)}:{int(s % 60):02d}"


def pausas(P, t):
    """Tempos restantes de cada time e a próxima pausa obrigatória (regra oficial 2026-27: 1ª bola morta abaixo de 6:59 e de 2:59)."""
    out = {"times": {}}
    per = min(3, int(t // QUARTO))
    pq = QUARTO - t % QUARTO
    ped = [x for x in P.paradas if x[2] == TEMPO and x[0] <= t]
    noq = [x for x in ped if x[0] >= per * QUARTO]
    for tm in P.times:
        usados = P.tempos_usados(tm, t)
        r = max(0, 7 - usados)
        if per == 3:
            r = min(r, max(0, 4 - sum(1 for x in noq if x[3] == tm)))          # no máximo 4 no último quarto
            if pq <= 180:
                r = min(r, 2)                                                  # e 2 nos três minutos finais
        out["times"][tm] = {"restam": r, "usados": usados}
    if t < REGULAR:
        n = len(noq)
        corte = 419 if n == 0 else 179 if n == 1 else None
        if corte is not None:
            falta = pq - corte
            out["obrigatoria"] = {"em": round(max(0.0, falta) / 60, 1), "corte": "6:59" if corte == 419 else "2:59", "aberta": falta <= 0}
        if per < 3:
            out["fim_quarto"] = round(pq / 60, 1)
    out["ultima"] = round((t - max((x[0] for x in ped), default=0)) / 60, 1) if ped else None
    ult = [x for x in P.trocas if x[0] <= t][-6:]
    out["trocas"] = [{"t": relogio_txt(x[0]), "time": x[2], "entra": P.nome.get(x[3], ""), "sai": P.nome.get(x[4], "")} for x in reversed(ult)]
    return out


SAIU_DE_VEZ = ("expulso", "eliminado por faltas")            # não volta mais: nada a projetar


def papel(x, i, P):
    if x["rank"] <= 5 and x["mpg"] >= 26:
        return "principal"
    if i in P.titular:
        return "titular"
    return "reserva" if x["mpg"] >= 15 else "fim de banco"


def tendencia(P, t, lider):
    """Diferença (do ponto de vista de quem lidera agora) minuto a minuto nos últimos 12 minutos, por quarto e as corridas recentes."""
    s = 1 if lider == P.casa else -1
    m = lambda q: s * (lambda z: z[0] - z[1])(P.margem(max(0.0, q)))
    linha = [m(t - 60 * k) for k in range(12, -1, -1) if t - 60 * k >= 0]
    quartos = []
    for q in range(4):
        if t > q * QUARTO:
            a, b = P.margem(q * QUARTO), P.margem(min(t, (q + 1) * QUARTO))
            quartos.append([b[0] - a[0], b[1] - a[1]])
    c0, f0 = P.margem(max(0.0, t - 240))
    c1, f1 = P.margem(t)
    return {"linha": linha, "quartos": quartos, "corrida": [c1 - c0, f1 - f0]}


def poupar(x, p, m, c):
    """Quanto o técnico e o calendário mudam os minutos de um titular em jogo aberto (medido em pesquisa, BLOWOUT.md seção 7.1).
    Devolve (minutos por classe já corrigidos, mudança em minutos). c: pesos do config.json, em parte do tempo restante."""
    if not c or not x["titular"] or x["abs_m"] < c["dif"]:
        return m, 0.0
    esp = sum(a * b for a, b in zip(p, m))
    d = (c["tecnico"] * x["tec"] + c["amanha"] * x["prox_b2b"] + c["ontem"] * x["b2b"]) * x["resta"]
    f = min(1.4, max(0.6, (esp + d) / max(0.05, esp)))
    novo = [min(v * f, max(v, m[-1])) for v in m]
    return novo, sum(a * b for a, b in zip(p, novo)) - esp


def analisar(P, t, pre, mod, minimo=1.0, extra=None, poupa=None):
    """Retrato completo no instante t. extra: {id: aviso} (expulso, lesão). poupa: pesos de técnico e calendário."""
    mede = PAUSA is not None and 1440 <= t < REGULAR           # a chance de sair na pausa foi medida no 3º e no 4º quarto
    t = min(float(t), REGULAR - 1)
    c, f = P.margem(t)
    lider = P.casa if c >= f else P.fora
    g, js = A.retrato(P, t, pre)
    gl = g[lider]
    pl = mod.placar(gl)
    segura = 1 - pl["menos10"] if gl["abs_m"] >= 10 else 0.0
    tit = gl["tit_q"] + gl["tit_adv"]
    jogo = {"placar": [c, f], "dif": abs(c - f), "lider": lider, "resta": round(gl["resta"], 2), "quando": relogio_txt(t), "faixa": FAIXA_TXT[faixa(c - f)], "fase": fase_blowout(gl["abs_m"], segura, tit, gl["resta"]),
            "chances": {"segue_10": round(segura, 3), "menos5": round(pl["menos5"], 3), "virada": round(pl["virada"], 3), **{f"{k}{h}": round(v, 3) for h in ("3", "6") if h in pl for k, v in pl[h].items()}},
            "titulares": {lider: gl["tit_q"], (P.fora if lider == P.casa else P.casa): gl["tit_adv"]}, "ritmo": round(gl["ritmo"] * 48 / 2, 1), "tendencia": tendencia(P, t, lider), "pausas": pausas(P, t), "intervalo": abs(P.margem(1440.0)[0] - P.margem(1440.0)[1]) if t >= 1440 else None}
    out = {}
    for i, x in js.items():
        if x["mpg"] < minimo and x["min_j"] < 1:
            continue
        p, m = mod.minutos(x); m, ajuste = poupar(x, p, m, poupa)
        pn, mn = mod.normal(x)
        esp, nor = sum(a * b for a, b in zip(p, m)), sum(a * b for a, b in zip(pn, mn))
        j = {"nome": P.nome[i], "time": P.time_de[i], "pos": P.posicao.get(i, ""), "papel": papel(x, i, P), "titular": i in P.titular, "em_quadra": bool(x["em_q"]), "min": round(x["min_j"], 1), "media": round(x["mpg"], 1),
             "min5": round(x["m5"], 1), "trecho": round(x["trecho"], 1), "faltas": x["faltas"], "feito": {s: x["at_" + s] for s in A.STATS}, "resta": round(esp, 1), "resta_normal": round(nor, 1),
             "queda": round(1 - esp / nor, 3) if nor > 0.3 else 0.0, "fica_fora": round(mod.fica_fora(x), 3), "lado": "vencendo" if x["margem"] > 0 else "perdendo", "blj": round(x["blj"], 3), "tec": round(x["tec"], 3), "tec_outro": round(pre["_times"][P.fora if P.time_de[i] == P.casa else P.casa]["tec"]["p" if x["margem"] >= 0 else "g"], 3), "ret": round(x["ret"], 2), "ajuste": round(ajuste, 2), "amanha": bool(x["prox_b2b"]), "ontem": bool(x["b2b"])}
        if x["em_q"]:
            ac, med = mod.saida(x)
            j["sai"] = {str(k): round(ac[k], 3) for k in (1, 2, 3, 4, 5)}
            j["sai_em"] = round(med, 1) if med is not None else None
            if mede and j["titular"] and not (extra and extra.get(i) in SAIU_DE_VEZ):
                j["pausa"], j["rot3"] = [round(v, 3) for v in PAUSA.chance(x)], round(x["rot_3"], 1)
        else:
            j["volta"] = round(1 - p[0], 3)
        if j["titular"]:
            j["ult"] = P.ultimos(i, t)
        if extra and i in extra:
            j["aviso"] = extra[i]
            if extra[i] in SAIU_DE_VEZ:
                p, m = [1.0] + [0.0] * (len(p) - 1), m
                j.update({"resta": 0.0, "fica_fora": 1.0, "volta": 0.0})
        j["_x"], j["_p"], j["_m"], j["_pn"], j["_mn"] = x, p, m, pn, mn
        out[i] = j
    return jogo, out
