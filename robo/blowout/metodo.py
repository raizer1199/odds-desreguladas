"""BLOWOUT ENGINE - o método: enxergar o blowout ANTES de ele acontecer e entrar nos titulares de quem está perdendo, enquanto a linha ainda tem margem.

  meio do 3º quarto, vantagem de 13 ou mais   -> 1ª entrada: a múltipla com todos eles + uma individual de cada um, para cobrir
  a linha de alguém subiu e o jogo segue aberto -> a mesma múltipla de novo, com linhas melhores (3 entradas por jogo, no máximo)
  fim do 3º quarto                              -> acabou: a linha já está esmagada e qualquer lance perde

Este arquivo só decide. Quem lê os dados, avisa e registra é o motor. De onde saiu cada número: BLOWOUT.md, seção 6."""
import math

from .analise import SAIU_DE_VEZ
from .fontes import NOME_STAT
from .unidades import conjunta

FIM_3Q = 2160                                                 # segundos jogados no fim do 3º quarto
COMBINA = ("pts", "reb", "ast", "tri")                        # o que a casa junta em "Criar Aposta"
JOGOS = "7.063"                                               # tamanho do estudo de onde vem RENDE
# Quanto os titulares de quem perdia produziram dali até o fim, contra um jogo parelho na mesma hora. Linha: minutos que faltam no 3º quarto.
FAIXAS = ((10, "10 a 12"), (13, "13 ou 14"), (15, "15 a 19"), (20, "20 a 24"), (25, "25 ou mais"))
RENDE = {9: (.94, .90, .85, .76, .66), 6: (.93, .88, .81, .70, .56), 3: (.91, .86, .77, .64, .46), 0: (.90, .83, .74, .58, .38)}


def rende(q, dif):
    """(faixa da vantagem, quanto do normal os titulares de quem perde costumam fazer dali em diante)"""
    n = max([k for k, (lo, _) in enumerate(FAIXAS) if dif >= lo], default=0)
    falta = max(0.0, (FIM_3Q - q) / 60)
    return FAIXAS[n][1], RENDE[max(k for k in RENDE if falta >= k)][n]


def janela(q, vez, cfg):
    """A 1ª entrada cabe do meio do quarto até faltarem 3 minutos; refazer, até faltarem 2. Depois disso a linha já não tem margem."""
    return FIM_3Q - 60 * cfg["janela_de"] <= q <= FIM_3Q - 60 * (cfg["janela_ate"] if vez == 1 else cfg["janela_refaz"])


def alvos(js):
    """os titulares do time que está perdendo e ainda podem jogar"""
    return {i for i, j in js.items() if j.get("titular") and j["lado"] == "perdendo" and j.get("aviso") not in SAIU_DE_VEZ}


def lances(folga):
    """com quantos a mais a linha perde (5,5 com 2 feitos: perde com mais 4)"""
    return math.ceil(folga - 1e-9)


def nota(a, cfg):
    """Vantagem da linha (cesta de 3 com um desconto: rendeu menos). None: não serve, porque está sem folga ou a casa já esmagou."""
    ev = a["ev"] - (.05 if a["stats"] == "tri" else 0)
    folga = cfg["folga_pontos"] if a["stats"] == "pts" else cfg["folga_min"]
    return ev if a["aberto"] and a["bb"] and a["stats"] in COMBINA and lances(a["folga"]) >= folga and ev >= cfg["ev_perna"] else None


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


def porque(q, dif, vez=1, subiu=()):
    """a razão principal, com o número do nosso estudo"""
    fx, r = rende(q, dif)
    t = f"perdendo por {fx} nessa hora do jogo, os titulares fizeram {100 - 100 * r:.0f}% menos que o normal até o fim ({JOGOS} jogos estudados)"
    return t if vez == 1 else f"a linha {'de ' + e_nomes(subiu) if subiu else ''} subiu e o jogo continua aberto; {t}"


def escolher(av, js, dif, q, cfg, antes=()):
    """A entrada que cabe AGORA nesta partida. antes: as que já saíram nela, em ordem (cada uma com "q" e "lista").
    Devolve (entrada, por que não). Sem entrada, o motivo vai para o painel."""
    vez = len(antes) + 1
    if vez > cfg["max_entradas"]:
        return None, "entradas completas"
    if not janela(q, vez, cfg):
        return None, "fora da hora"
    if dif < cfg["dif_entrada"]:
        return None, f"diferença abaixo de {cfg['dif_entrada']}"
    if antes and q - antes[-1]["q"] < cfg["espera_refazer"]:
        return None, "acabou de sair uma entrada"
    ant = {x["id"]: x for x in antes[-1]["lista"]} if antes else {}
    por, sel, fora = {}, [], []
    alvo = alvos(js)
    for a in av:
        if a["id"] in alvo and a["aberto"] and a["bb"] and a["stats"] in COMBINA:
            por.setdefault(a["id"], []).append(a)
    for i, l in por.items():
        bons = [a for a in l if nota(a, cfg) is not None]
        igual = [a for a in l if i in ant and a["stats"] == ant[i]["stats"] and lances(a["folga"]) >= 1]      # refazer é repetir: o mesmo mercado de cada um
        if not igual and not bons:
            fora.append(js[i]["nome"]); continue
        a = igual[0] if igual else max(bons, key=lambda a: nota(a, cfg))
        sel.append({"id": i, "jogador": js[i]["nome"], "stats": a["stats"], "mercado": NOME_STAT[a["stats"]], "linha": a["linha"], "odd": a["odd"], "p": round(a["p"], 3), "var": variavel(js[i], a, dif),
                    **({"era": ant[i]["linha"]} if igual else {}), "a": a})
    if len(sel) < cfg["min_jogadores"]:
        return None, f"só {len(sel)} {'titular' if len(sel) == 1 else 'titulares'} com linha boa (mínimo {cfg['min_jogadores']})"
    sel.sort(key=lambda s: -s["p"]); sel = sel[:cfg["max_pernas"]]
    subiu = [s["jogador"] for s in sel if "era" in s and s["linha"] >= s["era"] + 1]
    if antes and not subiu:
        return None, "nenhuma linha subiu"
    prod = math.prod(s["odd"] for s in sel)
    p = conjunta([(s["p"], 0, 0) for s in sel], cfg["rho_time"], cfg["rho_jogo"])
    return {"vez": vez, "sel": sel, "subiu": subiu, "fora": fora, "faltam": sorted(alvo - set(por)), "p": round(p, 4), "odd_produto": round(prod, 2), "odd": round(prod * (1 - cfg["desconto_mesma_partida"]), 2), "porque": porque(q, dif, vez, subiu)}, ""


def situacao(q, dif, cfg, antes=(), motivo=""):
    """Em que pé está a partida, para o painel: [cor, texto]. Cores: b = entrada, a = de olho, p = passou/apertou, n = nada."""
    n, falta = len(antes), cfg["dif_entrada"] - dif
    refaz = FIM_3Q - 60 * cfg["janela_refaz"]
    if n:
        if dif < 10:
            return ["p", f"{n} entrada{'s' if n > 1 else ''} · o jogo apertou"]
        if q <= refaz and n < cfg["max_entradas"]:
            return ["b", f"{n}ª entrada feita · refaço se a linha subir"]
        return ["b", f"{n} entrada{'s' if n > 1 else ''} feita{'s' if n > 1 else ''}"]
    if q > FIM_3Q - 60 * cfg["janela_ate"]:
        return ["n", "Passou da hora da entrada"] if dif >= 10 else ["n", "Jogo parelho"]
    if dif < 8:
        return ["n", "Jogo parelho"]
    if falta > 0:
        return ["a", f"Falta{'m' if falta > 1 else ''} {falta} de vantagem para entrar"]
    if not janela(q, 1, cfg):
        return ["a", f"Abriu cedo · entrada a partir dos {cfg['janela_de']:g}:00 do 3º quarto"]
    return ["a", "Conferindo as linhas" + (f": {motivo}" if motivo else "")]
