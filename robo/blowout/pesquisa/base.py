"""Monta a base de treino a partir dos jogos baixados (coletar.py): um retrato por minuto do 3º e do 4º quarto, com o que aconteceu depois.
Uso: python base.py <pasta dos dados>"""
import sys, os, glob, gzip, json, time, random
from concurrent.futures import ProcessPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import numpy as np
from blowout.partida import Partida
from blowout.perfis import Perfis, resumo, carregar_tecnicos, dia_jogo
from blowout import atributos as A

AQUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALVOS = ["resta_seg", "sai_em", "volta", "fica_fora", "pts", "reb", "ast", "tri", "m3", "m6", "m_fim", "max_dep", "min_dep"]


def ler(f):
    d = json.load(gzip.open(f, "rt", encoding="utf8"))
    d["dia"] = str(dia_jogo(d["data"]))
    casa = [x["id"] for x in d["times"] if x["casa"]]
    if len(casa) != 1 or len(d["box"]) != 2 or not d["pl"]:
        return None
    if any(sum(1 for j in b["j"] if j[3]) != 5 for b in d["box"]):
        return None
    return d


def resumir(f):
    d = ler(f)
    if not d:
        return None
    T = carregar_tecnicos(os.path.join(AQUI, "treinadores.json"))
    P = Partida(d["pl"], d["box"], [x["id"] for x in d["times"] if x["casa"]][0])
    if P.fim < 2870 or P.erros > 6:
        return None
    return resumo(P, d, T)


def alvos(P, i, t, fim, s):
    """O que aconteceu com o jogador i depois do instante t."""
    tr = sorted([a, fim if b is None else b] for a, b in P.trechos.get(i, ()))
    dentro = P.em_quadra(i, t)
    sai = next((b for a, b in tr if a <= t < b), None)
    sai_em = (sai - t) / 60 if dentro and sai is not None and sai < fim - 0.5 else 99.0
    volta = int(any(a > t for a, b in tr)) if not dentro else -1
    fica = int(sai_em < 99 and not any(a >= sai for a, b in tr)) if dentro else int(not volta)
    p0, p1 = P.stat(i, t), P.stat(i, 1e9)
    return [P.jogado(i, t, fim), sai_em, volta, fica, p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2], p1[3] - p0[3]]


def fotografar(a):
    """Um jogo -> linhas da base. Os perfis já chegam congelados na véspera (sem nada do futuro)."""
    f, pre, sem, passo = a
    d = ler(f)
    P = Partida(d["pl"], d["box"], [x["id"] for x in d["times"] if x["casa"]][0])
    fim = max(2880.0, P.fim)
    X, Y, K = [], [], []
    rnd = random.Random(sem)
    fase = rnd.randrange(passo)                                # cada jogo é fotografado em segundos diferentes
    for t in sorted({1800, 1980, 2160, 2340, 2520, 2700} | set(range(1440 + fase, 2841, passo))):
        c, fo = P.margem(t)
        if abs(c - fo) < 10 and rnd.random() > 0.4:           # jogos parelhos entram em amostra; os abertos, todos
            continue
        g, js = A.retrato(P, float(t), pre)
        dep = [(q, a - b) for q, a, b in P.placar if q > t and q <= 2880]
        m = {tm: 1 if tm == P.casa else -1 for tm in P.times}
        futuro = {}
        for tm in P.times:
            v = lambda q: m[tm] * (lambda z: z[0] - z[1])(P.margem(min(q, 2880)))
            fut = [m[tm] * x for _, x in dep] + [g[tm]["margem"]]
            futuro[tm] = [v(t + 180), v(t + 360), v(2880), max(fut), min(fut)]
        for i, x in js.items():
            X.append([x[c] for c in A.COLUNAS])
            Y.append(alvos(P, i, float(t), fim, None) + futuro[P.time_de[i]])
            K.append((int(d["id"]), t, int(i), int(P.time_de[i])))
    return np.array(X, dtype=np.float32), np.array(Y, dtype=np.float32), np.array(K, dtype=np.int64), d["ano"], d["dia"]


def principal(D, passo=60):
    t0 = time.time()
    T = carregar_tecnicos(os.path.join(AQUI, "treinadores.json"))
    listas = {}
    for f in glob.glob(f"{D}/lista_*.json"):
        for g in json.load(open(f)):
            listas[g["id"]] = g
    joga = {}
    for g in listas.values():
        for t in g["t"]:
            joga.setdefault(str(dia_jogo(g["data"])), set()).add(t[1])
    fs = [f"{D}/jogos/{g['ano']}/{g['id']}.json.gz" for g in sorted(listas.values(), key=lambda g: g["data"]) if g["tipo"] in (2, 3, 5)]
    fs = [f for f in fs if os.path.exists(f)]
    with ProcessPoolExecutor(8) as ex:
        R = list(ex.map(resumir, fs, chunksize=20))
        print("resumos", len(R), "descartados", sum(r is None for r in R), round(time.time() - t0, 1), flush=True)
        pf, tarefas = Perfis(), []
        try:
            pf.nasc = {i: v["nasc"] for i, v in json.load(open(f"{D}/jogadores.json", encoding="utf8")).items() if v.get("nasc")}
        except OSError:
            print("sem idades")
        from datetime import date, timedelta
        for f, r in zip(fs, R):
            if r is None:
                continue
            dia = date.fromisoformat(r["dia"])
            prox = joga.get(str(dia + timedelta(days=1)), ())
            d = {"ano": r["ano"], "times": [{"id": x["id"], "ab": next(t[2] for t in listas[r["id"]]["t"] if t[1] == x["id"])} for x in r["times"]], "tipo": listas[r["id"]]["tipo"], "nota": r.get("nota")}

            class Falso:                                       # só o que pre_jogo precisa, sem reler o jogo aqui
                times = [x["id"] for x in r["times"]]
                time_de = {i: g["t"] for i, g in r["jog"].items()}
                posicao = r.get("pos", {})
            pre = A.pre_jogo(Falso, pf, d, T, dia, prox)
            tarefas.append((f, pre, int(r["id"]), passo))
            pf.atualizar(r)
        print("perfis", len(pf.j), round(time.time() - t0, 1), flush=True)
        blocos = [b for b in ex.map(fotografar, tarefas, chunksize=10) if len(b[0])]
    X, Y, K = (np.concatenate([b[k] for b in blocos]) for k in range(3))
    ano = np.concatenate([np.full(len(b[0]), b[3], dtype=np.int16) for b in blocos])
    dia = np.concatenate([np.full(len(b[0]), int(b[4].replace("-", "")), dtype=np.int32) for b in blocos])
    np.savez(f"{D}/base.npz", X=X, Y=Y, K=K, ano=ano, dia=dia, colunas=np.array(A.COLUNAS), alvos=np.array(ALVOS))
    json.dump(pf.exportar(), open(f"{D}/perfis.json", "w", encoding="utf8"), ensure_ascii=False, separators=(",", ":"))
    print("linhas", X.shape, "jogos", len(blocos), round(time.time() - t0, 1), "s", flush=True)


if __name__ == "__main__":
    principal(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 60)
