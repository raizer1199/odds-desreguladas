"""BLOWOUT ENGINE - o método do dono do projeto (instrução de 30/12/2026): enxergar o blowout se criando e fazer VÁRIAS múltiplas pequenas de odd alta, enquanto a casa estiver aberta.

  a vantagem se cria              -> a múltipla com TODOS os titulares de quem perde que têm linha, em pontos, rebotes e assistências
  alguém dela fez estatística     -> a linha subiu e a anterior apertou: refaz a múltipla inteira, com as linhas novas
  alguém dela passou da linha     -> aquela múltipla morreu: sai outra, com o que está aberto
  a vantagem subiu no 4º quarto   -> sai mais uma, mesmo sem ninguém pontuar
  nada subiu, mas eles vão sair   -> pode fazer mais uma, até igual, com a casa ainda aberta
  a vantagem parou de se sustentar -> não refaz; se o jogo apertou de vez, desiste do blowout daquele jogo e não volta
  junto, a individual do melhor mercado de cada jogador, só quando ela vale a pena sozinha

  hora da 1ª: no 3º quarto, 13+ entre 9:00 e 6:00 e nos 3 minutos finais; 17+ entre 11:00 e 9:00 ou entre 6:00 e 3:00. No 4º, 13+ de blowout que já vinha do 3º. Refazer vale até faltarem 5 minutos para o fim.

Este arquivo só decide. Quem lê os dados, avisa e registra é o motor. De onde saiu cada número: BLOWOUT.md, seção 1."""
import math

from .analise import SAIU_DE_VEZ
from .fontes import NOME_STAT
from .unidades import conjunta

FIM_3Q, FIM_4Q = 2160, 2880                                   # segundos jogados no fim de cada quarto
COMBINA = ("pts", "reb", "ast")                               # os mercados do método. Cesta de 3 saiu em 30/12/2026, a pedido do dono do projeto: é a que menos rende
JOGOS = "7.063"                                               # tamanho do estudo de onde vem RENDE
SEGURA = .03                                                  # perfil do técnico a partir do qual ele conta como quem poupa (-) ou segura (+) os titulares
# Quanto os titulares de quem perdia produziram dali até o fim, contra um jogo parelho na mesma hora. Linha: minutos que faltam no quarto.
FAIXAS = ((10, "10 a 12"), (13, "13 ou 14"), (15, "15 a 19"), (20, "20 a 24"), (25, "25 ou mais"))
RENDE = {9: (.94, .90, .85, .76, .66), 6: (.93, .88, .81, .70, .56), 3: (.91, .86, .77, .64, .46), 0: (.90, .83, .74, .58, .38)}
RENDE4 = {9: (.87, .80, .68, .52, .32), 0: (.85, .77, .61, .43, .28)}                  # 4º quarto (a última linha foi medida de 9:00 a 7:00)


def rende(q, dif):
    """(faixa da vantagem, quanto do normal os titulares de quem perde costumam fazer dali em diante)"""
    n = max([k for k, (lo, _) in enumerate(FAIXAS) if dif >= lo], default=0)
    tab, falta = (RENDE4, FIM_4Q - q) if q >= FIM_3Q else (RENDE, FIM_3Q - q)
    return FAIXAS[n][1], tab[max(k for k in tab if max(0.0, falta / 60) >= k)][n]


def vinha(jogo):
    """a menor vantagem que quem lidera agora já tinha há 4 e há 8 minutos de jogo: diz se o blowout vem de antes ou acabou de abrir"""
    l = jogo["tendencia"]["linha"]
    return min(l[-5], l[-9]) if len(l) > 8 else 0


def janela(q, vez, cfg):
    """A 1ª cabe no 3º quarto dos 11:00 até o fim e no 4º até faltarem 5 minutos. Refazer cabe a qualquer hora, até o mesmo limite do 4º: a casa ainda está aberta."""
    if q > FIM_4Q - 60 * cfg["janela4_ate"]:
        return False
    return vez > 1 or q >= FIM_3Q or FIM_3Q - 60 * max(cfg["janela_cedo"], cfg["janela_de"]) <= q <= FIM_3Q - 60 * cfg["janela_ate"]


def precisa(q, cfg, antes=()):
    """A vantagem que a hora pede. 1ª: a normal no meio do 3º quarto, nos 3 minutos finais dele e no 4º; a forte, no resto do 3º. Refazer: a vantagem tem de estar de pé, quase a mesma da última."""
    if antes:
        return max(cfg["dif_entrada"] if q >= FIM_3Q else cfg["dif_refaz"], antes[-1]["dif"] - cfg["cede"])
    s = FIM_3Q - q
    return cfg["dif_entrada"] if s <= 60 * cfg["janela_fim"] or 60 * cfg["janela_meio"] < s <= 60 * cfg["janela_de"] else max(cfg["dif_entrada"], cfg["dif_forte"])


def desistiu(margem, q, antes, cfg):
    """O jogo apertou depois da 1ª múltipla? margem(t) -> (casa, fora). Devolve (a maior vantagem, para quanto caiu, quando) ou None. Vale o primeiro momento em que
    a vantagem caiu 8 ou mais do topo, ou ficou abaixo de 10. A volta, quando a vantagem reabre, é decidida em escolher; antes são só as múltiplas saídas depois dela (desde_volta)."""
    if not antes:
        return None
    q0 = int(antes[0]["q"]); c, f = margem(q0); s, topo = (1 if c > f else -1), 0
    for t in range(q0, int(q) + 1, 30):                       # de 30 em 30 segundos de jogo: a conta dá sempre o mesmo resultado, mesmo depois de trocar de turno
        c, f = margem(t); d = s * (c - f); topo = max(topo, d)
        if d <= topo - cfg["desiste_queda"] or d < cfg["desiste_dif"]:
            return topo, d, t
    return None


def desde_volta(antes):
    """as múltiplas depois da última desistência: é delas que a próxima se mede"""
    n = max((k + 1 for k, a in enumerate(antes) if a.get("desisti")), default=0)
    return antes[n:]


def alvos(js):
    """os titulares do time que está perdendo e ainda podem jogar"""
    return {i for i, j in js.items() if j.get("titular") and j["lado"] == "perdendo" and j.get("aviso") not in SAIU_DE_VEZ}


def lances(folga):
    """com quantos a mais a linha perde (5,5 com 2 feitos: perde com mais 4)"""
    return math.ceil(folga - 1e-9)


def minimo_de(stats, q, cfg):
    """margem que a linha precisa ter: no 3º quarto, ponto que perde com um só a mais não entra; o resto entra com qualquer margem"""
    return cfg["folga_pontos"] if stats == "pts" and q < FIM_3Q else cfg["folga_min"]


def nota(a, cfg, q, piso=None):
    """O valor da linha (quanto a odd paga acima da nossa conta). piso: o mínimo aceito (sem ele, o de quem vale sozinho). None: não serve (sem margem, esmagada pela casa ou esperando a estatística)."""
    ok = a["aberto"] and a["bb"] and not a.get("espera") and a["stats"] in COMBINA and lances(a["folga"]) >= minimo_de(a["stats"], q, cfg)
    return a["ev"] if ok and a["ev"] >= (cfg["ev_perna"] if piso is None else piso) else None


def odd_junta(l, cfg):
    """Odd que a casa deve mostrar na múltipla: o produto com o desconto de juntar seleções do mesmo jogo (medido nos bilhetes de 29/12/2026: 5,5% por jogador a mais e 8% por mercado a mais do mesmo jogador). l: [(jogador, odd)]"""
    n = len({i for i, _ in l})
    return math.prod(o for _, o in l) * (1 - cfg["desconto_jogador"]) ** max(0, n - 1) * (1 - cfg["desconto_mercado"]) ** (len(l) - n)


def chance_junta(l, cfg):
    """Chance de todas baterem. As do mesmo jogador andam quase juntas; as de colegas, um pouco. l: [(jogador, chance)]"""
    return conjunta([(p, 0, i) for i, p in l], cfg["rho_jogador"], cfg["rho_time"])


def jogam(js, ids):
    """quanto do normal eles ainda devem jogar, em média (1 = como num jogo parelho)"""
    r = [js[i]["resta"] / max(.5, js[i]["resta_normal"]) for i in ids]
    return sum(r) / len(r) if r else 1.0


def variavel(j, dif):
    """O que mais pesa a favor do under deste jogador, em duas ou três palavras."""
    v = lambda x: f"{x:.0f}"
    if j["faltas"] >= 5:
        return ["faltas", f"já tem {j['faltas']} faltas"]
    if not j["em_quadra"] and j["fica_fora"] >= .5:
        return ["minutagem", "no banco, pode não voltar"]
    if j["queda"] >= .15:
        return ["minutagem", f"deve jogar só mais {v(j['resta'])} min"]
    if j.get("amanha"):
        return ["calendário", "o time joga amanhã"]
    if j["tec"] <= -SEGURA:
        return ["técnico", "o técnico tira os titulares cedo"]
    return ["vantagem", f"perdendo por {dif}, joga e produz menos"]


def pesos(perde, ganha, linha=()):
    """O que pesa a favor e contra o blowout deste jogo: técnico, time e andamento. perde e ganha: {"ab", "tecnico", "tec": {"p", "g"}, "vit", "prox"}; linha: a vantagem minuto a minuto."""
    tp, tg, a, c = perde["tec"].get("p", 0), ganha["tec"].get("g", 0), [], []
    if tp <= -SEGURA:
        a.append(f"{perde['tecnico']} poupa os titulares quando perde")
    elif tp >= SEGURA:
        c.append(f"{perde['tecnico']} segura os titulares mesmo perdendo" + (f", e {ganha['ab']} poupa antes" if tg <= -SEGURA else ""))
    if perde.get("vit", .5) >= .6:
        a.append(f"{perde['ab']} é time forte: poupa mais")
    elif perde.get("vit", .5) < .4:
        c.append(f"{perde['ab']} é time fraco: poupa menos")
    if len(linha) > 4:
        d = linha[-1] - linha[-5]
        if d >= 4:
            a.append(f"vantagem cresceu {d} em 4 minutos")
        elif d < 0:
            c.append(f"vantagem caiu {-d} em 4 minutos")
    if perde.get("prox"):
        a.append(f"{perde['ab']} joga amanhã")
    return {"favor": a, "contra": c}


def e_nomes(l):
    return l[0] if len(l) == 1 else ", ".join(l[:-1]) + " e " + l[-1] if l else ""


def pausa(jogo):
    """4º quarto: a próxima pausa obrigatória. É o prazo da entrada: metade das saídas de vez dos titulares de quem perde acontece num pedido de tempo."""
    o = (jogo.get("pausas") or {}).get("obrigatoria")
    if not o:
        return ""
    if o["corte"] == "2:59":
        return "Próxima pausa obrigatória só aos 2:59; antes disso, só se um técnico pedir tempo"
    return ("A pausa obrigatória sai na próxima bola parada" if o["aberta"] else f"Entre antes da pausa obrigatória ({o['corte']})") + ": metade dos titulares que saem de vez sai numa pausa"


def porque(q, dif, tipo="nova", subiu=(), joga=1.0, caiu=(), de=None):
    """a razão principal: na 1ª, o número do estudo; ao refazer, o que mudou"""
    if tipo == "refeita" and caiu:
        return f"{e_nomes(list(dict.fromkeys(caiu)))} {'passaram' if len(set(caiu)) > 1 else 'passou'} da linha e a múltipla anterior caiu. A vantagem continua"
    if tipo == "refeita":
        return f"{e_nomes(list(dict.fromkeys(s['jogador'] for s in subiu)))} fez estatística: a linha subiu e a múltipla anterior apertou. A vantagem continua"
    if tipo in ("igual", "outra") and de is not None:
        return f"a vantagem subiu de {de} para {dif} e a casa ainda está aberta"
    if tipo in ("igual", "outra"):
        return f"eles devem jogar só {100 * joga:.0f}% do normal, a vantagem continua e a casa ainda está aberta"
    fx, r = rende(q, dif)
    return ("o blowout já vinha do 3º quarto; " if q >= FIM_3Q else "") + f"perdendo por {fx} nessa hora do jogo, os titulares fizeram {100 - 100 * r:.0f}% menos que o normal até o fim ({JOGOS} jogos estudados)"


def escolher(av, js, dif, q, agora, cfg, antes=(), vem=0, saiu=None):
    """A múltipla que cabe AGORA nesta partida. antes: as que já saíram nela, em ordem (cada uma com "q", "t", "dif", "lista" e "cobrir"). vem: o resultado de vinha(). saiu: o de desistiu().
    Devolve (entrada, por que não). Sem entrada, o motivo vai para o painel."""
    vez, q4, faz = len(antes) + 1, q >= FIM_3Q, agora - antes[-1]["t"] if antes else 9e9
    if saiu and not 0 < cfg["volta_dif"] <= dif:              # desistiu: não volta. Com volta_dif acima de 0, voltaria quando a vantagem reabrisse (desligado a pedido do dono do projeto em 30/12/2026)
        return None, "o jogo apertou"
    if len(antes) >= cfg["max_multiplas"]:
        return None, "múltiplas completas"
    if not janela(q, vez, cfg):
        return None, "fora da hora"
    if dif < precisa(q, cfg, antes):
        return None, f"vantagem abaixo de {precisa(q, cfg, antes)}"
    if q4 and not antes and vem < cfg["vinha4"]:
        return None, "a vantagem só abriu agora"
    if faz < cfg["espera_refazer"]:
        return None, "acabou de sair uma múltipla"
    ant, alvo = {(x["id"], x["stats"]): x for x in antes[-1]["lista"]} if antes else {}, alvos(js)
    L = [a for a in av if a["id"] in alvo and a["aberto"] and a["bb"] and a["stats"] in COMBINA]
    boas = sorted((a for a in L if nota(a, cfg, q, cfg["ev_junto"]) is not None), key=lambda a: -a["ev"])[:cfg["max_pernas"]]
    presas = [a for a in L if a.get("espera") and nota({**a, "espera": 0}, cfg, q, cfg["ev_junto"]) is not None]      # a linha acabou de se mexer: a estatística ainda não mostrou o lance
    quem, com = {a["id"] for a in boas}, {a["id"] for a in L}
    presos = {a["id"] for a in presas} - quem
    if len(quem) < cfg["min_jogadores"]:
        return None, "esperando a estatística alcançar a linha" if len(quem | presos) >= cfg["min_jogadores"] else f"só {len(quem)} {'titular' if len(quem) == 1 else 'titulares'} com linha boa (mínimo {cfg['min_jogadores']})"
    fortes, pede = {a["id"] for a in boas if a["ev"] >= cfg["ev_perna"]}, cfg["min_valor"] if vez == 1 and not q4 and jogam(js, alvo) > cfg["confirma_minutos"] else 1      # os que valem sozinhos: são eles que dizem que a hora é boa. Com o blowout confirmado pelos minutos (titulares devendo jogar 70% do normal ou menos), basta um
    if len(fortes) < pede:
        return None, "esperando a estatística alcançar a linha" if len(fortes | presos) >= pede else f"só {len(fortes)} com valor na odd (mínimo {pede})"
    subiu = [{"jogador": js[a["id"]]["nome"], "stats": a["stats"], "era": ant[k]["linha"], "linha": a["linha"]} for a in boas for k in [(a["id"], a["stats"])] if k in ant and a["linha"] >= ant[k]["linha"] + 1]
    mesma = {(a["id"], a["stats"], a["linha"]) for a in boas} == {(*k, x["linha"]) for k, x in ant.items()}
    caiu = [js[i]["nome"] for (i, s), x in ant.items() if js.get(i, {}).get("feito", {}).get(s, -1) > x["linha"]]      # alguém passou da linha: aquela múltipla morreu, então sai outra mesmo que a casa tenha fechado o mercado dele
    tipo, joga = "refeita" if subiu or caiu else "nova" if not antes else "igual" if mesma else "outra", jogam(js, com)      # outra: nenhuma linha subiu, mas o que está aberto mudou
    de = antes[-1]["dif"] if antes and q4 and cfg["sobe4"] and dif >= antes[-1]["dif"] + cfg["sobe4"] else None      # no 4º quarto, a vantagem cresceu desde a última múltipla: sai outra mesmo sem ninguém pontuar (pedido do dono do projeto em 31/12/2026)
    if tipo in ("igual", "outra") and de is None and (joga > cfg["igual_minutos"] and not saiu or faz < cfg["igual_espera"]):
        return None, "esperando a estatística alcançar a linha" if presas else "nenhuma linha subiu"
    ja = {i for e in antes for i in e.get("cobrir", ())}      # uma individual só por jogador em cada jogo: o melhor mercado, na primeira vez em que ele vale sozinho
    so = {}
    for a in boas:
        if a["id"] not in ja and a["ev"] >= cfg["ev_perna"]:
            so.setdefault(a["id"], a["stats"])
    ordem = list(dict.fromkeys(a["id"] for a in boas)); boas.sort(key=lambda a: (ordem.index(a["id"]), COMBINA.index(a["stats"])))      # agrupada por jogador, para montar rápido
    sel = [{"id": a["id"], "jogador": js[a["id"]]["nome"], "stats": a["stats"], "mercado": NOME_STAT[a["stats"]], "linha": a["linha"], "odd": a["odd"], "p": round(a["p"], 3), "feito": a["feito"], "var": variavel(js[a["id"]], dif), "so": so.get(a["id"]) == a["stats"],
            **({"era": ant[a["id"], a["stats"]]["linha"]} if (a["id"], a["stats"]) in ant else {}), "a": a} for a in boas]
    p, odd = chance_junta([(s["id"], s["p"]) for s in sel], cfg), odd_junta([(s["id"], s["odd"]) for s in sel], cfg)
    if p * odd - 1 < cfg["ev_multipla"]:
        return None, "a múltipla inteira não paga o risco"
    return {"vez": vez, "tipo": tipo, "sel": sel, "cobrir": list(so), "subiu": subiu, "fora": sorted(js[i]["nome"] for i in com - quem - presos), "faltam": sorted(alvo - com | presos), "joga": round(joga, 2), "p": round(p, 4),
            "odd_produto": round(math.prod(s["odd"] for s in sel), 2), "odd": round(odd, 2), "porque": ("a vantagem reabriu; " if saiu else "") + porque(q, dif, tipo, subiu, joga, caiu, de)}, ""


def situacao(q, dif, cfg, antes=(), motivo="", vem=0, saiu=None):
    """Em que pé está a partida, para o painel: [cor, texto]. Cores: b = blowout em jogo, a = de olho, p = desistiu, n = nada."""
    n, falta, fim = len(antes), precisa(q, cfg) - dif, not janela(q, 2, cfg)
    if saiu:
        return ["p", (f"Desisti: a vantagem caiu de {saiu[0]} para {saiu[1]}" if saiu[1] > 0 else f"Desisti: quem perdia por {saiu[0]} empatou ou virou") + ("" if fim or not cfg["volta_dif"] or n >= cfg["max_multiplas"] else f". Volto se abrir {precisa(q, {**cfg, 'dif_refaz': cfg['volta_dif']}, antes)}")]
    if n:
        t = f"{n} múltipla{'s' if n > 1 else ''} neste jogo"
        return ["b", t + (" · passou da hora de refazer" if fim else "" if n >= cfg["max_multiplas"] else " · refaço se alguém pontuar" + (" ou a vantagem subir" if q >= FIM_3Q and cfg["sobe4"] else ""))]
    if q >= FIM_3Q:
        if dif < 10:
            return ["n", "Jogo parelho"]
        if fim or falta > 0:
            return ["n", "Passou da hora da entrada"]
        return ["a", "Conferindo as linhas" + (f": {motivo}" if motivo else "")] if vem >= cfg["vinha4"] else ["n", "Abriu só agora, no 4º quarto: não entro"]
    if q > FIM_3Q - 60 * cfg["janela_ate"]:
        return ["a", "Próxima chance: começo do 4º quarto"] if dif >= cfg["dif_entrada"] and vem >= cfg["vinha4"] else ["n", "Passou da hora da entrada"] if dif >= 10 else ["n", "Jogo parelho"]
    if dif < 8:
        return ["n", "Jogo parelho"]
    if q < FIM_3Q - 60 * cfg["janela_de"] and dif >= cfg["dif_entrada"] and not (falta <= 0 and janela(q, 1, cfg)):
        return ["a", f"Abriu cedo · a entrada começa aos {max(cfg['janela_de'], cfg['janela_cedo'] if dif >= precisa(0, cfg) else 0):g}:00 do 3º quarto"]
    if falta > 0:
        return ["a", f"Falta{'m' if falta > 1 else ''} {falta} de vantagem para entrar"]
    return ["a", "Conferindo as linhas" + (f": {motivo}" if motivo else "")]
