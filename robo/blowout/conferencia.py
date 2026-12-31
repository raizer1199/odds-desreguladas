"""BLOWOUT ENGINE - a conferência de cada jogo depois da rodada (pedido do dono do projeto em 31/12/2026).

Responde, para TODO jogo da noite, com ou sem entrada:
  teve blowout? os titulares de quem perdia foram poupados? a que horas saíram de vez?
  se teve entrada, por que não bateu? se não teve, por que não?
  olhando depois, a que horas a múltipla do método teria batido?

Só explica o que já aconteceu: nada aqui decide entrada. A última resposta é dada com o jogo encerrado, então ela serve para estudo, nunca como promessa.
Régua: vantagem de 13 ou mais do intervalo em diante; poupados = 3 titulares de quem perdia fora de vez, faltando 3 minutos ou mais e perdendo por 10 ou mais."""
from .analise import relogio_txt
from .fontes import NOME_STAT
from .metodo import COMBINA, FIM_3Q, FIM_4Q, SEGURA, nota

ABRIU, POUPOU, QUANTOS, SOBRA, CEDO = 13, 10, 3, 180, 360
PEDACOS = ((1440, "começo do 3º"), (1800, "meio do 3º"), (1980, "fim do 3º"), (2160, "4º quarto"))      # 12:00 a 6:00, 6:00 a 3:00, 3:00 a 0:00


def hora(q):
    """'9:16 do 3º quarto'"""
    a, _, b = relogio_txt(q).partition(", ")
    return f"{b} do {a}" if b else a


def pedaco(q):
    """em que parte do jogo cai o instante q (0 a 3, na ordem de PEDACOS)"""
    return max((k for k, (de, _) in enumerate(PEDACOS) if q >= de), default=0)


def retrato(q, dif, porque, av, alvo, cfg, joga=None):
    """O que o robô via neste minuto, enxuto: [instante, vantagem, por que não entrou, as seleções que o método juntaria, quanto do normal os titulares de quem perde ainda deviam jogar]. Guardado para a conferência do fim da noite."""
    boas = sorted((a for a in av if a["id"] in alvo and nota(a, cfg, q, cfg["ev_junto"]) is not None), key=lambda a: -a["ev"])[:cfg["max_pernas"]]
    return [round(q), dif, porque, [[a["id"], a["stats"], a["linha"], a["odd"]] for a in boas], joga if joga is None else round(joga, 2)]


def saidas(P, perde):
    """[(quando saiu de vez, nome)] dos titulares de quem perdia, em ordem; quem ficou até o fim leva o fim do jogo. Quem saiu com 6 faltas não foi poupado: fica de fora."""
    out = []
    for i in P.titular:
        if P.time_de[i] == perde and P.stat(i, 1e9)[4] < 6:
            out.append((max((P.fim if b is None else b for _, b in P.trechos.get(i, ())), default=0.0), P.nome[i]))
    return sorted(out)


def passou(P, i, stats, linha):
    """o instante em que o jogador passou da linha (None: não passou)"""
    d = {"pts": P.pontos, "reb": P.rebotes, "ast": P.assist, "tri": P.triplos}; n = 0
    for t, v in sorted((t, v) for s in stats.split("+") for t, v in d[s].get(i, ())):
        n += v
        if n > linha:
            return t
    return None


def _porque(R, cfg, conf):
    """Por que não teve entrada: os dois motivos que mais seguraram, na ordem em que apareceram, enquanto a vantagem estava aberta e os titulares ainda não tinham saído."""
    lim = min(FIM_4Q - 60 * cfg["janela4_ate"], conf or 9e9)
    L = [r for r in R if r[1] >= ABRIU and r[0] <= lim]
    if not L:
        return "a vantagem só abriu quando já não dava mais tempo" if any(r[1] >= ABRIU for r in R) else "a vantagem só encostou em 13 por um instante" if R else "o robô não acompanhou a hora em que a vantagem abriu"
    n = {}
    for q, dif, m, *_ in L:
        k = ("fim3" if FIM_3Q - 60 * cfg["janela_ate"] < q < FIM_3Q else "hora") if m == "fora da hora" else "vant" if m.startswith("vantagem abaixo") else "poucos" if "com linha boa" in m else "valor" if "com valor na odd" in m or "não paga o risco" in m else "atraso" if "estatística" in m or "atrás" in m else "agora" if m == "a vantagem só abriu agora" else "outro"
        n.setdefault(k, []).append((q, dif, m))
    dois = sorted(sorted(n, key=lambda k: (k == "outro", -len(n[k])))[:2], key=lambda k: n[k][0][0])
    return "; depois, ".join(_motivo(k, *n[k][0]) for k in dois)


def _motivo(k, q, dif, m):
    return {"fim3": f"a vantagem estava em {dif} nos 3 minutos finais do 3º quarto, e a regra de hoje não começa nessa hora",
            "hora": "a vantagem abriu fora da hora em que a regra começa",
            "vant": f"a vantagem era de {dif} aos {hora(q)} e nessa hora a regra pede {m.split()[-1]}",
            "poucos": "a casa tinha poucos titulares com linha boa aberta",
            "valor": "as odds da casa não compensavam",
            "atraso": "a estatística estava atrasada em relação à casa",
            "agora": "a vantagem só abriu no 4º quarto",
            "outro": m or "nenhuma leitura completa nessa hora"}[k]


def _caiu(P, m, conf):
    """Por que esta múltipla não bateu: quem passou da linha e se foi antes de os titulares saírem."""
    L = sorted(((t, x) for x in m["lista"] if x.get("res") == "perdeu" for t in [passou(P, x["id"], x["stats"], x["linha"])] if t is not None), key=lambda z: z[0])
    if not L:
        return ""
    t, x = L[0]; n = sum(y.get("res") == "perdeu" for y in m["lista"])
    return f"{x['jogador']} passou da linha de {str(x['linha']).replace('.', ',')} {NOME_STAT.get(x['stats'], x['stats']).lower()} (aos {hora(t)}" + (f", antes de {'eles' if conf else 'os titulares'} saírem" if conf and t <= conf else "") + ")" + (f" e mais {n - 1} {'seleção caiu' if n == 2 else 'seleções caíram'}" if n > 1 else "")


def _depois(P, R, cfg):
    """Vendo depois: em que pedaços do jogo a múltipla do método teria batido? Devolve ([[pedaço, retratos, quantos bateriam]], o melhor momento)."""
    c, melhor = {}, None
    for q, dif, _, boas, *_ in R:
        if dif < ABRIU or q > FIM_4Q - 60 * cfg["janela4_ate"] or len({b[0] for b in boas}) < cfg["min_jogadores"]:
            continue
        ok = all(i in P.time_de and sum(P.stat(i, 1e9)[COMBINA.index(s)] for s in st.split("+")) < linha for i, st, linha, _ in boas)
        x = c.setdefault(pedaco(q), [0, 0]); x[0] += 1; x[1] += ok
        if ok and (melhor is None or len(boas) > melhor[1]):
            melhor = [round(q), len(boas), hora(q)]
    return [[k, *v] for k, v in sorted(c.items())], melhor


def sinais(R, tec=None):
    """O que se via no fim do 3º quarto (ou na primeira hora com 13+, se abriu depois): vantagem, minutos que os titulares ainda deviam jogar e o costume do técnico."""
    L = [r for r in R if r[1] >= ABRIU]; r = max((r for r in L if r[0] <= FIM_3Q + 30), key=lambda r: r[0], default=L[0] if L else None)
    if r is None:
        return ""
    j = r[4] if len(r) > 4 else None
    p = [f"perdendo por {r[1]}", *([f"titulares deviam jogar {100 * j:.0f}% do normal"] if j is not None else []),
         *([f"técnico {tec[0]} {'poupa cedo' if tec[1] <= -SEGURA else 'segura os titulares' if tec[1] >= SEGURA else '(neutro)'}"] if tec else [])]
    return f"O que se via aos {hora(r[0])}: " + ", ".join(p)


def conferir(P, times, cfg, mul=(), R=(), tec=None):
    """O veredito de um jogo encerrado. times: [{id, ab, casa}]; mul: as múltiplas que saíram nele; R: os retratos (retrato); tec: {time: (técnico, quanto ele muda os minutos dos titulares quando perde)}. Devolve um resumo pronto para o site e o Telegram."""
    ab = {str(t["id"]): t["ab"] for t in times}; fim = min(P.fim, FIM_4Q)
    lid = lambda t: (lambda c, f: c - f)(*P.margem(t))
    pts = sorted({1440.0, float(fim), *(t for t, *_ in P.placar if 1440 <= t <= fim)})
    pico = max(pts, key=lambda t: abs(lid(t))); s = 1 if lid(pico) > 0 else -1; maior = abs(lid(pico)); perde = P.fora if s > 0 else P.casa
    c, f = P.margem(1e9)
    x = {"placar": f"{ab[P.fora]} {f} x {c} {ab[P.casa]}", "perde": ab[perde], "maior": maior, "quando": hora(pico), "fim3": s * lid(FIM_3Q), "n": len(mul), "bateu": sum(m.get("res") == "ganhou" for m in mul)}
    S = saidas(P, perde) if maior >= ABRIU else []; fora = [(t, n) for t, n in S if t < fim - 1 and s * lid(t) >= POUPOU]
    conf = fora[QUANTOS - 1][0] if len(fora) >= QUANTOS and FIM_4Q - fora[QUANTOS - 1][0] >= SOBRA else None
    if conf is not None:
        x["tipo"] = "poupou"; x["cedo"] = FIM_4Q - conf >= CEDO
        x["sairam"] = [len([1 for t, _ in fora if FIM_4Q - t >= SOBRA]), len(S), hora(conf)]; x["conf"] = round(conf)
    elif maior < ABRIU:
        x["tipo"] = "nao"
    else:
        menor = min((s * lid(t) for t in pts if t >= pico), default=maior)
        x["tipo"] = "apertou" if menor < POUPOU else "segurou"
        x["menor"] = menor
        x["sairam"] = [len([1 for t, _ in fora if FIM_4Q - t >= SOBRA]), len(S), hora(fora[QUANTOS - 1][0]) if len(fora) >= QUANTOS else ""]      # a hora só existe quando pouparam tarde demais para valer
    if x["tipo"] != "nao":
        if not mul:
            x["porque"] = _porque(R, cfg, conf)
        elif x["bateu"] < len(mul):
            x["porque"] = next((z for m in reversed(mul) if m.get("res") == "perdeu" for z in [_caiu(P, m, conf)] if z), "")
        x["vis"] = sinais(R, (tec or {}).get(str(perde)))
        x["horas"], x["melhor"] = _depois(P, R, cfg)
    x["titulo"], x["frases"] = titulo(x), detalhe(x)           # as mesmas frases no Telegram e no site
    return x


def titulo(x):
    """o veredito em poucas palavras"""
    if x["tipo"] == "poupou":
        return f"Blowout confirmado: {x['sairam'][0]} de {x['sairam'][1]} titulares poupados"
    if x["tipo"] == "apertou":
        return "Abriu, mas apertou" if x["menor"] > 0 else "Abriu, mas quem perdia empatou ou virou"
    if x["tipo"] == "segurou":
        return "Foi blowout, mas pouparam os titulares só no fim" if x["sairam"][2] else f"Foi blowout, mas só pouparam {x['sairam'][0]} de {x['sairam'][1]} titulares" if x["sairam"][0] else "Foi blowout, mas não pouparam os titulares"
    return "Sem blowout"


def detalhe(x):
    """as frases que explicam o veredito, na ordem de leitura"""
    if x["tipo"] == "nao":
        return []
    L = [f"{x['perde']} chegou a perder por {x['maior']} (aos {x['quando']})" + (f"; aos {x['sairam'][2]}, 3 titulares já tinham saído de vez" if x["sairam"][2] else f"; a vantagem caiu para {x['menor']}" if x["tipo"] == "apertou" and x["menor"] > 0 else "")]
    if x.get("vis"):
        L.append(x["vis"])
    if x["n"]:
        L.append(f"{x['n']} {'múltipla' if x['n'] == 1 else 'múltiplas'}, " + (f"{x['bateu']} {'bateu' if x['bateu'] == 1 else 'bateram'}" if x["bateu"] else "nenhuma bateu"))
        if x.get("porque"):
            L.append(("Por quê: " if x["n"] == 1 else "A outra não bateu: " if x["n"] - x["bateu"] == 1 and x["n"] == 2 else "A última que perdeu: ") + x["porque"])
    else:
        L.append("Sem entrada: " + x["porque"])
    if x.get("melhor"):
        L.append(f"Vendo depois, teria batido saindo aos {x['melhor'][2]} ({x['melhor'][1]} seleções)")
    elif x.get("horas"):
        L.append("Vendo depois, nenhuma hora teria batido")
    return L


def balanco(l):
    """a soma dos jogos conferidos: quantos blowouts de verdade, em quantos teve entrada e em que parte do jogo a múltipla teria batido"""
    B = [x for x in l if x["tipo"] == "poupou"]; h = {}
    for x in B:
        for k, n, ok in x.get("horas") or ():
            z = h.setdefault(k, [0, 0]); z[0] += 1; z[1] += ok > 0
    return {"jogos": len(l), "blowouts": len(B), "com": sum(x["n"] > 0 for x in B), "acertou": sum(x["bateu"] > 0 for x in B), "a_toa": sum(x["n"] > 0 for x in l if x["tipo"] != "poupou"), "horas": [[PEDACOS[k][1], *v] for k, v in sorted(h.items())]}
