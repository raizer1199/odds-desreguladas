"""BLOWOUT ENGINE - as linhas de UNDER: compara a projeção de cada jogador com a linha aberta e acompanha quem já entrou.

Independente do método EV+: não usa Pinnacle, força, EV mínimo nem filtros dele. Quem decide a entrada é o metodo.py."""
import math, re, unicodedata

from . import metodo
from .analise import SAIU_DE_VEZ
from .estudo import logit, misturar
from .fontes import NOME_STAT


def norm(nome):
    s = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def _partes(nome):
    s = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode().lower()
    return [p for p in re.sub(r"[^a-z ]", "", re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s.replace("-", " "))).split() if p]


class Nomes:
    """Liga o nome da casa ao jogador da ESPN. Só aceita apelido quando sobrenome + inicial são únicos na partida."""

    def __init__(self, nomes):
        self.exato = {}
        self.curto = {}
        for i, n in nomes.items():
            self.exato.setdefault(norm(n), []).append(i)
            p = _partes(n)
            if p:
                self.curto.setdefault((p[0][0], p[-1]), []).append(i)

    def achar(self, nome):
        l = self.exato.get(norm(nome), [])
        if len(l) == 1:
            return l[0]
        p = _partes(nome)
        l = self.curto.get((p[0][0], p[-1]), []) if p else []
        return l[0] if len(l) == 1 else None


def justa(menos, mais):
    """chance do 'menos' segundo a própria casa, sem a margem dela"""
    if not mais or mais <= 1:
        return 1 / menos
    a, b = 1 / menos, 1 / mais
    return a / (a + b)


def tecnicos(j, cfg):
    """Empurrão dos dois técnicos na chance de under de quem está perdendo. O técnico que segura os titulares quando ganha deixa o jogo resolvido por mais tempo; o que segura quando perde
    faz o contrário (este já entra nos minutos a partir de poupa.dif: analise.poupar). Medido em 1.400 jogos: BLOWOUT.md, seção 7.2."""
    x = j.get("_x") or {}
    if j.get("lado") != "perdendo" or not j.get("titular") or x.get("abs_m", 0) < cfg["desiste_dif"]:
        return 0.0
    return cfg.get("peso_tecnico", 0) * (j.get("tec_outro", 0) - (j["tec"] if x["abs_m"] < cfg["poupa"]["dif"] else 0))


def avaliar(j, stats, linha, odd, mod, mais=None, peso=0.0, tec=0.0):
    """Contas de uma linha: j é o jogador vindo de analise.analisar. peso: quanto a opinião da casa entra na chance (config.json; o estudo noturno troca quando provar outro melhor). tec: tecnicos()."""
    if "_prod" not in j:
        j["_prod"] = mod.producao(j["_x"], j["_p"], j["_m"])
        j["_prodn"] = mod.producao(j["_x"], j["_pn"], j.get("_mn", j["_m"]))
    feito = sum(j["feito"][s] for s in stats)
    folga = linha - feito
    p, emp = mod.under(j["_prod"], stats, folga)
    pn, _ = mod.under(j["_prodn"], stats, folga)
    esp = sum(pk * sum(mu[s] for s in stats) for pk, _, mu in j["_prod"] if mu)
    if tec and 0 < p < 1 - emp:
        p = (1 - emp) / (1 + math.exp(-logit(p / (1 - emp)) - tec))
    puro, pc = p, justa(odd, mais)
    if peso and 0 < p < 1 - emp:
        p = misturar(p / (1 - emp), pc, peso) * (1 - emp)
    return {"feito": feito, "folga": folga, "p": p, "p_modelo": puro, "empate": emp, "p_parelho": pn, "aperto": pc - pn, "ev": p * odd + emp - 1, "odd_justa": 1 / p if p > 0 else None, "p_casa": pc, "projecao": esp}


def motivo_fora(a, j, cfg, q):
    """Por que esta linha não serve ao método (None = serve). Fica gravado em cada leitura, para o estudo da noite."""
    if a["folga"] < 0:
        return "a linha já foi batida"
    if j.get("aviso") in SAIU_DE_VEZ:
        return "jogador fora da partida"
    if j["lado"] != "perdendo":
        return "joga pelo time que está na frente"
    if not j.get("titular"):
        return "não é titular"
    if not a["bb"] or a["stats"] not in metodo.COMBINA:
        return "não entra em Criar Aposta"
    if metodo.nota(a, cfg, q, cfg["ev_junto"]) is None:
        return "linha sem margem" if metodo.lances(a["folga"]) < metodo.minimo_de(a["stats"], q, cfg) else "a casa já esmagou a linha"
    return None


def espera(h, ag, seg, salto):
    """Quantos segundos ainda esperar até a conta e a linha falarem do mesmo lance (0 = já falam). A casa mexe na linha 5 a 10 s depois do lance; a estatística
    aberta só mostra o lance uns 40 s depois. Se a linha subiu há pouco (ou a odd saltou na mesma linha), falta um lance na conta e o valor que aparece é falso.
    h: as leituras da linha, gravadas só quando mudam: [[hora, linha, odd, ...]]; a última é a de agora."""
    ult = h[0][0]                                             # começou a ser vista há pouco: também espera
    vale = [x for n, x in enumerate(h) if n + 1 == len(h) or h[n + 1][0] > ag - seg]      # as que valeram em algum momento desse tempo
    for n, b in enumerate(vale):
        if any(b[1] > a[1] or b[1] == a[1] and b[2] > salto * a[2] for a in vale[:n]):
            ult = max(ult, b[0])
    return max(0, math.ceil(ult + seg - ag))


def chave_stat(stats):
    return "+".join(stats)


def ler_linhas(linhas, nomes, js, mod, cfg, q):
    """Avalia todas as linhas de uma casa no instante q. Devolve a lista completa (com o motivo de cada linha que não serve)."""
    out = []
    for l in linhas:
        i = nomes.achar(l["jogador"])
        j = js.get(i) if i else None
        if not j:
            continue
        a = {"id": i, "nome": j["nome"], "time": j["time"], "stats": chave_stat(l["stats"]), "linha": l["linha"], "odd": round(l["menos"], 3), "aberto": l["aberto"], "bb": bool(l.get("bb")),
             **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in avaliar(j, l["stats"], l["linha"], l["menos"], mod, l.get("mais"), cfg.get("peso_casa") or 0.0, tecnicos(j, cfg)).items()}}
        a["fora"] = "mercado suspenso" if not l["aberto"] else "a casa só aceita em Criar Aposta" if not l.get("simples", True) else motivo_fora(a, j, cfg, q)
        if a["fora"] == "a casa só aceita em Criar Aposta":    # sem a individual não há como cobrir o jogador
            a["bb"] = False
        out.append(a)
    return out


# ------------------------------------------------------------------ quem já entrou
class Livro:
    """Jogadores em que o método entrou: a linha e a odd da hora, por onde a linha anda depois e o resultado. Dicionário simples, salvo no estado."""

    def __init__(self, dados=None):
        self.s = (dados or {}).get("s", {})

    def exportar(self):
        return {"s": self.s}

    def novo(self, ev, casa, a, j, jogo, agora, q=None):
        s = self.s[f"{ev}|{a['id']}|{casa}"] = {
            "ev_id": ev, "id": a["id"], "casa": casa, "n": 1, "estado": "ativo", "t": round(agora), "nome": j["nome"], "time": j["time"], "lado": j["lado"], "stats": a["stats"], "mercado": NOME_STAT[a["stats"]], "linha": a["linha"], "odd": a["odd"],
            "p": round(a["p"], 3), "ev": round(a["ev"], 3), "p_casa": round(a["p_casa"], 3), "p_modelo": round(a["p_modelo"], 3), "p_parelho": round(a["p_parelho"], 3), "feito": a["feito"], "projecao": round(a["projecao"], 1), "min": j["min"], "resta": j["resta"], "resta_normal": j["resta_normal"],
            "queda": j["queda"], "em_quadra": j["em_quadra"], "fica_fora": j["fica_fora"], "dif": jogo["dif"], "quando": jogo["quando"], "placar": jogo["placar"], "segura": jogo["chances"]["segue_10"], "inst": round(2880 - 60 * jogo["resta"]) if q is None else round(q),
            "linha_agora": a["linha"], "odd_agora": a["odd"], "p_agora": round(a["p"], 3), "visto": round(agora)}
        return s

    def seguir(self, ev, casa, avaliadas, agora):
        """Uma leitura do mercado: por onde anda a linha de quem já entrou."""
        por = {(a["id"], a["stats"]): a for a in avaliadas if a["aberto"]}
        for s in self.s.values():
            a = por.get((s["id"], s["stats"])) if s["estado"] == "ativo" and s["ev_id"] == ev and s["casa"] == casa else None
            if a:
                s.update({"linha_agora": a["linha"], "odd_agora": a["odd"], "p_agora": round(a["p"], 3), "visto": round(agora)})

    def liquidar(self, ev, oficial):
        """Fim de jogo: resultado pela estatística oficial. oficial: {id: {pts, reb, ast, tri, min}}"""
        for s in self.s.values():
            if s["ev_id"] != ev or s.get("res"):
                continue
            o = oficial.get(s["id"]); s["estado"] = "encerrado"
            if not o:
                s["res"] = "anulada"
            else:
                v = sum(o[x] for x in s["stats"].split("+"))
                s["final"], s["min_final"] = v, o.get("min")
                s["res"] = "devolvida" if v == s["linha"] else "ganhou" if v < s["linha"] else "perdeu"
