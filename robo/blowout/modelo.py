"""BLOWOUT ENGINE - usa os modelos treinados sem nenhuma biblioteca (roda igual no computador e na nuvem).

Modelos (blowout/modelos/modelos.json.gz), todos treinados com jogos reais de 2021 até hoje por pesquisa/treino.py:
- minutos: chance de cada fatia do tempo restante que o jogador ainda vai jogar (inclui 0 = não joga mais)
- saida:   em quantos minutos ele deve sair de quadra (só para quem está em quadra)
- fica:    chance de sair (ou estar fora) e não voltar mais
- taxa_*:  produção por minuto daqui para a frente (pontos, rebotes, assistências, cestas de 3)
- placar:  quanto a diferença deve mudar e a chance de o time de trás encostar
"""
import gzip, json, math
from array import array

from .atributos import vetor, STATS, PASSO

F1 = 0.06                                                     # parte dos pontos (fora as cestas de 3) que vem de 1 em 1


class Arvores:
    """Árvores do LightGBM em vetores: vai para a esquerda quando valor <= corte."""

    def __init__(self, d):
        self.cols, self.k, self.t = d["cols"], d["classes"], d["arvores"]

    def bruto(self, x, extra=None):
        v = array("f", vetor(x, self.cols) if extra is None else vetor(x, self.cols) + extra)
        s = [0.0] * self.k
        k = self.k
        for n, (f, c, e, d, folha) in enumerate(self.t):
            i = 0
            while i >= 0:
                i = e[i] if v[f[i]] <= c[i] else d[i]
            s[n % k] += folha[~i]
        return s


def softmax(s):
    m = max(s)
    e = [math.exp(v - m) for v in s]
    t = sum(e)
    return [v / t for v in e]


def sigmoide(v):
    return 1 / (1 + math.exp(-v)) if v > -500 else 0.0


def normal(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


# ------------------------------------------------------------------ distribuições de contagem
def poisson(mu, n):
    """chance de 0..n-1 (o resto fica na cauda)"""
    p = [math.exp(-mu)]
    for j in range(1, n):
        p.append(p[-1] * mu / j)
    return p


def pontos(mu, mu3, n):
    """Poisson composta: cestas de 3, cestas/lances de 2 e lances livres de 1."""
    l3 = min(mu3, mu * 0.3)
    r = max(0.0, mu - 3 * l3)
    l1 = r * F1
    l2 = (r - l1) / 2
    p = [math.exp(-(l1 + l2 + l3))]
    a1, a2, a3 = l1, 2 * l2, 3 * l3
    for j in range(1, n):
        v = a1 * p[j - 1]
        if j > 1:
            v += a2 * p[j - 2]
        if j > 2:
            v += a3 * p[j - 3]
        p.append(v / j)
    return p


def soma(a, b, n):
    """distribuição da soma de duas contagens independentes, até n-1"""
    return [sum(a[i] * b[j - i] for i in range(max(0, j - len(b) + 1), min(j, len(a) - 1) + 1)) for j in range(n)]


# ------------------------------------------------------------------ o que uma linha de aposta diz sobre a média do jogador
VAR_MEDIA = {"pts": 2.75, "reb": 1.7, "ast": 1.7, "tri": 1.45}      # variância/média de uma partida inteira (inclui a incerteza dos minutos)


def media_da_linha(linha, p_menos, stats, resto=False):
    """Média esperada que faz a linha ter exatamente essa chance de "menos" (binomial negativa: a média fica acima da mediana)."""
    fi = 1.2 if resto else sum(VAR_MEDIA[s] for s in stats) / len(stats)
    alvo, k = min(0.97, max(0.03, p_menos)), max(0, int(math.floor(linha)))

    def ate(m):
        r, q = m / (fi - 1), 1 - 1 / fi
        p = t = fi ** -r
        for j in range(1, k + 1):
            p *= (r + j - 1) / j * q; t += p
        return t
    a, b = 0.02, 95.0
    for _ in range(36):
        m = (a + b) / 2
        a, b = (m, b) if ate(m) > alvo else (a, m)
    return (a + b) / 2


def mais_novo(*caminhos):
    """O arquivo de modelo com o treino mais recente entre os que existem e abrem bem. O primeiro é o do pacote: vale em caso de empate ou de arquivo estragado."""
    bom = None
    for c in caminhos:
        try:
            m = Modelos(c)                                     # faz uma conta inteira de exemplo: arquivo cortado ou sem alguma parte não passa
            x = {**{k: 0.0 for a in m.a.values() for k in a.cols}, **{q + s: 10.0 for q in ("r_", "rr_", "h_") for s in STATS}, "resta": 10.0, "margem": 20.0, "abs_m": 20.0, "fundo": 0.0, "fundo_adv": 0.0}
            p, _ = m.minutos(x); u = m.under(m.producao(x), ("pts", "reb", "ast"), 6.5)[0]; m.normal(x); m.saida(x); m.fica_fora(x); m.d["placar"]["volta"]["menos10"]
            if abs(sum(p) - 1) > 1e-6 or not 0 < u < 1 or not m.info.get("treinado_em"):
                continue
        except (OSError, ValueError, KeyError, IndexError, TypeError, EOFError):
            continue
        if bom is None or m.info["treinado_em"] > bom[0]:
            bom = (m.info["treinado_em"], c)
    return bom[1] if bom else caminhos[0]


class Pausa:
    """Chance de um titular em quadra sair ATÉ a próxima pausa (tempo ou fim do quarto) e de sair e não voltar mais (pesquisa/saida_pausa.py).
    Só informa na tela: nenhuma conta do método usa. Vale do 3º quarto em diante, que foi onde se mediu."""

    def __init__(self, caminho):
        with gzip.open(caminho, "rt", encoding="utf-8") as f:
            d = json.load(f)
        self.a, self.info, self.prova = {k: Arvores(v) for k, v in d["arvores"].items()}, d["info"], d["prova"]

    def chance(self, x):
        y = {**x, "no_quarto": x["resta"] % 12}
        sai = sigmoide(self.a["sai"].bruto(y)[0])
        return sai, min(sai, sigmoide(self.a["vez"].bruto(y)[0]))


class Modelos:
    def __init__(self, caminho):
        with gzip.open(caminho, "rt", encoding="utf-8") as f:
            d = json.load(f)
        self.d = d
        self.a = {k: Arvores(v) for k, v in d["arvores"].items()}
        self.medias, self.prorr = d["medias"], d["prorrogacao"]
        self.saidas = d["saidas"]
        self.info = d.get("info", {})
        self.cal = d.get("calibracao", {})

    # -------------------------------------------------------------- minutos e substituição
    def minutos_classe(self, resta):
        """minutos que cada classe representa, dado o tempo restante"""
        return [m * resta for m in self.medias] + [resta + self.prorr]

    def minutos(self, x):
        """(chances por classe, minutos por classe)"""
        return softmax(self.a["minutos"].bruto(x)), self.minutos_classe(max(0.05, x["resta"]))

    def normal(self, x):
        """O mesmo jogador, no mesmo minuto, se o jogo estivesse parelho (3 pontos): serve de comparação."""
        s = 1 if x["margem"] >= 0 else -1
        y = {**x, "margem": 3 * s, "abs_m": 3, "d2": 0, "d4": 0, "d8": 0, "max_m": 6 * s, "m_resta": 3 / max(0.5, x["resta"] ** 0.5), "fundo": min(1, x["fundo"]), "fundo_adv": min(1, x["fundo_adv"])}
        return self.minutos(y)

    def saida(self, x):
        """{minutos: chance acumulada de já ter saído} e o minuto mais provável (mediana)"""
        p = softmax(self.a["saida"].bruto(x))
        ac, s = {}, 0.0
        for m, v in zip(self.saidas, p):
            s += v
            ac[m] = s
        med, ant, sa = None, 0.0, 0.0
        for m, v in zip(self.saidas, p):
            if sa + v >= 0.5:
                med = ant + (m - ant) * (0.5 - sa) / max(1e-9, v)
                break
            sa += v; ant = m
        return ac, med

    def fica_fora(self, x):
        return sigmoide(self.a["fica"].bruto(x)[0])

    # -------------------------------------------------------------- produção
    def taxas(self, x, parte):
        """produção esperada por minuto, para quem joga essa parte do tempo restante"""
        out = {}
        for s in STATS:
            r = max(0.05, x["r_" + s])
            ex = [math.log(max(0.05, x["rr_" + s]) / r), math.log(max(0.05, x["h_" + s]) / r), math.log(r), parte]
            out[s] = r / 36 * math.exp(self.a["taxa_" + s].bruto(x, ex)[0])
        return out

    def producao(self, x, p=None, m=None):
        """Lista de (chance da classe, minutos, {estatística: média}) — a base das contas de under."""
        if p is None:
            p, m = self.minutos(x)
        resta = max(0.05, x["resta"])
        out = []
        for pk, mk in zip(p, m):
            if mk <= 0:
                out.append((pk, 0.0, None))
                continue
            t = self.taxas(x, min(1.5, mk / resta))
            out.append((pk, mk, {s: v * mk for s, v in t.items()}))
        return out

    def dist(self, prod, stats, n):
        """distribuição (0..n-1) da soma das estatísticas pedidas daqui até o fim"""
        tot = [0.0] * n
        for pk, mk, mu in prod:
            if mu is None:
                tot[0] += pk
                continue
            d = None
            for s in stats:
                q = pontos(mu["pts"], mu["tri"], n) if s == "pts" else poisson(mu[s], n)
                d = q if d is None else soma(d, q, n)
            for j in range(n):
                tot[j] += pk * d[j]
        return tot

    def under(self, prod, stats, folga):
        """chance de fazer no máximo `folga` a mais (linha - já feito). Devolve (chance, chance de empate com a linha)."""
        if folga < 0:
            return 0.0, 0.0
        n = int(math.floor(folga + 1e-9)) + 1
        d = self.dist(prod, stats, n)
        empate = d[-1] if abs(folga - round(folga)) < 1e-9 else 0.0
        return self.calibrar("+".join(stats), sum(d) - empate, empate)

    def calibrar(self, ch, p, empate=0.0):
        a, b = self.cal.get(ch, self.cal.get("*", (0.0, 1.0)))
        p = min(1 - 1e-6, max(1e-6, p))
        return min(1 - empate, sigmoide(a + b * math.log(p / (1 - p)))), empate

    # -------------------------------------------------------------- placar
    def placar(self, g):
        """g: valores do time que está NA FRENTE. Chance de a diferença crescer/cair nos próximos minutos e de o jogo voltar."""
        q, out = self.d["placar"], {}
        for h, c in q["passos"].items():
            hh = min(float(h), g["resta"])
            if hh <= 0:
                continue
            mu = c["b0"] + c["margem"] * g["abs_m"] + c["elo"] * g["elo_dif"] + c["d4"] * g["d4"] + c["tit"] * (g["tit_q"] - g["tit_adv"])
            mu *= hh / float(h)
            sd = c["sd"] * (hh / float(h)) ** 0.5
            out[h] = {"cresce": 1 - normal((0.5 - mu) / sd), "cai": normal((-0.5 - mu) / sd)}
        for nome, c in q["volta"].items():
            z = c["b0"] + c["z"] * (g["abs_m"] - c["alvo"]) / max(0.7, g["resta"]) ** 0.5 + c["elo"] * g["elo_dif"] + c["tit"] * (g["tit_q"] - g["tit_adv"]) + c["resta"] * g["resta"]
            out[nome] = 1.0 if g["abs_m"] < c["alvo"] else sigmoide(z)
        return out
