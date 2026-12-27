"""BLOWOUT ENGINE - oportunidades de UNDER: compara a projeção individual com a linha aberta, classifica, explica e acompanha a validade.

Independente do método EV+: não usa Pinnacle, força, EV mínimo nem filtros dele. A tese aqui é outra: o jogador deve jogar bem menos
do que jogaria em jogo parelho, e a linha da casa ainda não reflete isso."""
import re, time, unicodedata

from .analise import SAIU_DE_VEZ, relogio_txt
from .estudo import CEDO, dif_exigida, misturar
from .fontes import NOME_STAT

CLASSES = ("Muito alta", "Alta", "Média")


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


def avaliar(j, stats, linha, odd, mod, mais=None, peso=0.0):
    """Contas de uma linha: j é o jogador vindo de analise.analisar. peso: quanto a opinião da casa entra na chance (config.json; o estudo noturno troca quando provar outro melhor)."""
    if "_prod" not in j:
        j["_prod"] = mod.producao(j["_x"], j["_p"], j["_m"])
        j["_prodn"] = mod.producao(j["_x"], j["_pn"], j.get("_mn", j["_m"]))
    feito = sum(j["feito"][s] for s in stats)
    folga = linha - feito
    p, emp = mod.under(j["_prod"], stats, folga)
    pn, _ = mod.under(j["_prodn"], stats, folga)
    esp = sum(pk * sum(mu[s] for s in stats) for pk, _, mu in j["_prod"] if mu)
    puro, pc = p, justa(odd, mais)
    if peso and 0 < p < 1 - emp:
        p = misturar(p / (1 - emp), pc, peso) * (1 - emp)
    return {"feito": feito, "folga": folga, "p": p, "p_modelo": puro, "empate": emp, "p_parelho": pn, "aperto": pc - pn, "ev": p * odd + emp - 1, "odd_justa": 1 / p if p > 0 else None, "p_casa": pc, "projecao": esp}


def classe(a, j, jogo, cfg):
    """Nível de confiança. Os cortes vêm da prova histórica (documentação, seção de calibração): cada nível cumpre a chance que promete."""
    if a["ev"] < cfg["ev_min"] or a["p"] < cfg["p_min"]:
        return None
    if a["p"] >= cfg["p_muito_alta"]:
        return "Muito alta"
    return "Alta" if a["p"] >= cfg["p_alta"] else "Média"


APERTO = 0.08                                                 # a linha está 8 pontos de chance abaixo do que seria em jogo parelho


def motivo_fora(a, j, jogo, odd, cfg):
    """Por que esta linha NÃO vira sinal (None = vira). Vai para o painel, para nada ficar escondido."""
    if a["folga"] < 0:
        return "a linha já foi batida"
    if j.get("aviso") in SAIU_DE_VEZ:
        return "jogador fora da partida"
    d = dif_exigida(jogo.get("resta", 0), cfg)
    if jogo["dif"] < d:
        return f"diferença abaixo de {d}"
    if cfg.get("so_titulares") and not j.get("titular", True):
        return "não é titular: em blowout o reserva pode ganhar minutos"
    if jogo["chances"]["segue_10"] < cfg["segura_min"]:
        return "o jogo ainda tem boa chance de voltar"
    if j["queda"] < cfg["queda_min"]:
        return "não deve perder minutos"
    if odd < cfg["odd_min"]:
        return "odd baixa demais"
    if a["p"] < cfg["p_min"]:
        return "chance de under abaixo do mínimo"
    if a["ev"] < cfg["ev_min"]:
        return "a casa já ajustou a linha"
    return None


def motivos(a, j, jogo):
    n = lambda v, c=1: f"{v:.{c}f}".replace(".", ",")
    pc = lambda v: f"{v * 100:.0f}%"
    m = [f"Diferença de {jogo['dif']} pontos ({jogo['quando']}): {pc(jogo['chances']['segue_10'])} de chance de o jogo não voltar a menos de 10"]
    if j["em_quadra"]:
        m.append(f"Deve jogar só mais {n(j['resta'])} min; em jogo parelho seriam {n(j['resta_normal'])}")
        if j["fica_fora"] >= 0.35:
            m.append(f"{pc(j['fica_fora'])} de chance de sair e não voltar" + (f"; {pc(j['sai']['5'])} de sair nos próximos 5 min" if j.get("sai") else ""))
    else:
        m.append(f"Está no banco: {pc(j.get('volta', 0))} de chance de voltar, com cerca de {n(j['resta'])} min até o fim (em jogo parelho seriam {n(j['resta_normal'])})")
    m.append(f"Já tem {a['feito']:g}; projeção de mais {n(a['projecao'])} e só perde se fizer mais {int(a['folga']) + 1}")
    if j["blj"] <= -0.05:
        m.append("Em blowouts anteriores ele jogou menos que a média da liga")
    if j["tec"] <= -0.03:
        m.append("O treinador costuma poupar os titulares mais cedo")
    if j.get("amanha"):
        m.append("O time joga amanhã, e nessa situação os titulares costumam jogar menos")
    if jogo["fase"] == "banco em quadra":
        m.append("Os dois times já estão com o banco em quadra")
    return m


def riscos(a, j, jogo):
    pc = lambda v: f"{v * 100:.0f}%"
    r = [f"Se o jogo apertar ele volta: {pc(1 - jogo['chances']['segue_10'])} de chance de a diferença cair para menos de 10"]
    if a["p_parelho"] < 0.5:
        r.append(f"Se ele jogar o tempo normal, a chance de under cai para {pc(a['p_parelho'])}")
    if a.get("aperto", 0) >= APERTO:
        r.append("A casa já apertou esta linha à espera do blowout" + (f": a diferença era de {jogo['intervalo']} no intervalo" if (jogo.get("intervalo") or 0) >= CEDO else ""))
    elif (jogo.get("intervalo") or 0) >= CEDO:
        r.append(f"A vantagem abriu cedo ({jogo['intervalo']} no intervalo): a casa teve tempo de se preparar")
    if j["papel"] in ("reserva", "fim de banco"):
        r.append("É reserva: em blowout pode ganhar minutos")
    if j["em_quadra"] and j["feito"]["pts"] and j["min"] >= 8 and j["_x"]["h_pts"] > 1.35 * j["_x"]["r_pts"]:
        r.append("Está em noite quente")
    if a["folga"] < 2:
        r.append("Folga curta: um ou dois lances já perdem")
    if j["_x"]["n_j"] < 8:
        r.append("Pouco histórico nesta temporada")
    if j["blj"] >= 0.05:
        r.append("Em blowouts anteriores ele ficou mais tempo que a média")
    if j["tec"] >= 0.03:
        r.append("O treinador costuma segurar os titulares em quadra")
    return r


def chave_stat(stats):
    return "+".join(stats)


def ler_linhas(linhas, nomes, js, jogo, mod, cfg):
    """Avalia todas as linhas abertas de uma casa. Devolve a lista completa (com o motivo quando não vira sinal)."""
    out = []
    for l in linhas:
        i = nomes.achar(l["jogador"])
        j = js.get(i) if i else None
        if not j:
            continue
        a = avaliar(j, l["stats"], l["linha"], l["menos"], mod, l.get("mais"), cfg.get("peso_casa") or 0.0)
        fora = "mercado suspenso" if not l["aberto"] else "a casa só aceita em Criar Aposta" if not l.get("simples", True) else motivo_fora(a, j, jogo, l["menos"], cfg)
        out.append({"id": i, "nome": j["nome"], "time": j["time"], "stats": chave_stat(l["stats"]), "linha": l["linha"], "odd": round(l["menos"], 3), "aberto": l["aberto"], "bb": bool(l.get("bb")), **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in a.items()},
                    "classe": classe(a, j, jogo, cfg) if not fora else None, "fora": fora})
    return out


def melhor_por_jogador(avaliadas):
    """Um mercado por jogador (os mercados do mesmo jogador ganham e perdem juntos): fica o de maior chance entre os que têm valor parecido."""
    m = {}
    for a in avaliadas:
        if a["classe"]:
            b = m.get(a["id"])
            if b is None or (a["ev"] * a["p"], a["p"]) > (b["ev"] * b["p"], b["p"]):
                m[a["id"]] = a
    return sorted(m.values(), key=lambda a: -a["ev"] * a["p"])


# ------------------------------------------------------------------ vida do sinal
class Livro:
    """Sinais emitidos, sua validade e o resultado. É um dicionário simples para poder ser salvo e recuperado depois de uma queda."""

    def __init__(self, dados=None):
        self.s = (dados or {}).get("s", {})
        self.vistos = (dados or {}).get("vistos", {})        # confirmação em duas leituras seguidas

    def exportar(self):
        return {"s": self.s, "vistos": self.vistos}

    def atualizar(self, ev, casa, avaliadas, js, jogo, cfg, agora=None, lido=True, novos=True):
        """Uma leitura do mercado. Devolve os acontecimentos: [('novo'|'melhorou'|'caiu', sinal)]. novos=False: só cuida dos que já existem."""
        agora = agora or time.time()
        out, presentes = [], {}
        bons = {a["id"]: a for a in melhor_por_jogador(avaliadas)} if novos else {}
        todos = {(a["id"], a["stats"]): a for a in sorted(avaliadas, key=lambda a: a["ev"])}
        for i, a in bons.items():
            ch = f"{ev}|{i}|{casa}"
            s = self.s.get(ch)
            if s and s["estado"] == "ativo":
                continue
            v = self.vistos.get(ch)
            presentes[ch] = 1
            if not v or v[0] != a["stats"] or agora - v[2] > 90:
                self.vistos[ch] = [a["stats"], 1, agora]
                continue
            v[1] += 1; v[2] = agora
            if v[1] < cfg["leituras"]:
                continue
            if s:                                             # já foi avisado e tinha caído: só volta se melhorou de verdade
                if agora - s["mudou"] < cfg["pausa_reaviso"] or not (a["linha"] >= s["linha"] + 1 or a["ev"] >= s["ev"] + 0.05):
                    continue
                self.s[f"{ch}|{s['n']}"] = s
            n = self.s[ch] = self._novo(ev, casa, a, js[i], jogo, agora, (s or {}).get("n", 0) + 1)
            out.append(("novo", n))
        for ch in [c for c, v in self.vistos.items() if c.startswith(f"{ev}|") and c.endswith(f"|{casa}") and c not in presentes and agora - v[2] > 90]:
            del self.vistos[ch]
        for ch, s in self.s.items():
            if s["estado"] != "ativo" or s["ev_id"] != ev or s["casa"] != casa or ch.count("|") > 2:
                continue
            a = todos.get((s["id"], s["stats"]))
            j = js.get(s["id"])
            if j:
                s["agora"] = {"resta": j["resta"], "em_quadra": j["em_quadra"], "feito": sum(j["feito"][x] for x in s["stats"].split("+")), "dif": jogo["dif"], "quando": jogo["quando"]}
                feito = s["agora"]["feito"]
                if feito > s["linha"]:
                    out.append(self._cair(s, "a linha foi batida", agora)); continue
            if a is None or not a["aberto"]:
                if lido:
                    s.setdefault("sumiu", agora)
                    if agora - s["sumiu"] >= cfg["espera_mercado"]:
                        out.append(self._cair(s, "mercado encerrado" if a is None else "mercado suspenso", agora))
                continue
            s.pop("sumiu", None)
            mud = (a["linha"], a["odd"])
            if mud != (s["linha_agora"], s["odd_agora"]):
                s["historico"] = (s["historico"] + [[round(agora), a["linha"], a["odd"], round(a["p"], 3)]])[-40:]
            s.update({"linha_agora": a["linha"], "odd_agora": a["odd"], "p_agora": round(a["p"], 3), "ev_agora": round(a["ev"], 3), "visto": round(agora)})
            if a["p"] < cfg["p_min"] - 0.05 or a["ev"] < -0.02:
                out.append(self._cair(s, "a casa baixou a linha" if a["linha"] < s["linha"] else "a odd caiu" if a["odd"] < s["odd"] - 0.05 else "a projeção mudou: o jogo ou os minutos dele viraram", agora))
            elif novos and a["linha"] >= s["linha"] + 1 and a["ev"] >= s["ev"] + 0.03 and agora - s["mudou"] >= cfg["pausa_reaviso"]:
                s.update({"linha": a["linha"], "odd": a["odd"], "p": round(a["p"], 3), "ev": round(a["ev"], 3), "mudou": round(agora)})
                out.append(("melhorou", s))
        return out

    def _novo(self, ev, casa, a, j, jogo, agora, n):
        return {"ev_id": ev, "id": a["id"], "casa": casa, "n": n, "estado": "ativo", "t": round(agora), "mudou": round(agora), "nome": j["nome"], "time": j["time"], "lado": j["lado"], "papel": j["papel"],
                "stats": a["stats"], "mercado": NOME_STAT[a["stats"]], "linha": a["linha"], "odd": a["odd"], "p": round(a["p"], 3), "ev": round(a["ev"], 3), "p_casa": round(a["p_casa"], 3), "p_modelo": round(a.get("p_modelo", a["p"]), 3), "odd_justa": round(a["odd_justa"], 2), "p_parelho": round(a["p_parelho"], 3),
                "feito": a["feito"], "projecao": round(a["projecao"], 1), "classe": a["classe"], "min": j["min"], "resta": j["resta"], "resta_normal": j["resta_normal"], "queda": j["queda"], "em_quadra": j["em_quadra"], "sai": j.get("sai"),
                "sai_em": j.get("sai_em"), "volta": j.get("volta"), "fica_fora": j["fica_fora"], "dif": jogo["dif"], "quando": jogo["quando"], "placar": jogo["placar"], "fase": jogo["fase"], "segura": jogo["chances"]["segue_10"], "inst": round(2880 - 60 * jogo["resta"]) if "resta" in jogo else None,
                "motivos": motivos(a, j, jogo), "riscos": riscos(a, j, jogo), "linha_agora": a["linha"], "odd_agora": a["odd"], "p_agora": round(a["p"], 3), "ev_agora": round(a["ev"], 3), "visto": round(agora), "historico": [[round(agora), a["linha"], a["odd"], round(a["p"], 3)]]}

    @staticmethod
    def _cair(s, motivo, agora):
        s.update({"estado": "caiu", "caiu": round(agora), "motivo_queda": motivo, "mudou": round(agora)})
        return ("caiu", s)

    def liquidar(self, ev, oficial, agora=None):
        """Fim de jogo: resultado pela estatística oficial. oficial: {id: {pts, reb, ast, tri, min}}"""
        out = []
        for s in self.s.values():
            if s["ev_id"] != ev or s.get("res"):
                continue
            o = oficial.get(s["id"])
            if s["estado"] == "ativo":
                s.update({"estado": "encerrado", "caiu": round(agora or time.time()), "motivo_queda": "fim de jogo"})
            if not o:
                s["res"] = "anulada"
            else:
                v = sum(o[x] for x in s["stats"].split("+"))
                s["final"], s["min_final"] = v, o.get("min")
                s["res"] = "devolvida" if v == s["linha"] else "ganhou" if v < s["linha"] else "perdeu"
            out.append(s)
        return out
