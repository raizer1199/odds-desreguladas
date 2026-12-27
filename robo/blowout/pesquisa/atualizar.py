"""Treino automático do BLOWOUT ENGINE. Roda no GitHub toda semana e decide sozinho se um modelo novo entra no lugar do atual.

  python atualizar.py precisa <modelo em uso...>             conta os jogos que o modelo em uso nunca viu; só vale treinar com MIN_NOVOS ou mais
  python atualizar.py treinar <dados> <saída> <modelo em uso...> [--ensaio AAAA-MM-DD] [--linhas N] [--forca F]

A prova é justa no tempo: os jogos novos são divididos por data. O candidato treina com tudo até o corte; a prova usa só os jogos depois dele, que nem o
candidato nem o modelo em uso viram. Os dois fazem as contas pelo mesmo código que roda ao vivo (blowout/modelo.py). O candidato só entra se, na média das
duas provas (minutos e chance de under), errar igual ou menos, e se em nenhuma delas for pior fora do acaso. Aí o modelo é treinado de novo com todos os
jogos, conferido número por número com o LightGBM e gravado. Qualquer falha no caminho deixa o modelo atual onde está.
--ensaio faz de conta que o modelo em uso parou naquela data (treina um substituto até ela): serve para provar o caminho inteiro sem esperar jogos novos."""
import argparse, json, math, os, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor

AQUI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(AQUI)); sys.path.insert(0, os.path.join(AQUI, "pesquisa"))
from blowout.modelo import Modelos, mais_novo  # noqa: E402
import coletar  # noqa: E402

MIN_NOVOS, PARTE_PROVA, PRIMEIRO_ANO = 300, .4, 2022
PROVAS = [("pts",), ("reb",), ("ast",), ("pts", "reb", "ast")]
MOD = []


def visto_ate(m):
    """último dia de jogo que o modelo conhece (aaaammdd)"""
    return int(m.info.get("ate") or m.info["treinado_em"].replace("-", ""))


def precisa(m, D):
    from blowout.perfis import dia_jogo
    ate, ano = visto_ate(m), coletar.temporada()
    n = sum(int(str(dia_jogo(g["data"])).replace("-", "")) > ate for a in range(max(PRIMEIRO_ANO, int(str(ate)[:4])), ano + 1) for g in coletar.valem(coletar.lista(D, a)))
    return n, n >= MIN_NOVOS


# ------------------------------------------------------------------ a prova: os dois modelos, as mesmas contas do motor
def ligar(caminhos):
    MOD[:] = [Modelos(c) for c in caminhos]


def erro(a):
    """[erro da distribuição de minutos, erro da chance de under] de cada modelo, numa situação real"""
    x, real, feito = a; out = []
    for m in MOD:
        p, mk = m.minutos(x)
        crps = sum(q * abs(v - real) for q, v in zip(p, mk)) - sum(p[i] * p[j] * abs(mk[i] - mk[j]) for i in range(len(p)) for j in range(i + 1, len(p)))
        pr = m.producao(x, p, mk); ll = 0
        for s, y in zip(PROVAS, feito):
            k = int(sum(x["r_" + q] for q in s) / 36 * min(x["resta"], x["rot_resta"]))         # linha neutra: a produção de costume com os minutos de costume
            q = min(1 - 1e-6, max(1e-6, m.under(pr, s, k + .5)[0])); ll -= math.log(q if y <= k else 1 - q) / len(PROVAS)
        out += [crps, ll]
    return out


def comparar(atual, novo, X, real, feito, jogo):
    """ganho do novo sobre o atual (+ = erra menos), com o intervalo de 95% sorteando partidas"""
    import numpy as np
    with ProcessPoolExecutor(os.cpu_count() or 4, initializer=ligar, initargs=([atual, novo],)) as ex:
        E = np.array(list(ex.map(erro, zip(X, real, feito), chunksize=60)))
    u, ix = np.unique(jogo, return_inverse=True); S = np.array([np.bincount(ix, E[:, k]) for k in range(4)]).T
    rg = np.random.default_rng(7); q = rg.integers(0, len(u), (2000, len(u))); b = S[q].sum(1); r = {"partidas": int(len(u)), "situacoes": int(len(E))}
    for n, k in (("minutos", 0), ("under", 1)):
        g = 1 - b[:, k + 2] / b[:, k]
        r[n] = {"atual": round(float(E[:, k].mean()), 4), "novo": round(float(E[:, k + 2].mean()), 4), "ganho": round(float(1 - S[:, k + 2].sum() / S[:, k].sum()), 4), "ic": [round(float(v), 4) for v in np.percentile(g, [2.5, 97.5])]}
    r["media"] = round((r["minutos"]["ganho"] + r["under"]["ganho"]) / 2, 4)
    r["entra"] = bool(r["media"] >= 0 and r["minutos"]["ic"][1] >= 0 and r["under"]["ic"][1] >= 0)
    return r


def treinar(D, saida, em_uso, ensaio=None, linhas=1200000, forca=1.0):
    import numpy as np
    import base, treino, confere
    from comum import Base
    t0 = time.time(); diz = lambda *a: print(f"[{(time.time() - t0) / 60:5.1f} min]", *a, flush=True)
    for p in (treino.P_MIN, treino.P_SAI, treino.P_FICA, treino.P_TAXA):
        p["num_threads"] = os.cpu_count() or 4
    rod = {k: max(3, round(v * forca)) for k, v in treino.RODADAS.items()}
    if not os.path.exists(f"{D}/base.npz"):
        tot, er = coletar.coletar(D, range(PRIMEIRO_ANO, coletar.temporada() + 1))
        if er > tot * .01:
            raise SystemExit(f"{er} de {tot} jogos não vieram: melhor não treinar com buraco")
        import gzip
        with gzip.open(os.path.join(AQUI, "modelos", "perfis.json.gz"), "rt", encoding="utf-8") as f:
            coletar.idades(D, json.load(f).get("nasc"))
        base.principal(D); diz("base pronta")
    B = Base(D); dia, atual = B.dia, Modelos(em_uso)
    ate = int(ensaio.replace("-", "")) if ensaio else visto_ate(atual)
    novos = np.unique(np.stack([dia, B.jogo])[:, dia > ate], axis=1)
    if novos.shape[1] < MIN_NOVOS and forca == 1:
        diz(f"só {novos.shape[1]} jogos novos: nada a fazer"); return None
    corte = int(np.sort(novos[0])[int(novos.shape[1] * (1 - PARTE_PROVA))])                     # o dia do corte já é da prova
    te = np.where((dia >= corte) & (B.x("abs_m") >= 8) & (B.x("mpg") >= 12) & (B.seg <= 2760))[0]
    rg = np.random.default_rng(11); te = np.sort(rg.choice(te, min(len(te), int(9000 * min(1, forca * 2))), replace=False))
    X = [dict(zip(B.cols, map(float, B.X[i]))) for i in te]; real = (B.y("resta_seg")[te] / 60).tolist(); feito = [[int(sum(B.y(s)[i] for s in q)) for q in PROVAS] for i in te]
    ult = np.where((B.ano >= B.ano.max() - 1) & (B.x("abs_m") >= 10))[0]; ult = np.sort(rg.choice(ult, min(300, len(ult)), replace=False)); cru = [dict(zip(B.cols, map(float, B.X[i]))) for i in ult]
    B.arredondar(treino.AT.PASSO); tmp = tempfile.mkdtemp()

    def fazer(quais, nome):
        M = treino.treinar(B, np.where(quais)[0], rod, limite=linhas); c = os.path.join(tmp, nome)
        treino.exportar(M, c, {"treinado_em": time.strftime("%Y-%m-%d"), "ate": int(dia[quais].max()), "jogos": int(len(np.unique(B.jogo[quais]))), "linhas": int(quais.sum()), "temporadas": [int(B.ano[quais].min()), int(B.ano[quais].max())]}, atual.cal)
        diz(nome, "treinado com", len(np.unique(B.jogo[quais])), "jogos, até", int(dia[quais].max())); return M, c
    velho = fazer(dia <= ate, "substituto.json.gz")[1] if ensaio else em_uso
    cand = fazer(dia < corte, "candidato.json.gz")[1]
    r = {"t": round(time.time()), "jogos_novos": int(novos.shape[1]), "visto_ate": ate, "corte": corte, "ensaio": bool(ensaio), **comparar(velho, cand, X, real, feito, B.jogo[te])}
    diz("prova:", json.dumps(r, ensure_ascii=False))
    if r["entra"]:
        M, c = fazer(dia > 0, "final.json.gz"); confere.conferir(B, M, Modelos(c), ult, cru); r["modelo"] = Modelos(c).info
        os.makedirs(saida, exist_ok=True); os.replace(c, os.path.join(saida, "modelos.json.gz")) if os.path.splitdrive(c)[0] == os.path.splitdrive(os.path.abspath(saida))[0] else __import__("shutil").move(c, os.path.join(saida, "modelos.json.gz"))
    os.makedirs(saida, exist_ok=True)
    with open(os.path.join(saida, "treino.json"), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False)
    diz("o modelo novo entra" if r["entra"] else "o modelo atual continua")
    return r


def texto(r):
    v = lambda x: f"{abs(x) * 100:.1f}%".replace(".", ","); lado = lambda x: f"{'menos' if x['ganho'] >= 0 else 'mais'} ({v(x['ganho'])})"; d = str(r["corte"])
    return "\n".join(["🧨 <b>BLOWOUT ENGINE</b> · 🧠 Treino automático" + (" (ensaio)" if r["ensaio"] else ""), "", f"Treinei um modelo novo e comparei com o atual em {r['partidas']} partidas que nenhum dos dois tinha visto (de {d[6:]}/{d[4:6]} em diante).",
                      f"Minutos: o novo errou {lado(r['minutos'])}", f"Chance de under: o novo errou {lado(r['under'])}", "", "✅ O modelo novo entra no próximo turno do motor." if r["entra"] and not r["ensaio"] else "O modelo atual continua." if not r["entra"] else "✅ O novo passaria na prova."])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("acao", choices=["precisa", "treinar", "avisar"]); ap.add_argument("resto", nargs="+"); ap.add_argument("--ensaio"); ap.add_argument("--linhas", type=int, default=1200000); ap.add_argument("--forca", type=float, default=1.0); a = ap.parse_args()
    if a.acao == "precisa":
        n, ir = precisa(Modelos(mais_novo(*a.resto)), tempfile.mkdtemp()); print(f"jogos novos: {n} de {MIN_NOVOS}")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"ir={'sim' if ir else 'nao'}\n")
    elif a.acao == "treinar":
        treinar(a.resto[0], a.resto[1], mais_novo(*a.resto[2:]), a.ensaio or None, a.linhas, a.forca)
    else:
        from blowout.estudo import avisar
        with open(os.path.join(a.resto[0], "treino.json"), encoding="utf-8") as f:
            t = texto(json.load(f))
        print(t); avisar(t)
