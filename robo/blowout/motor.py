"""BLOWOUT ENGINE - motor contínuo: acompanha todas as partidas da NBA sozinho, do começo da noite até o resultado.

  agenda -> partidas ao vivo -> placar/estatísticas/quem está em quadra -> projeção individual -> mercados individuais
         -> o método (metodo.py) diz a hora -> múltipla + individuais numa mensagem só -> Telegram + painel -> resultado -> aprendizado

NÃO faz aposta: prepara, avisa e acompanha. Quem confirma no painel e aposta no site da casa é a pessoa.
Rodar:  python -m blowout.motor --minutos 330        (na pasta que tem o cofre.py)
Sem os segredos do GitHub ele roda em modo local: grava tudo em .blowout/ e não manda Telegram."""
import argparse, concurrent.futures as cf, gzip, json, math, os, signal, sys, threading, time, traceback
from datetime import datetime, timedelta, timezone

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

from blowout import analise, atributos, avisos, conferencia, ensaio, fontes, metodo, sinais, unidades  # noqa: E402
from blowout.guarda import Guarda  # noqa: E402
from blowout.modelo import Modelos, mais_novo  # noqa: E402
from blowout.partida import Partida, instante, REGULAR  # noqa: E402
from blowout.perfis import Perfis, carregar_tecnicos, dia_jogo, resumo  # noqa: E402

VERSAO = "3.0"
INICIO_MODELO = 1440                                          # o modelo foi treinado do intervalo em diante
TRAVADO = 420                                                 # segundos sem uma volta do laço: algo prendeu o motor
PARADO_EV = 45                                                # minutos: o robô das odds grava a cada poucos minutos, com ou sem jogo
MARCOS = (1500, 1800, 2160, 2340, 2520)                       # instantes em que a previsão é guardada para conferir depois


def log(*a):
    print(time.strftime("%d/%m %H:%M:%S", time.gmtime(time.time() - 3 * 3600)), *a, flush=True)


def noite(agora):
    """data da rodada nos EUA (a madrugada ainda é a mesma noite)"""
    return time.strftime("%Y%m%d", time.gmtime(agora - 10 * 3600))


def apelido(nome):
    p = sinais._partes(nome.replace("76ers", "sixers"))
    return p[-1] if p else ""


class Rede:
    """As fontes de verdade. Nos testes entra outra classe com os mesmos métodos."""

    def __init__(self, cfg, chave2=""):
        s = cfg.get("segunda") or {}
        self.chave2, self.seg = chave2, fontes.Fonte(s["nome"]) if chave2 and s.get("ativa") else None
        self.marca2 = s.get("marca")
        self.espn = fontes.Fonte("ESPN", 60)
        self.casas = {c["nome"]: (fontes.Fonte(c["nome"]), c) for c in cfg["casas"] if c["ativa"]}
        self.fd = fontes.Fonte("FanDuel (referência)") if cfg.get("referencia_fanduel") else None

    def agenda(self, dia):
        return fontes.agenda(self.espn, dia)

    def partida(self, jid):
        return fontes.partida(self.espn, jid)

    def eventos(self, casa):
        f, c = self.casas[casa]
        return fontes.eventos_altenar(f, c["marca"])

    def mercados(self, casa, ev):
        f, c = self.casas[casa]
        return fontes.mercados_altenar(f, c["marca"], ev)

    def segunda(self, ev=None):
        return fontes.vivo_ps(self.seg, self.marca2, self.chave2, ev)

    def formato(self):
        return fontes.formato_ps(self.seg, self.marca2, self.chave2)

    def eventos_ref(self):
        return fontes.eventos_fanduel(self.fd) if self.fd else []

    def mercados_ref(self, ev):
        return fontes.mercados_fanduel(self.fd, ev)

    def saude(self):
        return [f.saude() for f in [self.espn, *(f for f, _ in self.casas.values()), *([self.fd] if self.fd else []), *([self.seg] if self.seg else [])]]


class Jogo:
    def __init__(self, a):
        self.a, self.id = a, a["id"]
        self.d = self.P = self.pre = self.jogo = self.nomes = None
        self.js, self.t, self.lido, self.prox, self.erro = {}, 0.0, 0.0, 0.0, ""
        self.casas = {}                                       # casa -> {ev, lido, n, abertas, situacao, placar, parado}
        self.av, self.hist, self.ref = {}, {}, {}             # avaliações por casa · histórico de linha/odd · referência
        self.ev_ref, self.lido_ref = None, 0.0
        self.reg, self.ult_reg, self.marcos = [], -99, {}
        self.fechado = False
        self.segura = ""                                      # por que as entradas estão seguradas agora ("" = liberadas)
        self.esp, self.porque = None, ""                      # leituras seguidas com entrada pronta · por que não há entrada agora
        self.saiu = None                                      # o jogo apertou depois da 1ª múltipla: (maior vantagem, para quanto caiu, quando)
        self.aberto = {}                                      # (casa, jogador) -> última vez com linha aberta

    def vivo(self):
        return self.a["situacao"] == "in" and not self.fechado

    @property
    def dif(self):
        return abs(self.a["times"][0]["pts"] - self.a["times"][1]["pts"])

    def foco(self):
        return self.a["periodo"] >= 3 or (self.a["periodo"] == 2 and self.dif >= 15)

    def nome(self):
        c, f = self.a["times"]
        return f"{f['nome']} x {c['nome']}"

    def curto(self):
        c, f = self.a["times"]
        return f"{f['ab']} x {c['ab']}"


class Motor:
    def __init__(self, rede, guarda, tg, cfg, perfis, tecnicos, modelos, relogio=time.time, webhook=None):
        self.rede, self.g, self.tg, self.padrao, self.perfis, self.tec, self.mod, self.agora = rede, guarda, tg, cfg, perfis, tecnicos, modelos, relogio
        self.peso0 = cfg.get("peso_casa") or 0.0              # quanto a opinião da casa pesa enquanto o estudo não provar outro número
        e = guarda.ler_estado()
        self.livro = sinais.Livro(e.get("livro"))
        self.entradas = e.get("entradas", [])
        self.minha = {k: v for k, v in e.get("minha", {}).items() if str(e.get("v", "")) >= "3" or k in ("telegram", "valor_unidade", "unidade_ind", "unidade_mult", "_t")}      # do método antigo só ficam os valores que a pessoa escolheu
        self.funil = e.get("funil", {})                       # partida -> maior diferença depois de abrir a vantagem que o método pede
        self.fluxos = e.get("fluxos", {})                     # partida -> vantagem do mandante minuto a minuto (o desenho do cartão no site)
        self.textos = e.get("textos", {})                     # aviso -> texto enviado (para editar quando perder a validade)
        self.aids = e.get("aids", {})                         # entrada -> último aviso dela no Telegram (para trocar os botões)
        self.ensaio = e.get("ensaio")                         # o aviso de teste em andamento (jogo inventado), separado das entradas
        self.wh = webhook or avisos.Webhook()
        self.wh.fila = e.get("fila_wh", [])
        self.prova = e.get("prova", {})
        self.fechados = e.get("fechados", [])
        self.ola = e.get("ola", 0)                            # quando avisou, uma única vez, que está ligado
        self.pendentes = e.get("pendentes", {})               # previsões guardadas de partidas em andamento (para conferir no fim)
        self.noite_perfis = e.get("noite_perfis", "")
        self.noite_estudo = e.get("noite_estudo", "")         # última noite em que o estudo noturno foi chamado
        self.noite_fecho = e.get("noite_fecho", "")           # última noite que já teve o fechamento enviado
        self.diario = e.get("diario", {})                     # partida -> o que o robô via minuto a minuto com a vantagem aberta (conferencia.retrato)
        self.confs = e.get("confs") or self.semente()         # partida -> a conferência dela depois do jogo: teve blowout? pouparam? por que não entrou ou não bateu?
        self.visto = e.get("t", 0)                            # último sinal de vida do turno anterior
        self.treino = e.get("treino", 0)                      # última vez que chamou o treino automático (semanal)
        self.religou = e.get("religou", 0)                    # última vez que precisou religar o robô das odds
        self.trab, self.vig, self.t_vig = None, None, 0.0     # situação dos trabalhadores da nuvem
        self.pulso = time.time()                              # última volta do laço (relógio do computador), para o cão de guarda
        self.partes = e.get("partes", [])                     # partidas que já tiveram um pedaço gravado (troca de turno)
        self.estudo, self.t_est = None, 0.0                   # resultado do estudo noturno, com odds reais
        self.regs = e.get("regs", [])
        guarda.lido = e.get("lido", 0.0)
        if tg:
            tg.fila, tg.ids = e.get("fila", []), e.get("ids", {})
        self.cfg = unidades.configurar(cfg, self.minha)
        self.jogos, self.proximos, self.erros = {}, [], []
        self.t_agenda = self.t_ev = self.t_pub = self.t_rec = self.t_prox = self.t_hist = 0.0
        self.ex, self.pub = cf.ThreadPoolExecutor(10), cf.ThreadPoolExecutor(1)
        self.publicando = None
        self.conta2, self.f2, self.t2 = e.get("conta2", {}), None, 0.0      # segunda casa: consultas gastas no mês, pedido em andamento e hora do último
        self.mudou = True
        self.n, self.inicio = 0, self.agora()
        try:
            with open(os.path.join(AQUI, "modelos", "backtest.json"), encoding="utf-8") as f:
                self.backtest = json.load(f)                  # resumo da prova histórica, só para mostrar no painel
        except (OSError, ValueError):
            self.backtest = None

    @staticmethod
    def semente():
        """as noites conferidas antes de a conferência existir no robô (refeitas com os registros gravados)"""
        try:
            with open(os.path.join(AQUI, "modelos", "conferencia.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    # ------------------------------------------------------------------ utilidades
    def erro(self, onde, x):
        m = f"{onde}: {type(x).__name__} {str(x)[:140]}"
        log("ERRO", m)
        self.erros = (self.erros + [[round(self.agora()), m]])[-20:]

    def link(self, casa, ev):
        return next((c["link"].replace("{id}", str(ev)) for c in [*self.padrao["casas"], self.padrao.get("segunda") or {"nome": ""}] if c["nome"] == casa), "")

    def hoje(self):
        return noite(self.agora())

    # ------------------------------------------------------------------ 1 e 2: agenda e partidas ao vivo
    def ler_agenda(self):
        dia = self.hoje()
        for a in self.rede.agenda(dia):
            j = self.jogos.get(a["id"])
            if not j:
                j = self.jogos[a["id"]] = Jogo(a)
                j.fechado = a["id"] in self.fechados
            antes, j.a = j.a["situacao"], a
            if antes != a["situacao"]:
                log("partida", j.curto(), antes, "->", a["situacao"]); self.mudou = True
        for i in [i for i, j in self.jogos.items() if dia_jogo(j.a["inicio"]).strftime("%Y%m%d") != dia and (j.fechado or j.a["situacao"] == "pre")]:
            del self.jogos[i]
        if self.agora() - self.t_prox > 3600:
            self.t_prox = self.agora()
            amanha = (datetime.strptime(dia, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")
            self.proximos = [{"id": a["id"], "inicio": a["inicio"], "ids": [t["id"] for t in a["times"]], "nome": f"{a['times'][1]['nome']} x {a['times'][0]['nome']}"} for a in self.rede.agenda(amanha)]

    def casar_eventos(self, vivos):
        """liga cada partida da ESPN ao evento da casa pelos dois times"""
        def ligar(lista, por):
            m = {frozenset(por(e)): e for e in lista}
            return lambda j: m.get(frozenset(apelido(t["nome"]) for t in j.a["times"]))
        fs = {c: self.ex.submit(self.rede.eventos, c) for c in self.rede.casas}
        for c, f in fs.items():
            try:
                achar = ligar(f.result(25), lambda e: [apelido(t) for t in e["times"]])
            except fontes.Fora:
                continue
            for j in vivos:
                e = achar(j)
                k = j.casas.setdefault(c, {"ev": None, "lido": 0, "n": 0, "abertas": 0, "situacao": "procurando"})
                if e:
                    if k["ev"] != e["id"]:
                        log("mercado", c, "->", j.curto(), e["id"])
                    na_ordem = apelido(e["times"][0]) == apelido(j.a["times"][0]["nome"])
                    k.update({"ev": e["id"], "placar": e["placar"] if na_ordem or not e["placar"] else e["placar"][::-1], "t": e.get("t"), "parado": e["parado"], "dados": e["dados"], "visto": self.agora()})
                elif self.agora() - k.get("visto", 0) > 180:
                    k["situacao"] = "não encontrado na casa"

    # ------------------------------------------------------------------ 3 a 7: ler, projetar, comparar com o mercado
    def ler_jogo(self, j, d):
        ag = self.agora()
        if len(d["box"]) != 2 or not d["pl"]:
            return
        casa = next(t["id"] for t in j.a["times"] if t["casa"])
        P = Partida(d["pl"], d["box"], casa)
        if d["situacao"] == "in" and d["periodo"]:
            t = max(P.fim, instante(d["periodo"], d["relogio"]))
            P.fim = max(P.fim, min(t, REGULAR) if d["periodo"] <= 4 else t)
            P.corrigir_quadra(d["ativos"], t)
        else:
            t = P.fim
        if j.pre is None or any(i not in j.pre for i in P.time_de):
            meta = {"ano": j.a["ano"], "tipo": j.a["tipo"], "nota": j.a["nota"], "times": [{"id": x["id"], "ab": x["ab"]} for x in j.a["times"]]}
            j.pre = atributos.pre_jogo(P, self.perfis, meta, self.tec, dia_jogo(j.a["inicio"]), {i for a in self.proximos for i in a.get("ids", ())})
            j.nomes = sinais.Nomes({i: P.nome[i] for i in P.time_de})
        j.d, j.P, j.t, j.lido, j.erro = d, P, t, ag, ""
        fora = dict(d["fora"])
        for i in P.time_de:
            if P.stat(i, 1e9)[4] >= 6:
                fora[i] = "eliminado por faltas"
        if t >= INICIO_MODELO and d["periodo"] <= 4:
            j.jogo, j.js = analise.analisar(P, t, j.pre, self.mod, extra=fora, poupa=self.cfg.get("poupa"))
            self.apertou(j)
        elif d["periodo"] > 4:
            j.jogo = {**(j.jogo or {}), "quando": "prorrogação", "fase": "normal", "dif": j.dif, "placar": list(P.margem(1e9)), "chances": {"segue_10": 0.0, "menos5": 1.0, "virada": .5}}
            j.js = {}

    def confiavel(self, j):
        """Entrada só sai com dado fresco e placar que bate com o da casa."""
        ag = self.agora()
        if not j.jogo or not j.js:
            return "projeções começam no intervalo" if j.t < INICIO_MODELO else "prorrogação"
        if ag - j.lido > self.cfg["dado_velho"]:
            return f"estatística parada há {int(ag - j.lido)} s"
        for c, k in j.casas.items():
            if k.get("t") and ag - k.get("visto", 0) < 60 and k["t"] - j.t > self.cfg["atraso_relogio"]:
                return "a estatística está atrás do relógio da casa"
            if k.get("placar") and ag - k.get("visto", 0) < 60:
                d = sum(k["placar"]) - sum(j.jogo["placar"])
                if d > self.cfg["atraso_placar"] or -d > self.cfg["tolerancia_placar"]:      # a estatística chega sempre uns 40 s depois: atraso normal quem resolve é a espera de cada linha
                    return "a estatística está atrás do placar da casa" if d > 0 else "a casa está atrás do placar oficial"
        return ""

    def vantagem(self, j):
        """A menor entre a vantagem da estatística e a do placar da casa, que chega antes: ninguém entra num jogo que acabou de apertar."""
        c, f = j.jogo["placar"]; s = 1 if c > f else -1
        return min([abs(c - f), *(s * (k["placar"][0] - k["placar"][1]) for k in j.casas.values() if k.get("placar") and self.agora() - k.get("visto", 0) < 60)])

    def ler_mercado(self, j, casa, m):
        ag, k = self.agora(), j.casas[casa]
        k.update({"lido": ag, "n": len(m["linhas"]), "abertas": sum(l["aberto"] for l in m["linhas"])})
        k["situacao"] = "aberto" if k["abertas"] else "suspenso" if m["linhas"] else "sem mercados individuais"
        if not j.js:
            j.av[casa] = []
            return
        j.av[casa] = av = sinais.ler_linhas(m["linhas"], j.nomes, j.js, self.mod, self.cfg, j.t)
        for a in av:
            h = j.hist.setdefault(f"{casa}|{a['id']}|{a['stats']}", [])
            if a["aberto"]:
                j.aberto[casa, a["id"]] = ag
            if a["aberto"] and (not h or (h[-1][1], h[-1][2]) != (a["linha"], a["odd"])):
                h.append([round(ag), a["linha"], a["odd"], round(a["p"], 3)])
                del h[:-25]
            if a["aberto"]:
                a["espera"] = sinais.espera(h, ag, max(self.cfg["espera_estatistica"][s] for s in a["stats"].split("+")), self.cfg["salto_odd"])
                a["fora"] = "esperando a estatística" if a["espera"] else a["fora"]      # fica gravado: leitura com a conta atrasada não serve para estudo
        self.livro.seguir(j.id, casa, av, ag)
        j.segura = self.confiavel(j)
        if not j.segura and casa == self.padrao["casas"][0]["nome"]:
            self.decidir(j, casa)

    def anotar(self, j):
        """Guarda a situação minuto a minuto (com e sem oportunidade) e as previsões que serão conferidas no fim."""
        if not j.js or j.t >= REGULAR:
            return
        av = [a for l in j.av.values() for a in l if a["aberto"]]
        casa, alvo = {id(a): c for c, l in j.av.items() for a in l}, metodo.alvos(j.js)
        if j.t - j.ult_reg >= 55 and (j.jogo["dif"] >= 8 or av):
            j.ult_reg = j.t
            j.reg.append({"h": round(self.agora()), "q": round(j.t), "pl": j.jogo["placar"], "seg": j.jogo["chances"]["segue_10"], "vem": metodo.vinha(j.jogo), "fase": j.jogo["fase"], "segura": j.segura, "lida": int(any(self.agora() - k["lido"] < 90 for k in j.casas.values())),
                          "atraso": next((round(k["t"] - j.t) for k in j.casas.values() if k.get("t") and self.agora() - k.get("visto", 0) < 60), None),      # segundos de jogo que a casa está na frente da estatística
                          "j": {i: [x["resta"], x["resta_normal"], x["fica_fora"], (x.get("sai") or {}).get("3"), int(x["em_quadra"]), x["min"], x["faltas"]] for i, x in j.js.items()},
                          "l": [[a["id"], a["stats"], a["linha"], a["odd"], round(a["p_modelo"], 3), round(a["p_casa"], 3), a["fora"] or "serve", a["feito"], int(a["bb"]), casa[id(a)], round(a["p_parelho"], 3), int(a["id"] in alvo)] for a in av], "bb": sum(a["bb"] for a in av),
                          "ref": [[i, s, l, o] for (i, s), (l, o, *_) in j.ref.items()] if self.agora() - j.lido_ref < 90 else []})
            if j.jogo["dif"] >= conferencia.POUPOU:
                lida = any(self.agora() - k["lido"] < 90 for k in j.casas.values())
                self.diario.setdefault(j.id, []).append(conferencia.retrato(j.t, j.jogo["dif"], (j.segura or j.porque) if lida else "sem leitura da casa nessa hora", [a for a in av if casa[id(a)] == self.padrao["casas"][0]["nome"]], alvo, self.cfg, metodo.jogam(j.js, alvo) if alvo else None))
        for m in MARCOS:
            if m <= j.t < m + 90 and str(m) not in j.marcos and j.jogo["dif"] >= 10:
                j.marcos[str(m)] = {"t": j.t, "min": {i: [x["min"], x["resta"]] for i, x in j.js.items() if x["media"] >= 12}, "fica": {i: x["fica_fora"] for i, x in j.js.items() if x["em_quadra"] and x["media"] >= 12},
                                    "u": [[a["id"], a["stats"], a["linha"], round(a["p_modelo"], 4), round(a["p_casa"], 4)] for a in av if a["folga"] > 0]}
        self.pendentes[j.id] = j.marcos

    # ------------------------------------------------------------------ 8 a 14: a hora de entrar, a entrada e o aviso
    def anteriores(self, j):
        """as entradas que já saíram nesta partida, em ordem"""
        return [e for e in self.entradas if e["tipo"] == "multipla" and e.get("vez") and e["jogos"] == [j.id]]

    def decidir(self, j, casa):
        """Uma leitura boa do mercado: já é hora de entrar, ou de refazer? A múltipla só sai confirmada em duas leituras e, se faltar titular com o mercado suspenso, espera um pouco por ele."""
        ag, antes = self.agora(), self.anteriores(j)
        x, j.porque = metodo.escolher(j.av[casa], j.js, self.vantagem(j), j.t, ag, self.cfg, antes, metodo.vinha(j.jogo), j.saiu)
        if not x:
            j.esp = None; return
        j.esp = [j.esp[0], j.esp[1] + 1] if j.esp else [ag, 1]
        volta = [i for i in x["faltam"] if ag - j.aberto.get((casa, i), 0) < 240]      # sem linha agora, mas tinha há pouco
        if j.esp[1] >= self.cfg["leituras"] and (not volta or ag - j.esp[0] >= self.cfg["espera_todos"]):
            j.esp = j.saiu = None; self.entrar(j, casa, x, antes)

    def apertou(self, j):
        """Quem perdia encostou depois da 1ª múltipla? Desiste: para de refazer, derruba a que ainda valia e avisa uma vez só. Se a vantagem reabrir, escolher deixa sair outra múltipla e a conta recomeça dela."""
        antes = self.anteriores(j)
        j.saiu = antes[-1].get("desisti") if antes else None
        if j.saiu or not antes or not metodo.janela(j.t, 2, self.cfg):
            return
        x = metodo.desistiu(j.P.margem, j.t, metodo.desde_volta(antes), self.cfg)
        if x:
            j.saiu = antes[-1]["desisti"] = list(x); j.esp = None; self.mudou = True
            log("desistiu", j.curto(), f"de {x[0]} para {x[1]}")
            for a in antes:
                if a["estado"] == "preparada":
                    self.vencer(a, "o jogo apertou")
            if self.cfg["telegram"] and self.tg:
                self.tg.por(f"{antes[-1]['id']}|desisti", avisos.desisti(j.nome(), antes[-1]["times"][0], x, len(antes), self.cfg["volta_dif"]), silencio=True, vale=240)

    def pesos(self, j):
        """o que pesa a favor e contra o blowout deste jogo (técnicos, times, andamento)"""
        c, f = j.jogo["placar"]; T = {t["id"]: {"ab": t["ab"], **j.pre["_times"].get(t["id"], {})} for t in j.a["times"]}
        casa, fora = (next(t["id"] for t in j.a["times"] if bool(t["casa"]) == x) for x in (True, False))
        perde, ganha = (T[fora], T[casa]) if c >= f else (T[casa], T[fora])
        return metodo.pesos(perde, ganha, j.jogo["tendencia"]["linha"]) if "tec" in perde and "tec" in ganha else {"favor": [], "contra": []}

    def entrar(self, j, casa, x, antes):
        """Registra a entrada (a múltipla e a individual de quem vale sozinho e ainda não tem) e manda UMA mensagem."""
        ag, dia, c, link = round(self.agora()), self.hoje(), self.cfg, self.link(casa, j.casas[casa]["ev"])
        perde = next(t for t in j.a["times"] if t["id"] == j.js[x["sel"][0]["id"]]["time"])
        mid = f"M{dia}-{sum(e['tipo'] == 'multipla' and e['dia'] == dia for e in self.entradas) + 1}"
        base = {"estado": "preparada", "t": ag, "dia": dia, "jogos": [j.id], "partida": j.nome(), "times": [perde["ab"]], "casa": casa, "link": link, "quando": j.jogo["quando"], "dif": self.vantagem(j), "q": round(j.t)}
        ind = []
        for s in [s for s in x["sel"] if s["so"]] if c["unidade_ind"] > 0 else ():
            r = self.livro.novo(j.id, casa, s["a"], j.js[s["id"]], j.jogo, ag, j.t)
            ind.append({**base, "id": f"{j.id}|{s['id']}|{casa}|{r['n']}", "tipo": "individual", "unidades": c["unidade_ind"], "ids": [s["id"]], "de": mid, **{k: s[k] for k in ("jogador", "mercado", "stats", "linha", "odd", "p", "var")}})
        m = {**base, "id": mid, "tipo": "multipla", "vez": x["vez"], "como": x["tipo"], "subiu": x["subiu"], "joga": x["joga"], "unidades": c["unidade_mult"], "ids": sorted({s["id"] for s in x["sel"]}), "junto": [e["id"] for e in ind], "cobrir": [e["ids"][0] for e in ind], "mesma": True, "odd": x["odd"], "odd_produto": x["odd_produto"], "p": x["p"],
             "porque": x["porque"], "pesos": self.pesos(j), "pausa": metodo.pausa(j.jogo) if j.t >= metodo.FIM_3Q else "", "lista": [{**{k: s[k] for k in ("id", "jogador", "mercado", "stats", "linha", "odd", "p", "feito", "var", "so", "era") if k in s}, "jogo": j.id} for s in x["sel"]]}
        for a in antes:                                        # quem ainda não fez a anterior deve usar a nova, que tem linha melhor
            if a["estado"] == "preparada":
                self.vencer(a, f"saiu a {x['vez']}ª múltipla" + (", com linha melhor" if x["subiu"] else ""))
        self.entradas += [m, *ind]; self.mudou = True
        log("entrada", mid, f"{x['vez']}ª", x["tipo"], j.curto(), j.jogo["quando"], f"dif {m['dif']} |", ", ".join(f"{s['jogador']} {s['stats']}<{s['linha']}@{s['odd']} {s['p']:.0%}" for s in x["sel"]), f"| odd {x['odd']} chance {x['p']:.1%}" + (f" | de fora: {', '.join(x['fora'])}" if x["fora"] else ""))
        if c["telegram"] and self.tg:
            tx = avisos.entrada(m, j.nome(), perde["nome"], c)
            self.textos[mid] = [mid, tx, time.time()]; self.aids[mid] = mid
            self.tg.por(mid, tx, self.teclas(m), vale=240)
        for e in (m, *ind):
            self.contar("entrada_preparada", e)

    def ensaiar(self):
        """Manda UM aviso de teste, com jogo inventado, pelo mesmo caminho do aviso real. Não entra em self.entradas."""
        self.fim_ensaio(True)                                 # um teste por vez: o anterior perde os botões
        self.ensaio = x = ensaio.montar(self.agora(), self.hoje(), self.cfg, self.padrao["casas"][0]["nome"]); m = x["entradas"][0]; self.mudou = True
        if self.tg:
            tx = ensaio.AVISO + avisos.entrada(m, m["partida"], "Teste Azul", self.cfg)
            self.textos[m["id"]] = [m["id"], tx, time.time()]; self.aids[m["id"]] = m["id"]
            self.tg.por(m["id"], tx, self.teclas(m), vale=600)
        log("aviso de teste na fila")

    def fim_ensaio(self, ja=False):
        """o teste sai da tela sozinho e a mensagem dele perde os botões"""
        if self.ensaio and (ja or self.agora() - self.ensaio["t"] > ensaio.DURA):
            i = self.ensaio["entradas"][0]["id"]; self.ensaio = None; self.mudou = True; self.textos.pop(i, None)
            if self.tg and self.aids.pop(i, None):
                self.tg.reescrever(i, ensaio.FIM, [[]])

    def vencer(self, m, motivo):
        """A entrada deixou de valer: muda a situação dela e das individuais que vieram junto e edita a mensagem, sem mandar outra."""
        ag = round(self.agora()); self.mudou = True
        for e in [m, *(e for e in self.entradas if e["id"] in m.get("junto", ()) and e["estado"] == "preparada")]:
            e.update({"estado": "expirada", "motivo": motivo, "caiu": ag}); self.contar("entrada_expirada", e)
        x = self.textos.pop(m["id"], None)
        if x and self.tg:
            self.tg.por(f"{x[0]}|passou", avisos.passou(x[1], motivo, ag), self.teclas(m), editar=x[0])       # quem apostou antes ainda pode registrar

    def teclas(self, e):
        """botões do aviso conforme o que a pessoa já fez com a entrada"""
        n = len(e.get("junto") or ())
        return avisos.teclado(e["id"], e.get("link") or "", e.get("abrir") or e["casa"], e["estado"], f"múltipla + {n} individuais" if n else f"{avisos.uni(e.get('minhas_unidades') or e['unidades'])} a {avisos.num(e.get('minha_odd') or e['odd'], 2)}", bool(n), bool(e.get("vou")))

    def contar(self, evento, e):
        """webhook opcional: a mesma ficha que vai para o Telegram e para o painel"""
        self.wh.por(evento, {"modo": self.padrao.get("modo"), "entrada": {k: e.get(k) for k in ("id", "tipo", "vez", "como", "estado", "casa", "partida", "jogador", "mercado", "linha", "odd", "p", "unidades", "lista", "quando", "dif", "porque", "link", "motivo", "res", "final") if e.get(k) is not None}})

    def validar(self):
        """A múltipla preparada vale até faltarem 5 minutos para o fim, enquanto a vantagem não encolher (mais de `cede` abaixo da hora do aviso) e enquanto a casa mantém, em Criar Aposta, a mesma linha (ou melhor) em pelo menos metade das seleções."""
        ag, c = self.agora(), self.cfg
        for m in self.entradas:
            if m["tipo"] != "multipla" or m["estado"] != "preparada" or m.get("res") or not m.get("vez"):
                continue
            j = self.jogos.get(m["jogos"][0]); k = j.casas.get(m["casa"]) if j else None
            if j and not metodo.janela(j.t, 2, c):
                self.vencer(m, f"faltam menos de {c['janela4_ate']} minutos"); continue
            if not k or not j.js or ag - k["lido"] > 40:       # sem leitura fresca não dá para dizer nada
                continue
            av = {(a["id"], a["stats"]): a["linha"] for a in j.av.get(m["casa"], []) if a["aberto"] and a["bb"]}
            de_pe = [q["id"] for q in m["lista"] if av.get((q["id"], q["stats"]), 0) >= q["linha"]]
            dif = self.vantagem(j); caiu = dif < m["dif"] - c["cede"]
            if not caiu and 2 * len(de_pe) >= len(m["lista"]) and len(set(de_pe)) >= min(c["min_jogadores"], len(m["ids"])):
                m.pop("falha", None); continue
            m.setdefault("falha", round(ag))
            if ag - m["falha"] >= c["espera_mercado"]:         # suspensão curta é normal; só cai se durar
                self.vencer(m, f"a vantagem caiu de {m['dif']} para {dif}" if caiu else "as linhas caíram" if av else "a casa fechou o Criar Aposta")

    # ------------------------------------------------------------------ 15: resultado e aprendizado
    def fechar(self, j):
        d = self.rede.partida(j.id)
        if d["situacao"] != "post" or not d["oficial"]:
            return False
        if "FINAL" not in d["nome_st"]:                        # adiada, suspensa ou cancelada: anula
            d["oficial"] = {}
        self.livro.liquidar(j.id, d["oficial"])
        por = {f"{s['ev_id']}|{s['id']}|{s['casa']}|{s['n']}": s for s in self.livro.s.values()}
        self.seguir(j, d)
        ind, mul = [], []
        for e in self.entradas:
            if e.get("res") or j.id not in e["jogos"]:
                continue
            if e["tipo"] == "individual":
                e["final"], e["res"] = self._resultado(d["oficial"], e["ids"][0], e["stats"], e["linha"]); e["fim"] = round(self.agora())
                if e["estado"] == "preparada":
                    e.update({"estado": "expirada", "motivo": "fim de jogo"})
                s = por.get(e["id"]) or {}
                if s.get("depois"):
                    e["depois"] = avisos.depois(s["depois"], s["resta"], analise.relogio_txt(s["depois"]["saiu"]) if s["depois"]["saiu"] is not None else "")
                ind.append(e); self.contar("resultado", e)
            else:
                for q in e["lista"]:
                    if q["jogo"] == j.id:
                        q["final"], q["res"] = self._resultado(d["oficial"], q["id"], q["stats"], q["linha"])
                res, odd = unidades.liquidar_multipla([(q.get("res"), q["odd"]) for q in e["lista"]])
                if res:
                    e.update({"res": res, "fim": round(self.agora()), "final": sum(q.get("res") == "ganhou" for q in e["lista"])})
                    if any(q.get("res") in ("devolvida", "anulada") for q in e["lista"]):
                        e["odd"] = round(odd, 2)
                    if e["estado"] == "preparada":
                        e.update({"estado": "expirada", "motivo": "fim de jogo"})
                    mul.append(e); self.contar("resultado", e)
        self.conferir(j, d["oficial"]); self.veredito(j, d)
        if j.reg or any(s["ev_id"] == j.id for s in self.livro.s.values()) or d["oficial"] and j.id in self.partes:
            sn = [{"chave": k, **{c: s.get(c) for c in ("id", "nome", "stats", "linha", "odd", "p", "p_casa", "ev", "t", "dif", "quando", "final", "res", "inst", "resta", "depois")}} for k, s in self.livro.s.items() if s["ev_id"] == j.id]
            mu = [{**{c: e.get(c) for c in ("id", "vez", "como", "desisti", "t", "q", "dif", "odd", "p", "unidades", "res")}, "lista": [[q[c] for c in ("id", "stats", "linha", "odd", "p")] for q in e["lista"]]} for e in mul if e.get("vez")]
            self.regs.append({"jogo": j.id, "nome": j.nome(), "dia": self.hoje(), "inicio": j.a["inicio"], "oficial": d["oficial"], "sinais": sn, "multiplas": mu, "minutos": j.reg, "hist": j.hist})
        if (ind or mul) and self.tg and self.cfg["telegram"]:
            c, f = j.a["times"]; soma = lambda l: sum(unidades.lucro(e) for e in l); minhas = [e for e in self.minhas() if j.id in e["jogos"] and e.get("res")]
            self.tg.por(f"fim|{j.id}", avisos.resultado(f"{f['ab']} {f['pts']} x {c['pts']} {c['ab']}", ind, mul, soma(ind + mul), soma(minhas) if minhas else None, self.cfg), silencio=True)
        j.fechado = True; self.fechados = (self.fechados + [j.id])[-60:]; self.pendentes.pop(j.id, None); self.mudou = True
        log("encerrada", j.curto(), len(ind) + len(mul), "entradas")
        return True

    def seguir(self, j, d):
        """O que cada jogador avisado fez depois do aviso (saiu? voltou? quantos minutos jogou?), pelo lance a lance final."""
        if not d["oficial"] or not d.get("pl") or len(d.get("box") or ()) != 2:
            return
        try:
            P = Partida(d["pl"], d["box"], next(t["id"] for t in j.a["times"] if t["casa"]))
            for s in self.livro.s.values():
                if s["ev_id"] == j.id and s.get("inst") is not None and s["id"] in P.time_de:
                    s["depois"] = P.depois(s["id"], s["inst"])
        except (KeyError, IndexError, StopIteration, TypeError, ValueError) as x:      # é só histórico: nunca segura o resultado da partida
            self.erro("depois do aviso", x)

    def veredito(self, j, d):
        """A conferência do jogo encerrado, com ou sem entrada (conferencia.py). É só explicação: nunca segura o resultado da partida."""
        if not d["oficial"] or not d.get("pl") or len(d.get("box") or ()) != 2:
            return
        try:
            P = Partida(d["pl"], d["box"], next(t["id"] for t in j.a["times"] if t["casa"]))
            tec = {t["id"]: [z["tecnico"], z["tec"].get("p", 0)] for t in j.a["times"] for z in [(j.pre or {}).get("_times", {}).get(t["id"])] if z and z.get("tecnico")} or self.confs.get(j.id, {}).get("tec")
            x = conferencia.conferir(P, j.a["times"], self.cfg, [e for e in self.anteriores(j) if e.get("res")], self.diario.get(j.id, ()), tec)
            self.confs[j.id] = {**x, "tec": tec, "id": j.id, "dia": self.hoje(), "nome": j.nome(), "t": self.confs.get(j.id, {}).get("t") or round(self.agora())}; self.mudou = True
        except (KeyError, IndexError, StopIteration, TypeError, ValueError) as x:
            self.erro("conferência", x)

    @staticmethod
    def _resultado(of, i, stats, linha):
        o = of.get(i)
        if not o:
            return None, "anulada"
        v = sum(o[x] for x in stats.split("+"))
        return v, "devolvida" if v == linha else "ganhou" if v < linha else "perdeu"

    def conferir(self, j, of):
        """Previsto x aconteceu, somado noite após noite: é o que diz se o modelo continua valendo e se ele sabe mais que a casa."""
        pr, marcos = self.prova, j.marcos or self.pendentes.get(j.id) or {}
        if not marcos or not of:
            return
        pr["partidas"] = pr.get("partidas", 0) + 1
        for m in marcos.values():
            for i, (jog, resta) in m["min"].items():
                if i in of:
                    x = pr.setdefault("minutos", [0, 0.0, 0.0]); er = resta - max(0.0, of[i]["min"] - jog)
                    x[0] += 1; x[1] += abs(er); x[2] += er
            for i, st, linha, p, pc in m["u"]:
                if i not in of:
                    continue
                v = sum(of[i][x] for x in st.split("+"))
                if v == linha:
                    continue
                b = int(v < linha); f = pr.setdefault("under", {}).setdefault(str(min(9, int(p * 10))), [0, 0.0, 0, 0.0])
                f[0] += 1; f[1] += p; f[2] += b; f[3] += pc
                l = pr.setdefault("erro", [0, 0.0, 0.0]); q = lambda z: -math.log(max(1e-4, z if b else 1 - z))
                l[0] += 1; l[1] += q(p); l[2] += q(pc)

    def aprender(self):
        """Fim da rodada: soma as partidas da noite aos perfis dos jogadores, times e treinadores (na ordem em que começaram)."""
        dia = self.hoje()
        # sem nada somado ainda por aqui: recomeça na própria noite do último jogo dos perfis e pula os que já estão neles
        d = datetime.strptime(self.noite_perfis, "%Y%m%d") + timedelta(days=1) if self.noite_perfis else datetime.combine(dia_jogo(self.perfis.feitos), datetime.min.time())
        while d.strftime("%Y%m%d") <= dia:
            x = d.strftime("%Y%m%d"); ag = self.rede.agenda(x)
            if x == dia and (not ag or any(a["situacao"] != "post" for a in ag)):
                return False
            if any(a["situacao"] == "in" for a in ag):
                return False
            n = 0
            for a in sorted(ag, key=lambda a: a["inicio"]):
                if "FINAL" not in a["nome_st"] or a["inicio"] <= self.perfis.feitos and not self.noite_perfis:
                    continue
                g = self.rede.partida(a["id"])
                if len(g["box"]) != 2 or any(sum(1 for q in b["j"] if q[3]) != 5 for b in g["box"]):
                    continue
                P = Partida(g["pl"], g["box"], next(t["id"] for t in a["times"] if t["casa"]))
                if P.fim < 2870 or P.erros > 6:
                    continue
                self.perfis.atualizar(resumo(P, {"id": a["id"], "data": a["inicio"], "ano": a["ano"], "neutro": a["neutro"], "nota": a["nota"], "times": a["times"]}, self.tec)); n += 1
            self.noite_perfis = x
            log("perfis atualizados com a noite", x, n, "partidas")
            self.g.gravar("perfis.json.gz", self.perfis.exportar())
            d += timedelta(days=1); self.mudou = True
        return True

    def ler_estudo(self):
        """Resultado do estudo noturno (outro trabalhador): vai para o painel e, se ele provar um peso melhor para a opinião da casa, esse peso entra na conta."""
        e = self.g.ler_estudo()
        if not e:
            return
        novo = float(e["peso"]["valor"]) if (e.get("peso") or {}).get("adotado") else self.peso0
        if novo != (self.padrao.get("peso_casa") or 0.0):
            log("peso da casa na conta:", novo)
        self.estudo, self.padrao = e, {**self.padrao, "peso_casa": min(1.0, max(0.0, novo))}
        self.cfg = unidades.configurar(self.padrao, self.minha)

    def fechar_noite(self):
        """Fim da rodada: 20 minutos depois do último jogo, com a estatística conferida de novo (a liga corrige lances depois do apito). Duas mensagens: o fechamento das entradas,
        se houve alguma, e a conferência de todos os jogos (teve blowout? pouparam os titulares? por que não entrou ou não bateu?)."""
        dia = self.hoje(); T = [e for e in self.entradas if e["dia"] == dia and e.get("res")]; C = [x for x in self.confs.values() if x["dia"] == dia]
        if self.noite_fecho >= dia or not T + C or self.agora() - max([e.get("fim", 0) for e in T] + [x["t"] for x in C]) < 1200:
            return
        self.noite_fecho = dia; self.mudou = True
        try:
            self.reconferir(T)
        except (fontes.Fora, KeyError, ValueError, TypeError) as x:
            self.erro("reconferir", x)
        for j in self.jogos.values():
            if j.id in self.confs:
                try:
                    self.veredito(j, self.rede.partida(j.id))
                except fontes.Fora as x:
                    self.erro("conferência", x)
        C = [x for x in self.confs.values() if x["dia"] == dia]
        if C and self.tg and self.cfg["telegram"]:
            self.tg.por(f"conf|{dia}", avisos.conferencia(f"{dia[6:]}/{dia[4:6]}", C, list(self.confs.values())), silencio=True, vale=6 * 3600)
        if T and self.tg and self.cfg["telegram"]:
            meu = [e for e in self.minhas() if e.get("res")]; suas = [e for e in meu if e["dia"] == dia]; dm = lambda d: f"{d[6:]}/{d[4:6]}"
            sem = sum(e["tipo"] == "multipla" and e["estado"] not in ("confirmada", "descartada") for e in T)
            self.tg.por(f"noite|{dia}", avisos.fechamento(dm(dia), suas, T, sem, (dm(min(e["dia"] for e in meu)), meu) if meu else None, self.cfg), silencio=True, vale=6 * 3600)

    def reconferir(self, T):
        """refaz o resultado das entradas da noite com a estatística oficial de agora; anulada ou devolvida fica como está"""
        of = {}
        for e in T:
            Q = [e] if e["tipo"] == "individual" else e["lista"]
            if any(q.get("res") not in ("ganhou", "perdeu") for q in Q):
                continue
            for q in Q:
                g = q.get("jogo") or e["jogos"][0]
                if g not in of:
                    d = self.rede.partida(g); of[g] = d["oficial"] if d["situacao"] == "post" and "FINAL" in d["nome_st"] else {}
                i = q["id"] if q is not e else e["ids"][0]
                if i in of[g]:
                    q["final"], q["res"] = self._resultado(of[g], i, q["stats"], q["linha"])
            if e["tipo"] == "multipla":
                novo, _ = unidades.liquidar_multipla([(q["res"], q["odd"]) for q in Q])
                e.update({"res": novo, "final": sum(q["res"] == "ganhou" for q in Q)})

    def chamar_estudo(self):
        """Fim da rodada: põe o estudo noturno para trabalhar (uma vez por noite; o agendamento da manhã é a reserva)."""
        if self.noite_estudo < self.hoje() and not self.regs and (not self.publicando or self.publicando.done()):
            self.noite_estudo = self.hoje(); self.mudou = True
            log("estudo noturno:", "chamado" if self.g.disparar("blowout-estudo.yml") else "não chamado")
            if self.agora() - self.treino > 6.5 * 86400 and self.g.disparar("blowout-treino.yml"):    # semanal: ele mesmo conta se já há jogos novos suficientes
                self.treino = round(self.agora()); log("treino automático: chamado")

    def vigiar_robo(self, r):
        """O robô das odds (EV+) é outro trabalhador e nada dele muda aqui. Se ele parar, o motor o religa: os agendamentos do GitHub demoram horas."""
        fora = (self.agora() - r["t"]) / 60 if r else 0
        if fora < PARADO_EV or self.agora() - self.religou < 3600:
            return
        if self.g.disparar("robo.yml"):
            self.religou = round(self.agora()); self.mudou = True
            log(f"robô das odds sem gravar há {fora:.0f} min: religado")
            if self.tg:
                self.tg.por(f"robo|{r['t']:.0f}", avisos.robo_parado(fora, r["rodando"]), silencio=True)       # um aviso por parada

    # ------------------------------------------------------------------ painel -> motor
    def ler_recados(self):
        for r in self.g.recados():
            try:
                if r.get("m") == "cfg" and isinstance(r.get("v"), dict):
                    if r.get("t", 0) > self.minha.get("_t", 0):     # a caixa é relida com folga: o mesmo recado não vale duas vezes
                        self.minha = {**self.minha, **{k: v for k, v in r["v"].items() if k in unidades.LIMITES or k == "telegram"}, "_t": r.get("t", 0)}
                        self.cfg = unidades.configurar(self.padrao, self.minha); self.mudou = True
                        log("configuração mudada pelo painel")
                elif r.get("m") == "entrada":
                    todas = [*self.entradas, *(self.ensaio["entradas"] if self.ensaio else ())]
                    e = next((e for e in todas if e["id"] == r.get("id")), None)
                    if not e or r.get("t", 0) <= e.get("rt", 0):
                        continue
                    ac = r.get("acao"); self.mudou = True; era = bool(e.get("vou"))
                    if ac == "vou":                            # 👀 Vou fazer: só uma marca de pendente. Não muda a situação da entrada, não conta no saldo e não sai no webhook
                        if e["estado"] != "preparada":
                            continue
                        e["vou"] = round(self.agora())
                    else:
                        e.pop("vou", None)
                    # o toque na mensagem vale para tudo o que veio nela (múltipla + individuais); a ficha de uma entrada só, com odd ou "so", vale só para ela
                    junto = [] if r.get("so") or "odd" in r else [x for x in todas if x["id"] in e.get("junto", ()) and (ac == "reabrir" or x["estado"] in ("preparada", "expirada"))]
                    for x in [e] if ac == "vou" else [e, *junto]:
                        x["rt"] = r["t"]
                        if ac == "confirmar":
                            x.update({"estado": "confirmada", "minha_odd": unidades._num(r.get("odd"), x["odd"], 1.01, 1000), "minhas_unidades": unidades._num(r.get("un"), x["unidades"], 0, 100), "confirmada_em": round(self.agora())})
                            if r.get("linha") is not None and x["tipo"] == "individual":
                                x["minha_linha"] = unidades._num(r["linha"], x["linha"], 0, 200)
                        elif ac == "descartar":
                            x["estado"] = "descartada"
                        elif ac == "reabrir":
                            x["estado"] = "expirada" if x.get("caiu") or x.get("res") else "preparada"
                            for k in ("minha_odd", "minhas_unidades", "minha_linha", "confirmada_em"):
                                x.pop(k, None)
                    if self.tg and e["id"] in self.aids:
                        x = self.textos.get(e["id"])
                        if x and era != bool(e.get("vou")):
                            self.tg.reescrever(x[0], avisos.pendente(x[1]) if e.get("vou") else x[1], self.teclas(e))
                        else:
                            self.tg.trocar_botoes(self.aids[e["id"]], self.teclas(e))
                    log("recado do painel aplicado")      # o registro da nuvem é público: nada sobre as entradas da pessoa
            except (KeyError, TypeError, ValueError) as x:
                self.erro("recado", x)

    # ------------------------------------------------------------------ publicação
    def minhas(self):
        """as entradas que a pessoa confirmou, com a odd e as unidades dela"""
        out = []
        for e in self.entradas:
            if e["estado"] != "confirmada":
                continue
            r = e.get("res")
            if r and "minha_linha" in e and e.get("final") is not None:
                r = "devolvida" if e["final"] == e["minha_linha"] else "ganhou" if e["final"] < e["minha_linha"] else "perdeu"
            out.append({**e, "odd": e["minha_odd"], "unidades": e["minhas_unidades"], "res": r})
        return out

    def abriu(self, j):
        """a vantagem que o método pede, no 3º quarto ou depois? guarda a maior, para dizer no fim se foi blowout ou se apertou"""
        ok = bool(j.jogo) and j.t >= INICIO_MODELO and j.jogo["dif"] >= self.cfg["dif_entrada"]
        if ok and j.jogo["dif"] > self.funil.get(j.id, {}).get("dif", 0):
            self.funil[j.id] = {"dif": j.jogo["dif"], "quando": j.jogo["quando"], "t": round(self.agora())}
        return ok

    def painel(self):
        ag = self.agora(); dia = self.hoje(); jogos = []
        for j in sorted(self.jogos.values(), key=lambda j: (j.a["situacao"] != "in", j.a["inicio"])):
            x = {"id": j.id, "inicio": j.a["inicio"], "situacao": j.a["situacao"], "detalhe": j.a["detalhe"], "periodo": j.a["periodo"], "relogio": j.a["relogio"], "nome": j.nome(), "curto": j.curto(), "times": j.a["times"], "lido": round(j.lido), "erro": j.erro, "segura": j.segura if j.vivo() else "",
                 "casas": [{"casa": c, "link": self.link(c, k["ev"]) if k["ev"] else "", **{q: k.get(q) for q in ("n", "abertas", "situacao", "dados")}, "lido": round(k["lido"])} for c, k in j.casas.items()]}
            if j.vivo() and j.pre:
                x["treinadores"] = [{"ab": t["ab"], "nome": z["tecnico"], "amanha": bool(z.get("prox")), "ontem": bool(z.get("b2b")), **{k: round(v, 3) for k, v in z["tec"].items()}} for t in j.a["times"] for z in [j.pre["_times"].get(t["id"])] if z]
            x["desde"] = self.funil.get(j.id)
            if j.P and j.t:                                    # a vantagem do mandante minuto a minuto, do começo até agora: é o desenho do cartão no site
                self.fluxos[j.id] = [c - f for c, f in (j.P.margem(min(j.t, 60 * k)) for k in range(int(j.t // 60) + 2))]
            x["fluxo"], x["conf"] = self.fluxos.get(j.id), self.confs.get(j.id)
            if j.vivo() and j.jogo:
                self.abriu(j); x["desde"] = self.funil.get(j.id)
                x["metodo"], x["pesos"] = metodo.situacao(j.t, j.jogo["dif"], self.cfg, self.anteriores(j), j.porque, metodo.vinha(j.jogo), j.saiu), self.pesos(j)
                x["leitura"] = j.jogo
                x["jogadores"] = [{"id": i, **{k: v for k, v in q.items() if k[0] != "_"}, "at": j.d["oficial"].get(i, {}).get("fal")} for i, q in sorted(j.js.items(), key=lambda z: (z[1]["time"], -z[1]["media"]))]
            jogos.append(x)
        ent = [e for e in self.entradas if e["dia"] == dia or not e.get("res")][-120:]
        if self.ensaio:                                       # só na tela: não passa por nenhuma conta
            jogos, ent = [self.ensaio["jogo"], *jogos], [*ent, *self.ensaio["entradas"]]
        return {"v": VERSAO, "t": round(ag), "dia": dia, "modo": self.padrao.get("modo"), "peso_casa": self.cfg.get("peso_casa") or 0, "cfg_t": self.minha.get("_t", 0), "cfg": {k: self.cfg.get(k) for k in [*unidades.LIMITES, "telegram"]}, "padrao": {k: self.padrao.get(k) for k in [*unidades.LIMITES, "telegram"]}, "regra": {k: self.cfg[k] for k in ("dif_entrada", "dif_forte", "dif_refaz", "desiste_queda", "desiste_dif", "volta_dif", "janela4_ate", "max_multiplas", "metodo_desde")},
                "limites": unidades.LIMITES, "jogos": jogos, "entradas": ent, "proximos": self.proximos, "casa": self.padrao["casas"][0]["nome"],
                "exposicao": {"modelo": unidades.exposicao(self.entradas, dia), "minha": unidades.exposicao(self.minhas(), dia)}, "fontes": self.rede.saude(), "segunda": {"nome": (self.padrao.get("segunda") or {}).get("nome"), "ligada": bool(getattr(self.rede, "seg", None)), "mes": (self.padrao.get("segunda") or {}).get("mes"), **{k: self.conta2.get(k) for k in ("n", "hoje", "teto", "formato")}}, "trabalhadores": self.trab, "erros": self.erros[-8:], "inicio": round(self.inicio), "ciclos": self.n, "modelo": self.mod.info,
                "telegram": {"fila": len(self.tg.fila), "erro": self.tg.erro} if self.tg else None, "webhook": {"fila": len(self.wh.fila), "erro": self.wh.erro, "n": self.wh.n} if self.wh.url else None}

    def historico(self):
        fim = [e for e in self.entradas if e.get("res")]
        return {"t": round(self.agora()), "exposicao": {"modelo": unidades.exposicao(self.entradas), "minha": unidades.exposicao(self.minhas())}, "prova": self.prova, "conferencia": list(self.confs.values()), "balanco": conferencia.balanco(self.confs.values()), "real": self.estudo, "backtest": self.backtest,
                "entradas": [{k: v for k, v in e.items() if k not in ("motivos", "riscos", "onde", "link", "pernas", "junto", "tentou")} for e in fim[-400:]]}

    def estado(self):
        lim = self.agora() - 4 * 86400
        self.livro.s = {k: s for k, s in self.livro.s.items() if s["t"] > lim or s["estado"] == "ativo"}
        self.textos = {k: v for k, v in self.textos.items() if v[2] > time.time() - 86400}
        self.entradas = self.entradas[-4000:]; self.aids = dict(list(self.aids.items())[-300:])
        self.diario, self.confs = dict(list(self.diario.items())[-20:]), dict(list(self.confs.items())[-300:])
        return {"v": VERSAO, "t": round(self.agora()), "diario": self.diario, "confs": self.confs, "conta2": self.conta2, "funil": dict(list(self.funil.items())[-60:]), "fluxos": dict(list(self.fluxos.items())[-30:]), "treino": self.treino, "religou": self.religou, "livro": self.livro.exportar(), "entradas": self.entradas, "minha": self.minha, "textos": self.textos, "prova": self.prova, "fechados": self.fechados, "pendentes": self.pendentes, "noite_perfis": self.noite_perfis, "noite_estudo": self.noite_estudo, "noite_fecho": self.noite_fecho, "partes": self.partes[-40:], "ola": self.ola,
                "lido": self.g.lido, "regs": self.regs, "fila": self.tg.fila if self.tg else [], "ids": self.tg.ids if self.tg else {}, "aids": self.aids, "ensaio": self.ensaio, "fila_wh": self.wh.fila}

    def publicar(self, ja=False):
        ag = self.agora(); vivos = any(j.vivo() for j in self.jogos.values())
        esp = self.cfg["ritmo"]["publicar"] if vivos else self.cfg["ritmo"]["publicar_parado"]
        if not ja and ag - self.t_pub < (10 if self.mudou else esp):
            return
        if self.publicando and not self.publicando.done():
            if not ja:
                return
            self.publicando.result(120)
        if self.publicando and self.publicando.exception():
            self.erro("publicar", self.publicando.exception())
        self.t_pub, self.mudou = ag, False
        if ja:                                                # troca de turno no meio da partida: guarda a parte já registrada
            for j in self.jogos.values():
                if j.reg and not j.fechado:
                    self.regs.append({"jogo": j.id, "nome": j.nome(), "dia": self.hoje(), "inicio": j.a["inicio"], "parte": round(ag), "minutos": j.reg, "hist": j.hist})
                    j.reg = []
                    self.partes = [i for i in self.partes if i != j.id] + [j.id]
        publico = {"segunda": {"ligada": bool(getattr(self.rede, "seg", None)), "consultas": self.conta2.get("n", 0), "ultima": self.conta2.get("ult"), "prova": (self.conta2.get("formato") or {}).get("linhas")}, "atualizado": round(ag), "versao": VERSAO, "vivos": sum(j.vivo() for j in self.jogos.values()), "partidas": len(self.jogos), "fontes_fora": [f["nome"] for f in self.rede.saude() if f["situacao"] == "pausada"], "erros_recentes": sum(1 for t, _ in self.erros if ag - t < 600),
                   "telegram": {"entregues": self.tg.n, "fila": len(self.tg.fila), "erro": self.tg.erro} if self.tg else None}
        hist = self.historico() if ja or ag - self.t_hist > 900 or not vivos else None
        if hist:
            self.t_hist = ag
        # copia agora (o laço continua mexendo nos dados enquanto o envio acontece)
        p, h, e, regs = json.dumps(self.painel(), ensure_ascii=False), hist, json.loads(json.dumps(self.estado(), ensure_ascii=False)), list(self.regs)

        def enviar():
            for r in regs:                                    # registros da noite: um arquivo por partida, para estudar depois
                if self.g.registro(f"{r['dia']}_{r['jogo']}{'-' + str(r['parte']) if r.get('parte') else ''}.jsonl.gz", [{k: v for k, v in r.items() if k != "minutos"}, *r["minutos"]]):
                    self.regs.remove(r)
            e["regs"] = [r for r in e["regs"] if r in self.regs]
            self.g.gravar_estado(e)
            self.g.publicar(publico, json.loads(p), h)
        self.publicando = self.pub.submit(enviar)
        if ja:
            self.publicando.result(180)

    # ------------------------------------------------------------------ laço
    def ciclo(self):
        """Uma volta. Nada aqui derruba o motor: cada partida e cada fonte falha sozinha."""
        ag = self.agora(); self.n += 1; r = self.cfg["ritmo"]
        vivos = [j for j in self.jogos.values() if j.vivo()]
        perto = any(j.a["situacao"] == "pre" and _epoca(j.a["inicio"]) - ag < 900 for j in self.jogos.values())
        if ag - self.t_agenda >= (r["agenda"] if vivos else 60 if perto else r["parado"]):
            self.t_agenda = ag
            try:
                self.ler_agenda()
            except fontes.Fora as x:
                self.erro("agenda", x)
        vivos = [j for j in self.jogos.values() if j.vivo()]
        devem = [j for j in vivos if ag >= j.prox]
        if devem and ag - self.t_ev >= r["foco"] - 1:         # placar e relógio da casa: um pedido só para todas as partidas
            self.t_ev = ag
            self.casar_eventos(vivos)
        fs = {}
        for j in devem:
            j.prox = ag + (r["foco"] if j.foco() else r["calmo"])
            fs[j.id] = (self.ex.submit(self.rede.partida, j.id), {c: self.ex.submit(self.rede.mercados, c, k["ev"]) for c, k in j.casas.items() if k["ev"] and c in self.rede.casas})
        if getattr(self.rede, "seg", None):
            try:
                self.segunda(vivos)
            except Exception as x:  # noqa: BLE001
                self.erro("segunda casa", x); log(traceback.format_exc()[-600:])
        if any(j.foco() for j in vivos) and self.cfg.get("referencia_fanduel"):
            self.referencia([j for j in vivos if j.foco()])
        for j in devem:
            fe, fm = fs[j.id]
            try:
                self.ler_jogo(j, fe.result(30))
            except fontes.Fora as x:
                j.erro = str(x)
            except Exception as x:  # noqa: BLE001
                j.erro = f"{type(x).__name__}"; self.erro(f"leitura {j.curto()}", x); log(traceback.format_exc()[-600:])
            for c, f in fm.items():
                try:
                    self.ler_mercado(j, c, f.result(30))
                except fontes.Fora as x:
                    j.casas[c]["situacao"] = "sem leitura"
                except Exception as x:  # noqa: BLE001
                    self.erro(f"mercado {j.curto()}", x); log(traceback.format_exc()[-600:])
            try:
                self.anotar(j)
            except Exception as x:  # noqa: BLE001
                self.erro("anotar", x)
        try:
            self.validar()
        except Exception as x:  # noqa: BLE001
            self.erro("validade", x); log(traceback.format_exc()[-600:])
        for j in self.jogos.values():
            if j.a["situacao"] == "post" and not j.fechado and ag >= j.prox:
                j.prox = ag + 45
                try:
                    self.fechar(j)
                except fontes.Fora as x:
                    self.erro("encerrar", x)
        if self.jogos and not vivos and all(j.a["situacao"] == "post" and j.fechado for j in self.jogos.values()) or (not self.jogos and self.n % 20 == 1):
            if self.noite_perfis < self.hoje():
                try:
                    self.aprender()
                except (fontes.Fora, KeyError, ValueError) as x:
                    self.erro("aprender", x)
            if self.jogos and self.noite_perfis >= self.hoje():
                self.chamar_estudo()
            if self.jogos:
                self.fechar_noite()
        if ag - self.t_est >= 1800:
            self.t_est = ag
            try:
                self.ler_estudo()
            except (OSError, ValueError, KeyError, TypeError) as x:
                self.erro("estudo", x)
        if self.vig and self.vig.done():                      # a consulta corre em paralelo: nunca segura a leitura das partidas
            self.trab = self.vig.result() or self.trab; self.vigiar_robo((self.vig.result() or {}).get("robo")); self.vig = None
        elif not self.vig and ag - self.t_vig >= 600:
            self.t_vig = ag; self.vig = self.ex.submit(self.g.trabalhadores)
        if ag - self.t_rec >= r["recados"]:
            self.t_rec = ag
            try:
                self.ler_recados()
            except (OSError, ValueError) as x:
                self.erro("recados", x)
        self.fim_ensaio()
        if self.tg:
            self.tg.entregar()
        self.wh.entregar()
        try:
            self.publicar()
        except Exception as x:  # noqa: BLE001
            self.erro("publicar", x); log(traceback.format_exc()[-600:])
        return bool(vivos)

    # ------------------------------------------------------------------ segunda casa, por fornecedor com consultas contadas: só leitura para estudo, não gera entrada
    def cota2(self):
        """quantas consultas ainda cabem hoje: divide o que sobrou do mês pelas noites que faltam, com folga para noite cheia"""
        c, ag = self.conta2, self.agora() - 10 * 3600
        d = time.gmtime(ag); mes, dia = time.strftime("%Y%m", d), time.strftime("%Y%m%d", d)
        if c.get("mes") != mes:
            c.update({"mes": mes, "n": 0})
        if c.get("dia") != dia:
            faltam = (datetime(d.tm_year + d.tm_mon // 12, d.tm_mon % 12 + 1, 1) - datetime(d.tm_year, d.tm_mon, d.tm_mday)).days
            sobra = max(0, self.padrao["segunda"]["mes"] - c["n"])
            c.update({"dia": dia, "hoje": 0, "teto": min(sobra, max(20, round(2 * sobra / faltam)))})
        return min(c["teto"] - c["hoje"], self.padrao["segunda"]["mes"] - c["n"])

    def alvo2(self, j):
        """vale gastar consulta com esta partida agora? só com a vantagem que o método pede"""
        s = self.padrao["segunda"]
        if not j.js or not j.jogo or self.agora() - j.lido > self.cfg["dado_velho"] or not s["resta"][0] <= j.jogo.get("resta", 0) <= s["resta"][1]:
            return False
        return self.abriu(j) and bool(metodo.alvos(j.js))

    def segunda(self, vivos):
        s, ag, c = self.padrao["segunda"], self.agora(), self.conta2
        nome = s["nome"]
        for j in self.jogos.values():                         # leitura velha não fica no registro
            if nome in j.casas and ag - j.casas[nome]["lido"] > 2 * s["foco"]:
                j.av.pop(nome, None)
        if self.f2:
            if not self.f2[0].done():
                return
            f, js, prova = self.f2; self.f2 = None
            try:
                r = f.result()
            except fontes.Fora as x:
                self.erro(nome, x); return
            if prova:
                c["formato"] = {k: r[k] for k in ("jogos", "linhas", "jogadores", "link")}; self.mudou = True
                log(nome, "formato:", r); return
            por = {frozenset(apelido(t) for t in e["times"]): e for e in r}
            for j in js:
                e = por.get(frozenset(apelido(t["nome"]) for t in j.a["times"]))
                k = j.casas.setdefault(nome, {"ev": None, "lido": 0, "n": 0, "abertas": 0, "situacao": "procurando"})
                if not e:
                    k["situacao"] = "não encontrado na casa"; continue
                k.update({"ev": e["slug"], "id2": e["id"], "dados": "PulseScore"})
                if e["placar"] and j.jogo and abs(sum(e["placar"]) - sum(j.jogo["placar"])) > s["tolerancia"]:
                    k["situacao"] = "leitura atrasada"; log(nome, j.curto(), "placar", e["placar"], "contra", j.jogo["placar"]); continue
                for l in e["linhas"]:
                    l["jogador"] = next((n for n in l["nomes"] if j.nomes.achar(n)), l["jogador"])
                self.ler_mercado(j, nome, e)
                if e["tipos"] and not e["linhas"]:
                    k["vazio"] = k.get("vazio", 0) + 1; k["situacao"] = "sem mercados individuais"
                    c["diag"] = [round(ag), j.curto(), e["placar"], e["atualizado"], e["tipos"]]
                c["ult"] = [round(ag), k["n"], k["abertas"], len({a["id"] for a in j.av.get(nome, [])})]      # hora, unders, abertos, jogadores reconhecidos
                log(nome, j.curto(), k["n"], "unders,", k["abertas"], "abertos,", len(j.av.get(nome, [])), "com jogador reconhecido | consultas no mês", c["n"])
            return
        if not self.rede.seg.livre():
            return
        js = [j for j in vivos if self.alvo2(j)]
        js = [j for j in js if j.casas.get(nome, {}).get("vazio", 0) < 2]      # o fornecedor não trouxe jogador nesta partida: não gasta mais
        if not js:
            if not (c.get("formato") or {}).get("linhas") and c.get("provou") != self.hoje() and any(j.a["situacao"] == "pre" and _epoca(j.a["inicio"]) - ag < 5 * 3600 for j in self.jogos.values()) and self.cota2() > 0:
                c["provou"] = self.hoje(); self.gastar2(self.ex.submit(self.rede.formato), [], True)
            return
        if ag - self.t2 < s["calmo"] or self.cota2() <= 0:
            return
        self.t2 = ag
        so = js[0].casas.get(nome, {}).get("id2") if len(js) == 1 else None
        self.gastar2(self.ex.submit(self.rede.segunda, so), js, False)

    def gastar2(self, f, js, prova):
        self.conta2["n"] += 1; self.conta2["hoje"] += 1; self.f2 = (f, js, prova)

    def referencia(self, js):
        """FanDuel ao vivo: só mostra no painel e guarda para estudo; não decide nada."""
        ag = self.agora()
        js = [j for j in js if ag - j.lido_ref >= self.cfg["ritmo"]["fanduel"]]
        if not js:
            return
        for j in js:
            j.lido_ref = ag
        try:
            if any(not j.ev_ref for j in js):
                ev = {frozenset(apelido(t) for t in e["nome"].split(" @ ")): e["id"] for e in self.rede.eventos_ref()}
                for j in js:
                    j.ev_ref = ev.get(frozenset(apelido(t["nome"]) for t in j.a["times"]))
            for j in js:
                if j.ev_ref and j.nomes:
                    j.ref = {(i, sinais.chave_stat(l["stats"])): (l["linha"], l["menos"], l["mais"]) for l in self.rede.mercados_ref(j.ev_ref) if l["aberto"] and (i := j.nomes.achar(l["jogador"]))}
        except fontes.Fora:
            pass

    def cao_de_guarda(self, acabou, limite=TRAVADO, sair=os._exit):
        """Se o laço travar (uma leitura que nunca volta), encerra o processo: o próximo turno já está na fila e assume do último estado salvo."""
        while not acabou.wait(min(30, limite / 4)):
            if time.time() - self.pulso > limite:
                log(f"laço parado há {time.time() - self.pulso:.0f} s: encerrando para o próximo turno assumir")
                sair(3); return

    def rodar(self, minutos):
        fim = time.time() + minutos * 60
        self.pulso = time.time(); acabou = threading.Event(); threading.Thread(target=self.cao_de_guarda, args=(acabou,), daemon=True).start()
        parar = []
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: parar.append(1))
        log(f"BLOWOUT ENGINE {VERSAO} ligado por {minutos:g} min | modelo de {self.mod.info.get('treinado_em')} com {self.mod.info.get('jogos')} jogos | {len(self.entradas)} entradas guardadas")
        if self.tg and self.cfg["telegram"] and not self.ola:
            self.ola = round(self.agora()); self.tg.por("ola", avisos.ligado(self.cfg), silencio=True)
        fora = (self.agora() - self.visto) / 60 if self.visto else 0
        if fora > 20:                                         # parado, o motor salva a cada 10 min; a troca de turno leva até 3
            log(f"voltando depois de {fora:.0f} min parado")
            if self.tg and self.cfg["telegram"]:
                self.tg.por(f"volta|{round(self.visto)}", avisos.voltou(fora), silencio=True)
        while time.time() < fim and not parar:
            t = self.pulso = time.time()
            try:
                vivo = self.ciclo()
            except Exception as x:  # noqa: BLE001
                vivo = True; self.erro("ciclo", x); log(traceback.format_exc()[-900:])
            if self.n % 100 == 1:
                log("ciclo", self.n, "| ao vivo:", [f"{j.curto()} {j.jogo['quando'] if j.jogo else j.a['detalhe']}" for j in self.jogos.values() if j.vivo()], "| entradas valendo:", sum(e["tipo"] == "multipla" and e["estado"] == "preparada" for e in self.entradas))
            espera = max(0.5, (2.0 if vivo else 10.0) - (time.time() - t))
            while espera > 0 and not parar:
                time.sleep(min(1, espera)); espera -= 1
        log("desligando:", "pedido do sistema" if parar else "fim do turno"); self.pulso = time.time()
        try:
            self.publicar(ja=True)
        except Exception as x:  # noqa: BLE001
            log("não consegui publicar no fim:", type(x).__name__, str(x)[:150])
        acabou.set()


def _epoca(iso):
    try:
        return datetime.strptime(iso.replace("Z", ""), "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def criar(pasta=None):
    amb = lambda k: os.environ.get(k, "").strip()
    with open(os.path.join(AQUI, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    nuvem = bool(amb("GITHUB_ACTIONS"))
    g = Guarda(pasta or os.path.join(os.path.dirname(AQUI), ".blowout"), amb("GITHUB_REPOSITORY") if nuvem else "", amb("GITHUB_TOKEN") if nuvem else "", amb("SITE_SENHA"), amb("TELEGRAM_TOKEN"), amb("CADERNETA_TOKEN") if nuvem else "")
    g.ligar()
    if nuvem and not g.preparar_sal():
        log("AVISO: sem a chave do site o painel não é publicado (nada sai aberto)")
    p = g.ler("perfis.json.gz")
    if not p:
        with gzip.open(os.path.join(AQUI, "modelos", "perfis.json.gz"), "rt", encoding="utf-8") as f:
            p = json.load(f)
    tg = avisos.Telegram(amb("TELEGRAM_TOKEN"), amb("TELEGRAM_CHAT_ID")) if amb("TELEGRAM_TOKEN") and amb("TELEGRAM_CHAT_ID") else None
    return Motor(Rede(cfg, amb("PULSESCORE_KEY")), g, tg, cfg, Perfis(p), carregar_tecnicos(os.path.join(AQUI, "treinadores.json")), Modelos(mais_novo(*[c for c in (os.path.join(AQUI, "modelos", "modelos.json.gz"), g.baixar_modelo()) if c])), webhook=avisos.Webhook(amb("BLOWOUT_WEBHOOK"), amb("BLOWOUT_WEBHOOK_CHAVE")))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutos", type=float, default=330)
    ap.add_argument("--pasta")
    ap.add_argument("--ensaio", action="store_true", help="manda um aviso de teste, com jogo inventado, ao ligar")
    a = ap.parse_args(); mt = criar(a.pasta)
    if a.ensaio:
        mt.ensaiar()
    mt.rodar(a.minutos)
    sys.stdout.flush(); os._exit(0)                           # tudo já foi salvo: uma leitura presa não segura a troca de turno
