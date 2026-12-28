"""BLOWOUT ENGINE - entradas individuais, múltiplas complementares e controle de exposição.

Unidade é medida de exposição para análise e acompanhamento. Este módulo PREPARA entradas e calcula resultados; ele não faz aposta nenhuma.
Tudo o que é número vem da configuração (config.json, que o painel pode alterar), nada fica fixo aqui."""
import itertools, math, time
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


LIMITES = {"unidade_ind": (0, 20), "unidade_mult": (0, 20), "valor_unidade": (0, 100000), "max_pernas": (2, 6), "max_multiplas": (0, 20), "perna_min": (0.5, 0.95), "mult_p_min": (0.05, 0.95), "mult_ev_min": (-0.5, 2),
           "p_min": (0.5, 0.95), "p_alta": (0.5, 0.97), "p_muito_alta": (0.5, 0.99), "ev_min": (-0.2, 1), "dif_min": (5, 40), "dif_min_3q": (5, 40), "segura_min": (0, 0.99), "queda_min": (0, 0.9)}


def configurar(padrao, minha):
    """Configuração do painel por cima da padrão, com limites de sanidade (valor estranho é ignorado)."""
    c = dict(padrao)
    for k, (lo, hi) in LIMITES.items():
        if k in (minha or {}):
            c[k] = _num(minha[k], padrao.get(k), lo, hi)
    for k in ("max_pernas", "max_multiplas"):
        c[k] = int(c[k])
    for k in ("telegram", "mult_mesma_partida"):
        if k in (minha or {}):
            c[k] = bool(minha[k])
    if (minha or {}).get("abrir_em") in [padrao["casas"][0]["nome"], *(m["nome"] for m in padrao.get("espelhos") or [])] if padrao.get("casas") else False:
        c["abrir_em"] = minha["abrir_em"]
    if (minha or {}).get("classe_min") in ("Média", "Alta", "Muito alta"):
        c["classe_min"] = minha["classe_min"]
    return c


def perna(s, mesma, minimo=0.0):
    """A seleção que entra na múltipla. Em partidas diferentes é a própria do sinal. Na mesma partida a casa só junta o que está em "Criar Aposta":
    se o mercado do sinal não serve (os combos não entram), vale o melhor mercado compatível do mesmo jogador, se houver."""
    if s["p_agora"] >= minimo and (not mesma or s.get("bb", True)):
        return {"id": s["id"], "ch": s["ch"], "jogador": s.get("nome", ""), "jogo": s["ev_id"], "stats": s.get("stats"), "mercado": s.get("mercado"), "linha": s.get("linha_agora"), "odd": s["odd_agora"], "p": s["p_agora"], "trocada": False}
    return {"id": s["id"], "ch": s["ch"], "jogador": s.get("nome", ""), "jogo": s["ev_id"], **s["alt"], "trocada": True} if mesma and s.get("alt") else None


def multiplas(sinais, cfg, ja=()):
    """Monta as múltiplas complementares com os sinais ATIVOS agora. Não força: sem pernas de qualidade e compatíveis, não há múltipla.
    ja: conjuntos de jogadores que já estão em outra múltipla da noite."""
    pm = cfg.get("perna_min", 0.65)                            # a perna tem a sua própria régua: a individual pode exigir mais
    bons = [s for s in sinais if s["estado"] == "ativo" and (s["p_agora"] >= pm or s.get("alt")) and not s.get("sumiu")]
    bons.sort(key=lambda s: -s["p_agora"])
    out = []
    for casa in sorted({s["casa"] for s in bons}):
        L = [s for s in bons if s["casa"] == casa][:8]
        for k in range(2, cfg["max_pernas"] + 1):
            for c in itertools.combinations(L, k):
                if len({s["id"] for s in c}) < k:
                    continue
                n = len({s["ev_id"] for s in c})
                mesma = n == 1
                if 1 < n < k or (mesma and not cfg["mult_mesma_partida"]):  # ou tudo da mesma partida (Criar Aposta), ou uma perna por partida (cupom comum)
                    continue
                sel = [perna(s, mesma, pm) for s in c]
                if not all(sel):
                    continue
                p = conjunta([(x["p"], s["ev_id"], s["time"]) for x, s in zip(sel, c)], cfg["rho_time"], cfg["rho_jogo"])
                prod = math.prod(x["odd"] for x in sel)
                odd = prod * (1 - cfg["desconto_mesma_partida"]) if mesma else prod      # na mesma partida a casa paga menos que o produto: estimativa conservadora
                ev = p * odd - 1
                if p < cfg["mult_p_min"] or ev < cfg["mult_ev_min"]:
                    continue
                out.append({"pernas": [s["ch"] for s in c], "sel": sel, "ids": sorted(s["id"] for s in c), "casa": casa, "mesma": mesma, "p": round(p, 4), "odd_produto": round(prod, 2), "odd": round(odd, 2), "odd_min": max(1.01, round((1 + cfg["mult_ev_min"]) / p, 2)), "ev": round(ev, 4)})
    out.sort(key=lambda m: -(m["p"] * m["ev"]))
    esc, usados = [], [set(x) for x in ja]
    for m in out:
        s = set(m["ids"])
        if any(s & u for u in usados):                         # cada jogador entra em uma múltipla só: a exposição fica menor que a das individuais
            continue
        esc.append(m); usados.append(s)
    return esc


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
