"""Confere se a conta sem bibliotecas (blowout/modelo.py, a que roda na nuvem) dá o MESMO resultado do LightGBM. Uso: python confere.py <dados> <pasta com os m_*.pkl exportados>"""
import sys, os, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from treino import *
from blowout.modelo import Modelos


def conferir(B, M, m, te, cru):
    """B já arredondada; te: linhas escolhidas; cru: os mesmos retratos com os valores exatos, como chegam ao vivo."""
    nb = [B.C[c] for c in COLS]
    P, PN = p_minutos(B, te, M), p_minutos(B, te, M, X_normal(B, te)); S = M["saida"].predict(B.X[te][:, nb]).cumsum(1); F = M["fica"].predict(B.X[te][:, nb]); mu = medias_prod(B, te, M)
    ac = {k: acumulada(P, mu, v) for k, v in COMBOS.items()}
    dif = []; d = {"minutos": 0, "minutos parelho": 0, "saída": 0, "não volta": 0, "produção": 0, "under": 0}; t1 = time.time()
    for n, x in enumerate(cru):
        p, mk = m.minutos(x); dif.append(np.abs(np.array(p) - P[n]).max()); d["minutos"] = max(d["minutos"], np.abs(np.array(p) - P[n]).max())
        d["minutos parelho"] = max(d["minutos parelho"], np.abs(np.array(m.normal(x)[0]) - PN[n]).max())
        d["saída"] = max(d["saída"], abs(m.saida(x)[0][3] - S[n, 2])); d["não volta"] = max(d["não volta"], abs(m.fica_fora(x) - F[n]))
        pr = m.producao(x, p, mk)
        d["produção"] = max(d["produção"], max(abs(pr[k][2][s] - mu[s][n, k]) / max(.1, mu[s][n, k]) for k in range(1, N_MIN) for s in AT.STATS))
        for k, v in COMBOS.items():
            for j in (0, 2, 5):
                d["under"] = max(d["under"], abs(sum(m.dist(pr, v, j + 1)) - ac[k][n, j]))
    print(f"maior diferença em {len(cru)} retratos:", {k: float(f"{v:.2g}") for k, v in d.items()}, "|", round((time.time() - t1) / len(cru) * 1000, 1), "ms por jogador (com 24 contas de under)")
    igual = float((np.array(dif) < 1e-4).mean()); print(f"retratos idênticos: {igual * 100:.1f}%")
    # o que sobra são empates de arredondamento (ex.: 0,35 vira 0,3 ou 0,4 conforme a precisão): não muda a previsão de forma relevante
    assert igual >= .97 and max(d.values()) < 2e-2, "a conta da nuvem não bate com a do treino"
    print("CONFERE")


if __name__ == "__main__":
    from prova import carregar
    B = Base(sys.argv[1])
    te = np.where((B.ano >= 2026) & (B.x("abs_m") >= 10))[0]; te = np.sort(np.random.default_rng(3).choice(te, 300, replace=False))
    cru = [dict(zip(B.cols, map(float, B.X[i]))) for i in te]; B.arredondar(AT.PASSO)
    conferir(B, carregar(sys.argv[2]), Modelos(os.path.join(AQUI, "modelos", "modelos.json.gz")), te, cru)
