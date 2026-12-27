"""Peças usadas pelos estudos e pelo treino (só no computador; o motor não precisa de numpy)."""
import numpy as np

# parte do tempo restante que o jogador ainda vai jogar, em classes (0 = não joga mais)
CORTES = [0.0, 0.15, 0.30, 0.45, 0.60, 0.75, 0.90, 1.0005]
N_MIN = len(CORTES) + 1                                       # 0 | até .15 | ... | até 1.0 | prorrogação
SAIDAS = [1, 2, 3, 4, 5, 7, 10]                               # minutos até sair de quadra
N_SAI = len(SAIDAS) + 1                                       # última classe: fica mais de 10 min ou até o fim


class Base:
    def __init__(self, D):
        z = np.load(f"{D}/base.npz")
        self.X, self.Y, self.K, self.ano, self.dia = z["X"], z["Y"], z["K"], z["ano"], z["dia"]
        self.cols, self.alvos = list(z["colunas"]), list(z["alvos"])
        self.C = {c: n for n, c in enumerate(self.cols)}
        self.A = {c: n for n, c in enumerate(self.alvos)}
        self.jogo, self.seg = self.K[:, 0], self.K[:, 1]
        self.resta = (2880 - self.seg) / 60.0
        self.frac = self.y("resta_seg") / 60 / self.resta

    def x(self, c):
        return self.X[:, self.C[c]]

    def arredondar(self, passo):
        """mesmo arredondamento que atributos.vetor faz ao vivo"""
        for c, p in passo.items():
            self.X[:, self.C[c]] = np.round(self.X[:, self.C[c]] / p) * p

    def y(self, c):
        return self.Y[:, self.A[c]]

    def classe_min(self):
        f = self.frac
        c = np.searchsorted(np.array(CORTES[1:]), f, side="left") + 1
        c[f <= 1e-6] = 0
        return c

    def classe_sai(self):
        return np.searchsorted(np.array(SAIDAS, dtype=float), self.y("sai_em"), side="left")


def ll_multi(p, c):
    return float(-np.log(np.maximum(1e-9, p[np.arange(len(c)), c])).mean())


def ll_bin(p, y):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def crps_min(p, medias, real, resta):
    """erro da distribuição de minutos (quanto menor, melhor): média de |previsto-real| descontando o espalhamento, em minutos"""
    m = medias[None, :] * resta[:, None]
    a = (p * np.abs(m - real[:, None])).sum(1)
    b = np.zeros(len(p))
    for i in range(p.shape[1]):
        for j in range(i + 1, p.shape[1]):
            b += p[:, i] * p[:, j] * np.abs(m[:, i] - m[:, j])
    return float((a - b).mean())


def por_jogo(v, g, n=400, sem=1):
    """média e intervalo de 95% sorteando JOGOS (bootstrap por jogo)"""
    u, inv = np.unique(g, return_inverse=True)
    s, k = np.bincount(inv, v), np.bincount(inv).astype(float)
    r = np.random.default_rng(sem)
    q = r.integers(0, len(u), (n, len(u)))
    b = s[q].sum(1) / k[q].sum(1)
    return float(s.sum() / k.sum()), float(np.percentile(b, 2.5)), float(np.percentile(b, 97.5)), len(u)
