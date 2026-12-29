"""BLOWOUT ENGINE - unidades, chance conjunta da múltipla, exposição e resultado.

Unidade é medida de exposição para análise e acompanhamento. Este módulo PREPARA entradas e calcula resultados; ele não faz aposta nenhuma.
Tudo o que é número vem da configuração (config.json, que o painel pode alterar), nada fica fixo aqui."""
import math, time
from statistics import NormalDist

N = NormalDist()
NOS = [N.inv_cdf((k + 0.5) / 21) for k in range(21)]          # integração simples dos fatores comuns


def conjunta(pernas, rho_time, rho_jogo):
    """Chance de TODAS as pernas baterem. pernas: [(p, partida, time)].
    Pernas da mesma partida dependem do mesmo blowout: entram com correlação (medida no histórico); partidas diferentes são independentes."""
    a, b = math.sqrt(max(0.0, rho_jogo)), math.sqrt(max(0.0, rho_time - rho_jogo))
    c = math.sqrt(max(1e-6, 1 - a * a - b * b))
    tot = 1.0
    por_jogo = {}
    for p, g, t in pernas:
        por_jogo.setdefault(g, {}).setdefault(t, []).append(N.inv_cdf(min(1 - 1e-6, max(1e-6, p))))
    for times in por_jogo.values():
        if sum(len(v) for v in times.values()) == 1:
            tot *= N.cdf(next(iter(times.values()))[0])
            continue
        s = 0.0
        for g in NOS:
            q = 1.0
            for zs in times.values():
                if len(zs) == 1:
                    cc = math.sqrt(max(1e-6, 1 - a * a))
                    q *= N.cdf((zs[0] + a * g) / cc)
                else:
                    q *= sum(math.prod(N.cdf((z + a * g + b * h) / c) for z in zs) for h in NOS) / len(NOS)
            s += q
        tot *= s / len(NOS)
    return tot


def _num(v, padrao, lo, hi):
    try:
        v = float(v)
        return min(hi, max(lo, v)) if v == v else padrao
    except (TypeError, ValueError):
        return padrao


# o que o painel pode mudar, com os limites de sanidade
LIMITES = {"unidade_ind": (0, 20), "unidade_mult": (0.05, 20), "valor_unidade": (0, 100000), "dif_entrada": (8, 30), "max_entradas": (1, 4), "max_entradas4": (0, 2), "min_jogadores": (2, 5)}


def configurar(padrao, minha):
    """Configuração do painel por cima da padrão (valor estranho é ignorado; chave que não existe mais, também)."""
    c = dict(padrao)
    for k, (lo, hi) in LIMITES.items():
        if k in (minha or {}):
            c[k] = _num(minha[k], padrao.get(k), lo, hi)
    for k in ("dif_entrada", "max_entradas", "max_entradas4", "min_jogadores"):
        c[k] = int(c[k])
    if "telegram" in (minha or {}):
        c["telegram"] = bool(minha["telegram"])
    return c


def retorno(e):
    """lucro potencial em unidades"""
    return e["unidades"] * (e["odd"] - 1)


def lucro(e):
    r = e.get("res")
    return e["unidades"] * (e["odd"] - 1) if r == "ganhou" else -e["unidades"] if r == "perdeu" else 0.0


def liquidar_multipla(pernas):
    """[(resultado, odd)] -> (resultado, odd final). Perna devolvida/anulada vale odd 1."""
    if any(r == "perdeu" for r, _ in pernas):
        return "perdeu", math.prod(o for _, o in pernas)
    if any(r not in ("ganhou", "devolvida", "anulada") for r, _ in pernas):
        return None, None
    o = math.prod(o if r == "ganhou" else 1.0 for r, o in pernas)
    return ("ganhou" if o > 1 else "devolvida"), o


def exposicao(entradas, dia=None):
    """Exposição por partida, no dia e em aberto; retorno potencial e resultado. Entradas: dicts com tipo, jogos, unidades, odd, res, dia."""
    L = [e for e in entradas if dia is None or e["dia"] == dia]
    ind, mul = [e for e in L if e["tipo"] == "individual"], [e for e in L if e["tipo"] == "multipla"]
    ab = [e for e in L if not e.get("res")]
    por = {}
    for e in ab:
        for g in set(e["jogos"]):                              # a múltipla pesa inteira em cada partida de que depende
            por[g] = por.get(g, 0) + e["unidades"]
    r = lambda l: {"n": len(l), "unidades": round(sum(e["unidades"] for e in l), 2), "abertas": round(sum(e["unidades"] for e in l if not e.get("res")), 2), "retorno_potencial": round(sum(retorno(e) for e in l if not e.get("res")), 2),
                   "ganhou": sum(e.get("res") == "ganhou" for e in l), "perdeu": sum(e.get("res") == "perdeu" for e in l), "lucro": round(sum(lucro(e) for e in l), 2)}
    i, m = r(ind), r(mul)
    return {"individuais": i, "multiplas": m, "total": {k: round(i[k] + m[k], 2) for k in i}, "por_partida": {g: round(v, 2) for g, v in por.items()}}


def curva(entradas):
    """resultado acumulado e maior queda (em unidades), na ordem em que foram decididas"""
    ac, pico, queda, l = 0.0, 0.0, 0.0, []
    for e in sorted((e for e in entradas if e.get("res")), key=lambda e: e.get("fim", 0)):
        ac += lucro(e); pico = max(pico, ac); queda = max(queda, pico - ac); l.append(round(ac, 2))
    return {"acumulado": round(ac, 2), "maior_queda": round(queda, 2), "pontos": l[-300:]}
