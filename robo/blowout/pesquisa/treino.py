"""Treina e exporta os modelos do BLOWOUT ENGINE.
  python treino.py treinar <dados> <partes> <último ano> <saída.pkl> <threads>    partes: minutos,saida,fica,taxa,placar
  python treino.py exportar <dados> <pasta com m_*.pkl>                           grava blowout/modelos/modelos.json.gz com a calibração do backtest
Ordem usada: treinar até 2025 -> prova.py (2026 e 2027, jogos que o modelo nunca viu) -> backtest.py (calibração) -> treinar com tudo -> exportar -> confere.py
As escolhas (variáveis, tamanho das árvores, nº de rodadas) foram feitas só com 2025; a prova não participou de nenhuma escolha."""
import sys, os, json, time, gzip
import numpy as np, lightgbm as lgb
AQUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(AQUI)); sys.path.insert(0, os.path.join(AQUI, "pesquisa"))
from comum import *
from blowout import atributos as AT
from sklearn.linear_model import LogisticRegression

# modelo enxuto: as variáveis que não melhoraram a previsão em 2025 ficaram de fora (calendário, tempos e pausas, treinador, tendência fina do placar)
FORA = {"tempos", "tempos_adv", "ate_obrig", "parada_ha", "b2b", "j4", "j6", "desc", "prox_b2b", "viagem", "parado", "tec", "tec_n", "d2", "d8", "ritmo"}
COLS = [c for c in AT.BASE if c not in FORA]
CT = ["resta", "margem", "abs_m", "d4", "em_q", "min_j", "faltas", "titular", "mpg", "m5", "dif_min", "rot_resta", "rank", "casa", "elo_dif", "tit_q", "tit_adv", "n_j", "pos", "at_pts", "at_reb", "at_ast", "at_tri"]
BASE = dict(feature_fraction=.6, bagging_fraction=.7, bagging_freq=1, lambda_l2=5, verbose=-1, num_threads=10, seed=1, max_bin=127, min_data_in_leaf=1500)
P_MIN = {**BASE, "objective": "multiclass", "num_class": N_MIN, "learning_rate": .08, "num_leaves": 31}
P_SAI = {**BASE, "objective": "multiclass", "num_class": N_SAI, "learning_rate": .08, "num_leaves": 23}
P_FICA = {**BASE, "objective": "binary", "learning_rate": .06, "num_leaves": 31}
P_TAXA = {**BASE, "objective": "poisson", "learning_rate": .06, "num_leaves": 15, "min_data_in_leaf": 3000, "lambda_l2": 20}
RODADAS = {"minutos": 230, "saida": 150, "fica": 200, "taxa": 120}


def extras(B, s, i, parte):
    r, rr, h = (np.maximum(B.x(k + s)[i], .05) for k in ("r_", "rr_", "h_"))
    return np.column_stack([np.log(rr / r), np.log(h / r), np.log(r), parte])


def treinar(B, i, rod=RODADAS, quais=("minutos", "saida", "fica", "taxa", "placar"), limite=1200000, sem=0):
    rg = np.random.default_rng(sem)
    if len(i) > limite:
        i = np.sort(rg.choice(i, limite, replace=False))
    nb = [B.C[c] for c in COLS]
    M, c = {}, B.classe_min()
    M["medias"] = [float(B.frac[i][c[i] == k].mean()) if k else 0.0 for k in range(N_MIN - 1)]
    q = i[c[i] == N_MIN - 1]
    M["prorrogacao"] = float((B.y("resta_seg")[q] / 60 - B.resta[q]).mean())
    if "minutos" in quais:
        M["minutos"] = lgb.train(P_MIN, lgb.Dataset(B.X[i][:, nb], c[i]), rod["minutos"])
    q = i[B.x("em_q")[i] > 0]
    if "saida" in quais:
        M["saida"] = lgb.train(P_SAI, lgb.Dataset(B.X[q][:, nb], B.classe_sai()[q]), rod["saida"])
    if "fica" in quais:
        M["fica"] = lgb.train(P_FICA, lgb.Dataset(B.X[i][:, nb], B.y("fica_fora")[i]), rod["fica"])
    if "taxa" in quais:
        mm = B.y("resta_seg") / 60
        q = i[mm[i] >= 0.5]
        ct = [B.C[c] for c in CT]
        for s in AT.STATS:
            of = np.log(mm[q] * np.maximum(B.x("r_" + s)[q], .05) / 36)
            X = np.column_stack([B.X[q][:, ct], extras(B, s, q, np.minimum(1.5, B.frac[q]))])
            M["taxa_" + s] = lgb.train(P_TAXA, lgb.Dataset(X, B.y(s)[q], init_score=of), rod["taxa"])
    if "placar" in quais:
        M["placar"] = treinar_placar(B, i)
    return M


def frente(B, i):
    """uma linha por jogo e instante: os valores do time que está na frente"""
    q = i[B.x("margem")[i] > 0]
    _, u = np.unique(B.jogo[q] * 10000 + B.seg[q], return_index=True)
    return q[u]


def treinar_placar(B, i):
    q = frente(B, i)
    q = q[B.x("abs_m")[q] >= 8]
    d = {"passos": {}, "volta": {}}
    tit = B.x("tit_q")[q] - B.x("tit_adv")[q]
    for h, col in (("3", "m3"), ("6", "m6")):
        s = B.resta[q] >= float(h)
        y = (B.y(col)[q] - B.x("margem")[q])[s]
        A = np.column_stack([np.ones(s.sum()), B.x("abs_m")[q][s], B.x("elo_dif")[q][s], B.x("d4")[q][s], tit[s]])
        b, *_ = np.linalg.lstsq(A, y, rcond=None)
        d["passos"][h] = dict(zip(("b0", "margem", "elo", "d4", "tit"), map(float, b)), sd=float((y - A @ b).std()))
    for nome, alvo in (("menos10", 10), ("menos5", 5), ("virada", 0)):
        s = B.x("abs_m")[q] >= max(alvo, 8)
        y = (B.y("min_dep")[q][s] < alvo).astype(int)
        A = np.column_stack([(B.x("abs_m")[q][s] - alvo) / np.maximum(.7, B.resta[q][s]) ** .5, B.x("elo_dif")[q][s] / 100, tit[s], B.resta[q][s]])
        m = LogisticRegression(max_iter=500).fit(A, y)
        d["volta"][nome] = {"alvo": alvo, "b0": float(m.intercept_[0]), "z": float(m.coef_[0][0]), "elo": float(m.coef_[0][1] / 100), "tit": float(m.coef_[0][2]), "resta": float(m.coef_[0][3])}
    return d


# ------------------------------------------------------------------ previsões em lote (mesmas contas de blowout/modelo.py)
def p_minutos(B, i, M, X=None):
    X = B.X[i] if X is None else X
    return M["minutos"].predict(X[:, [B.C[c] for c in COLS]], num_threads=10)


def X_normal(B, i):
    """retrato do mesmo jogador com o jogo parelho (modelo.Modelos.normal)"""
    X = B.X[i].copy()
    s = np.where(X[:, B.C["margem"]] >= 0, 1, -1)
    for c, v in (("margem", 3 * s), ("abs_m", 3), ("d2", 0), ("d4", 0), ("d8", 0), ("max_m", 6 * s), ("m_resta", 3 / np.maximum(.5, X[:, B.C["resta"]] ** .5))):
        X[:, B.C[c]] = v
    for c in ("fundo", "fundo_adv"):
        X[:, B.C[c]] = np.minimum(1, X[:, B.C[c]])
    return X


def min_classe(B, i, M):
    return np.column_stack([B.resta[i][:, None] * np.array(M["medias"])[None], B.resta[i] + M["prorrogacao"]])


def medias_prod(B, i, M):
    """média de cada estatística por classe de minutos: {stat: (linhas, classes)}"""
    mk = min_classe(B, i, M)
    ct = [B.C[c] for c in CT]
    out = {}
    for s in AT.STATS:
        r = np.maximum(B.x("r_" + s)[i], .05) / 36
        v = np.zeros(mk.shape)
        for k in range(1, N_MIN):
            X = np.column_stack([B.X[i][:, ct], extras(B, s, i, np.minimum(1.5, mk[:, k] / B.resta[i]))])
            v[:, k] = mk[:, k] * r * np.exp(M["taxa_" + s].predict(X, raw_score=True, num_threads=10))
        out[s] = v
    return out


def pmf_pontos(mu, mu3, n):
    l3 = np.minimum(mu3, mu * .3); r = np.maximum(0, mu - 3 * l3); l1 = r * .06; l2 = (r - l1) / 2
    p = np.zeros(mu.shape + (n,), dtype=np.float32); p[..., 0] = np.exp(-(l1 + l2 + l3))
    for j in range(1, n):
        v = l1 * p[..., j - 1]
        if j > 1:
            v = v + 2 * l2 * p[..., j - 2]
        if j > 2:
            v = v + 3 * l3 * p[..., j - 3]
        p[..., j] = v / j
    return p


def pmf_poisson(mu, n):
    p = np.zeros(mu.shape + (n,), dtype=np.float32); p[..., 0] = np.exp(-mu)
    for j in range(1, n):
        p[..., j] = p[..., j - 1] * mu / j
    return p


def convolve(a, b, n):
    out = np.zeros_like(a)
    for j in range(b.shape[-1]):
        out[..., j:] += a[..., :n - j] * b[..., j:j + 1]
    return out


COMBOS = {"pts": ("pts",), "reb": ("reb",), "ast": ("ast",), "tri": ("tri",), "pts+reb": ("pts", "reb"), "pts+ast": ("pts", "ast"), "reb+ast": ("reb", "ast"), "pts+reb+ast": ("pts", "reb", "ast")}


def acumulada(p, mu, stats, n=46):
    """chance de fazer até j a mais (linhas, j), misturando as classes de minutos"""
    out = np.zeros((len(p), n), dtype=np.float64)
    for a in range(0, len(p), 20000):
        z = slice(a, a + 20000); d = None
        for s in stats:
            q = pmf_pontos(mu["pts"][z], mu["tri"][z], n) if s == "pts" else pmf_poisson(mu[s][z], n)
            d = q if d is None else convolve(d, q, n)
        out[z] = (d * p[z][:, :, None]).sum(1)
    return np.minimum(1, out.cumsum(1))


def exportar_arvores(m, cols):
    t = []
    for a in m.dump_model()["tree_info"]:
        f, c, e, d, folhas = [], [], [], [], []

        def anda(no):
            if "leaf_value" in no and "split_feature" not in no:
                folhas.append(float(f"{no['leaf_value']:.6g}"))
                return ~(len(folhas) - 1)
            n = len(f)
            f.append(no["split_feature"]); c.append(float(f"{no['threshold']:.12g}")); e.append(0); d.append(0)
            e[n] = anda(no["left_child"]); d[n] = anda(no["right_child"])
            return n
        if anda(a["tree_structure"]) < 0:                      # árvore sem divisão: vira uma folha só
            f, c, e, d = [0], [0.0], [-1], [-1]
        t.append([f, c, e, d, folhas])
    return {"cols": cols, "classes": m.num_model_per_iteration(), "arvores": t}


def exportar(M, destino, info, calibracao):
    d = {"medias": M["medias"], "prorrogacao": M["prorrogacao"], "saidas": SAIDAS, "placar": M["placar"], "calibracao": calibracao, "info": info,
         "arvores": {**{k: exportar_arvores(M[k], COLS) for k in ("minutos", "saida", "fica")}, **{"taxa_" + s: exportar_arvores(M["taxa_" + s], CT) for s in AT.STATS}}}
    with gzip.open(destino, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(d, f, separators=(",", ":"))
    return os.path.getsize(destino)


# ------------------------------------------------------------------ comparações simples (referências)
def referencia_rotacao(B, tr, i):
    """projeção sem olhar o placar: classes de minutos pela rotação habitual do jogador e pelo tempo restante"""
    return tabela(B, tr, i, lambda k: (np.digitize(B.resta[k], [2, 4, 6, 8, 10, 12, 15, 18]) * 10 + np.digitize(np.clip(B.x("rot_resta")[k] / B.resta[k], 0, 1), np.arange(.1, 1, .1))) * 2 + B.x("em_q")[k].astype(int))


def referencia_tabela(B, tr, i):
    """tabela simples: momento x faixa de diferença x papel no elenco x em quadra"""
    return tabela(B, tr, i, lambda k: ((np.digitize(B.resta[k], [2, 4, 6, 8, 10, 12, 15, 18]) * 7 + np.digitize(B.x("abs_m")[k], [5, 10, 15, 20, 25, 30])) * 4 + np.digitize(B.x("rank")[k], [3, 6, 9])) * 2 + B.x("em_q")[k].astype(int))


def tabela(B, tr, i, chave):
    c = B.classe_min(); a, b = chave(tr), chave(i)
    T = np.zeros((int(max(a.max(), b.max())) + 1, N_MIN)) + np.bincount(c[tr], minlength=N_MIN) / len(tr) * 20
    np.add.at(T, (a, c[tr]), 1)
    return (T / T.sum(1, keepdims=True))[b]


if __name__ == "__main__":
    import pickle
    if sys.argv[1] == "treinar":
        D, partes, ate, saida, nt = sys.argv[2], sys.argv[3].split(","), int(sys.argv[4]), sys.argv[5], int(sys.argv[6])
        for p in (P_MIN, P_SAI, P_FICA, P_TAXA):
            p["num_threads"] = nt
        t0 = time.time()
        B = Base(D); B.arredondar(AT.PASSO)
        M = treinar(B, np.where(B.ano <= ate)[0], quais=partes)
        with open(saida, "wb") as f:
            pickle.dump({k: (v.model_to_string() if hasattr(v, "model_to_string") else v) for k, v in M.items()}, f)
        print(partes, round(time.time() - t0), "s")
    else:
        from prova import carregar
        D = sys.argv[2]
        M = carregar(sys.argv[3])
        with open(f"{D}/calibracao.json", encoding="utf8") as f:
            cal = json.load(f)
        B = np.load(f"{D}/base.npz")
        info = {"treinado_em": time.strftime("%Y-%m-%d"), "jogos": int(len(np.unique(B["K"][:, 0]))), "linhas": int(len(B["K"])), "temporadas": [int(B["ano"].min()), int(B["ano"].max())]}
        n = exportar(M, os.path.join(AQUI, "modelos", "modelos.json.gz"), info, cal["producao"])
        print("exportado", round(n / 1e6, 2), "MB", info)
