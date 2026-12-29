"""BLOWOUT ENGINE - o método: enxergar o blowout ANTES de ele acontecer e entrar nos titulares de quem está perdendo, enquanto a linha ainda tem margem.

  3º quarto, de 9:00 a 6:00, vantagem de 13+   -> 1ª entrada: a múltipla com TODOS eles + a individual de quem tem valor, para cobrir
  antes disso (desde 11:00) ou depois          -> só com 17+: cedo o jogo ainda volta, tarde a linha já está curta
  a linha de alguém subiu e o jogo segue aberto -> a mesma múltipla de novo, com linhas melhores (3 entradas por jogo, no máximo)
  4º quarto, blowout que já vinha do 3º         -> mais uma entrada, só enquanto ainda houver linha com margem (até faltarem 5 minutos)
  a hora certa é quando 2 deles têm valor (a odd paga 5% ou mais acima da nossa conta). Aí os outros vão junto, porque os titulares costumam sair todos
  na mesma parada; só fica de fora quem está sem margem ou com a odd muito ruim. A linha que acabou de mexer espera a estatística chegar (sinais.espera)
  fim do 3º quarto e reta final                 -> não: a linha está esmagada, qualquer lance perde

Este arquivo só decide. Quem lê os dados, avisa e registra é o motor. De onde saiu cada número: BLOWOUT.md, seção 6."""
import math

from .analise import SAIU_DE_VEZ
from .fontes import NOME_STAT
from .unidades import conjunta

FIM_3Q, FIM_4Q = 2160, 2880                                   # segundos jogados no fim de cada quarto
COMBINA = ("pts", "reb", "ast", "tri")                        # o que a casa junta em "Criar Aposta"
JOGOS = "7.063"                                               # tamanho do estudo de onde vem RENDE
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
    """No 3º, a 1ª entrada cabe dos 11:00 até faltarem 3 minutos; refazer, até faltarem 2 (a vantagem pedida muda com a hora: precisa). No 4º, do começo até faltarem 5: dali em diante, titular
    que ainda tem linha aberta joga mais do que se espera."""
    if q >= FIM_3Q:
        return q <= FIM_4Q - 60 * cfg["janela4_ate"]
    return FIM_3Q - 60 * max(cfg["janela_cedo"], cfg["janela_de"]) <= q <= FIM_3Q - 60 * (cfg["janela_ate"] if vez == 1 else cfg["janela_refaz"])


def precisa(q, cfg):
    """A vantagem que a entrada pede nesta hora: a normal no meio do 3º quarto e no 4º; a forte, mais cedo ou mais tarde no 3º."""
    s = FIM_3Q - q
    return cfg["dif_entrada"] if s <= 0 or 60 * cfg["janela_meio"] < s <= 60 * cfg["janela_de"] else max(cfg["dif_entrada"], cfg["dif_forte"])


def alvos(js):
    """os titulares do time que está perdendo e ainda podem jogar"""
    return {i for i, j in js.items() if j.get("titular") and j["lado"] == "perdendo" and j.get("aviso") not in SAIU_DE_VEZ}


def lances(folga):
    """com quantos a mais a linha perde (5,5 com 2 feitos: perde com mais 4)"""
    return math.ceil(folga - 1e-9)


def nota(a, cfg, piso=None):
    """O valor da linha (quanto a odd paga acima da nossa conta). piso: o mínimo aceito (sem ele, o de quem tem valor). None: não serve, porque está sem folga, a casa já esmagou ou a estatística ainda não alcançou a linha."""
    ev = a["ev"]
    folga = cfg["folga_pontos"] if a["stats"] == "pts" else cfg["folga_min"]
    return ev if a["aberto"] and a["bb"] and not a.get("espera") and a["stats"] in COMBINA and lances(a["folga"]) >= folga and ev >= (cfg["ev_perna"] if piso is None else piso) else None


def variavel(j, a, dif):
    """O que mais pesa a favor do under deste jogador, em duas ou três palavras."""
    v = lambda x: f"{x:.0f}"
    if j["faltas"] >= 5:
        return ["faltas", f"já tem {j['faltas']}"]
    if not j["em_quadra"] and j["fica_fora"] >= .5:
        return ["minutagem", "no banco, pode não voltar"]
    if j["queda"] >= .15:
        return ["minutagem", f"deve jogar só mais {v(j['resta'])} min"]
    if a["projecao"] <= .65 * lances(a["folga"]):
        return ["folga na linha", f"só perde se fizer mais {lances(a['folga'])}"]
    if j.get("amanha"):
        return ["calendário", "o time joga amanhã"]
    if j["tec"] <= -.03:
        return ["técnico", "tira os titulares cedo"]
    return ["vantagem", f"perdendo por {dif}, joga e produz menos"]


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


def porque(q, dif, vez=1, subiu=()):
    """a razão principal, com o número do nosso estudo"""
    fx, r = rende(q, dif)
    t = f"perdendo por {fx} nessa hora do jogo, os titulares fizeram {100 - 100 * r:.0f}% menos que o normal até o fim ({JOGOS} jogos estudados)"
    if q >= FIM_3Q:
        return f"o blowout já vinha do 3º quarto e ainda tem linha com margem; {t}"
    return t if vez == 1 else f"a linha {'de ' + e_nomes(subiu) if subiu else ''} subiu e o jogo continua aberto; {t}"


def escolher(av, js, dif, q, cfg, antes=(), vem=0):
    """A entrada que cabe AGORA nesta partida. antes: as que já saíram nela, em ordem (cada uma com "q" e "lista"). vem: o resultado de vinha().
    Devolve (entrada, por que não). Sem entrada, o motivo vai para o painel."""
    vez, q4 = len(antes) + 1, q >= FIM_3Q
    if sum((e["q"] >= FIM_3Q) == q4 for e in antes) >= cfg["max_entradas4" if q4 else "max_entradas"]:
        return None, "entradas completas"
    if not janela(q, vez, cfg):
        return None, "fora da hora"
    if dif < precisa(q, cfg):
        return None, f"diferença abaixo de {precisa(q, cfg)}"
    if q4 and vem < cfg["vinha4"]:
        return None, "a diferença só abriu agora"
    if antes and q - antes[-1]["q"] < cfg["espera_refazer"]:
        return None, "acabou de sair uma entrada"
    ant = {x["id"]: x for x in antes[-1]["lista"]} if antes else {}
    por, sel, fora, presos = {}, [], [], set()
    alvo, junto = alvos(js), min(cfg["ev_perna"], cfg["ev_junto"])
    for a in av:
        if a["id"] in alvo and a["aberto"] and a["bb"] and a["stats"] in COMBINA:
            por.setdefault(a["id"], []).append(a)
    for i, l in por.items():
        bons = [a for a in l if nota(a, cfg, junto) is not None]
        igual = [a for a in bons if i in ant and a["stats"] == ant[i]["stats"]]      # refazer é repetir o mercado de cada um, desde que a linha dele continue boa
        if not igual and any(a.get("espera") and nota({**a, "espera": 0}, cfg, junto) is not None and (a["stats"] == ant[i]["stats"] if i in ant else not bons) for a in l):
            presos.add(i); continue                           # a linha acabou de se mexer: espera a estatística mostrar o lance
        if not igual and not bons:
            fora.append(js[i]["nome"]); continue
        a = igual[0] if igual else max(bons, key=lambda a: nota(a, cfg, junto))
        sel.append({"id": i, "jogador": js[i]["nome"], "stats": a["stats"], "mercado": NOME_STAT[a["stats"]], "linha": a["linha"], "odd": a["odd"], "p": round(a["p"], 3), "var": variavel(js[i], a, dif),
                    **({"era": ant[i]["linha"]} if igual else {}), "a": a})
    minimo = cfg["min_jogadores4" if q4 else "min_jogadores"]
    if len(sel) < minimo <= len(sel) + len(presos):
        return None, "esperando a estatística alcançar a linha"
    if len(sel) < minimo:
        return None, f"só {len(sel)} {'titular' if len(sel) == 1 else 'titulares'} com linha boa (mínimo {minimo})"
    fortes = {s["id"] for s in sel if nota(s["a"], cfg) is not None}      # os que têm valor: são eles que dizem que a hora é boa
    if len(fortes) < cfg["min_valor"]:
        return None, "esperando a estatística alcançar a linha" if len(fortes) + len(presos) >= cfg["min_valor"] else f"só {len(fortes)} com valor na odd (mínimo {cfg['min_valor']})"
    sel.sort(key=lambda s: -s["p"]); sel = sel[:cfg["max_pernas"]]
    subiu = [s["jogador"] for s in sel if "era" in s and s["linha"] >= s["era"] + 1]
    if antes and not subiu and not q4:
        return None, "esperando a estatística alcançar a linha" if presos else "nenhuma linha subiu"
    ja = {i for e in antes for i in (e["cobrir"] if "cobrir" in e else [x["id"] for x in e["lista"]])}      # uma individual só por jogador, na primeira vez em que ele tem valor
    prod = math.prod(s["odd"] for s in sel)
    p = conjunta([(s["p"], 0, 0) for s in sel], cfg["rho_time"], cfg["rho_jogo"])
    return {"vez": vez, "sel": sel, "cobrir": [s["id"] for s in sel if s["id"] in fortes and s["id"] not in ja], "subiu": subiu, "fora": fora, "faltam": sorted(alvo - set(por) | presos), "p": round(p, 4), "odd_produto": round(prod, 2), "odd": round(prod * (1 - cfg["desconto_mesma_partida"]), 2), "porque": porque(q, dif, vez, subiu)}, ""


def situacao(q, dif, cfg, antes=(), motivo="", vem=0):
    """Em que pé está a partida, para o painel: [cor, texto]. Cores: b = entrada, a = de olho, p = passou/apertou, n = nada."""
    n, falta, pl = len(antes), precisa(q, cfg) - dif, "s" if len(antes) > 1 else ""
    quarto4 = cfg["max_entradas4"] > sum(e["q"] >= FIM_3Q for e in antes) and dif >= cfg["dif_entrada"] and vem >= cfg["vinha4"] and q <= FIM_4Q - 60 * cfg["janela4_ate"]      # ainda pode sair uma no 4º
    if n:
        if dif < 10:
            return ["p", f"{n} entrada{pl} · o jogo apertou"]
        if q <= FIM_3Q - 60 * cfg["janela_refaz"] and n < cfg["max_entradas"]:
            return ["b", f"{n}ª entrada feita · refaço se a linha subir"]
        return ["b", f"{n} entrada{pl} feita{pl}" + (" · de olho no 4º quarto" if quarto4 else "")]
    if q > FIM_3Q - 60 * cfg["janela_ate"]:
        if quarto4:
            return ["a", "Conferindo as linhas" + (f": {motivo}" if motivo else "")] if q >= FIM_3Q else ["a", "Próxima chance: começo do 4º quarto"]
        if q >= FIM_3Q and falta <= 0 and janela(q, 1, cfg) and cfg["max_entradas4"]:
            return ["n", "Abriu só agora, no 4º quarto: não entro"]
        return ["n", "Passou da hora da entrada"] if dif >= 10 else ["n", "Jogo parelho"]
    if dif < 8:
        return ["n", "Jogo parelho"]
    if q < FIM_3Q - 60 * cfg["janela_de"] and dif >= cfg["dif_entrada"] and not (falta <= 0 and janela(q, 1, cfg)):
        return ["a", f"Abriu cedo · entrada a partir dos {cfg['janela_de']:g}:00 do 3º quarto" + (f" (com {precisa(q, cfg)}, dos {cfg['janela_cedo']:g}:00)" if cfg["janela_cedo"] > cfg["janela_de"] else "")]
    if falta > 0:
        return ["a", f"Falta{'m' if falta > 1 else ''} {falta} de vantagem para entrar"]
    return ["a", "Conferindo as linhas" + (f": {motivo}" if motivo else "")]
