"""Histórico REAL de odds de jogadores durante as partidas (OddsPapi, plano grátis): a prova que faltava para o método.
O fornecedor guarda cada mudança de preço desde janeiro de 2026 e deixa ler de graça, sem gastar a cota, os jogos que já acabaram.

  python historico_casas.py olhar                         mostra o plano (sem a chave), quantos jogos existem e o que vem num jogo
  python historico_casas.py coletar <casas> <saída> <min> <de> <até>
                                                          baixa um jogo por vez, no ritmo que o fornecedor pede, por até <min> minutos

A chave vem do segredo ODDSPAPI_KEY e nunca é impressa. Os dados saem cifrados (historico.pem): são do fornecedor, não vão a público."""
import gzip, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime

URL, NBA, ESPERA = "https://api.oddspapi.io/v4/", 132, 3.3
MERC = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "historico_mercados.json")))      # {mercado: [estatística, linha, {resultado: 1 = under}]}
seg = lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp()
ultima = [0.0]


def pedir(caminho, **p):
    """(resposta, erro). O erro traz só o código e o motivo do fornecedor, nunca o endereço (que leva a chave)."""
    p["apiKey"] = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", os.environ.get("ODDSPAPI_KEY", ""), re.I).group()
    for vez in range(4):
        time.sleep(max(0, ultima[0] + ESPERA - time.time())); ultima[0] = time.time()
        try:
            r = urllib.request.Request(URL + caminho + "?" + urllib.parse.urlencode(p, safe=","), headers={"Accept-Encoding": "gzip", "User-Agent": "odds-bot"})
            with urllib.request.urlopen(r, timeout=90) as f:
                b = f.read()
                return json.loads(gzip.decompress(b) if f.headers.get("Content-Encoding") == "gzip" else b), ""
        except urllib.error.HTTPError as ex:
            try:
                e = json.loads(ex.read().decode("utf8", "ignore")).get("error", {})
            except ValueError:
                e = {}
            motivo = f"{ex.code} {e.get('code', '')} {e.get('message', '')} {str(e.get('details', ''))[:160]}".strip()
            if ex.code == 429 and e.get("code") == "RATE_LIMITED" or ex.code >= 500:
                time.sleep(min(30, (e.get("retryMs") or 4000) / 1000 + 2 * vez)); continue
            return None, motivo
        except (OSError, ValueError) as ex:
            motivo = type(ex).__name__; time.sleep(5 * (vez + 1))
    return None, motivo


def plano():
    c, e = pedir("account")
    s = next((x for x in (c or {}).get("subscriptions", []) if x.get("is_active")), {})
    return s, e


def jogos():
    L, e = pedir("fixtures", tournamentId=NBA, statusId=2, **{"from": "2026-01-01T00:00:00Z"})
    return sorted([{"id": x["fixtureId"], "ini": x.get("trueStartTime") or x["startTime"], "fim": x.get("trueEndTime"), "casa": x.get("participant1Abbr"), "fora": x.get("participant2Abbr"), "n1": x.get("participant1Name"), "n2": x.get("participant2Name")} for x in L or []], key=lambda x: x["ini"]), e


def enxugar(r, ini, meu=MERC):
    """{casa: {jogador: [[segundos desde o início, estatística, linha, 1 = under, preço, aberto]]}}: a última odd antes do jogo e tudo do fim do 2º quarto em diante"""
    out = {}
    for bk, b in (r.get("bookmakers") or {}).items():
        for m, x in (b.get("markets") or {}).items():
            if m not in meu:
                continue
            st, lin, lado = meu[m]
            for o, y in (x.get("outcomes") or {}).items():
                for j, l in (y.get("players") or {}).items():
                    v = sorted([round(seg(z["createdAt"]) - ini, 1), z.get("price"), int(bool(z.get("active")))] for z in l if z.get("createdAt"))
                    ate = lambda s: max([n for n, z in enumerate(v) if z[0] <= s], default=-1)
                    pre, k = ate(0), ate(2400)
                    out.setdefault(bk, {}).setdefault(j, []).extend([z[0], st, lin, lado.get(o, -1), z[1], z[2]] for n, z in enumerate(v) if n in (pre, k) or n > k)
    return out


def olhar():
    s, e = plano(); bk = s.get("bookmakers") or {}
    print("plano:", {k: s.get(k) for k in ("request_limit", "request_count")}, "casas", len(bk), e)
    print({k: bk.get(k) for k in ("quickwin", "allbritishcasino", "lottoland", "fanduel", "draftkings", "pinnacle", "pinnacle+30", "bet365", "stake", "cloudbet", "gamdom", "betano", "betmgm")})
    L, e = jogos(); print("jogos:", len(L), e, L[:1], L[-1:])
    for p in ({"sportId": 11}, {"tournamentId": NBA}):
        r, e = pedir("players", **p); print("players", p, e or (type(r).__name__, len(r), str(r)[:300]))
        if r:
            json.dump(r, open("players.json", "w")); break
    for g in L[-6:-5]:
        r, e = pedir("historical-odds", fixtureId=g["id"], bookmakers="quickwin,fanduel"); print(g, e, {b: (len(x), sum(map(len, x.values()))) for b, x in enxugar(r, seg(g["ini"])).items()} if r else 0)


def coletar(casas, saida, minutos, de, ate):
    """jogos de número <de> a <ate>, do mais novo para o mais velho"""
    t0 = time.time(); os.makedirs(saida, exist_ok=True)
    if not os.path.exists("jogos.json"):                       # a lista gasta 1 consulta: uma vez só por execução
        L, e = jogos(); print("jogos", len(L), e, flush=True); json.dump(L, open("jogos.json", "w"))
    L = json.load(open("jogos.json"))[::-1][de:ate]; json.dump(L, open(os.path.join(saida, "jogos.json"), "w")); feito = vazio = ruim = 0
    for g in L:
        if time.time() - t0 > 60 * minutos or ruim >= 8:
            break
        r, e = pedir("historical-odds", fixtureId=g["id"], bookmakers=casas)
        if r is None:
            vazio += e.startswith("404"); ruim = 0 if e.startswith("404") else ruim + 1
            if not e.startswith("404"):
                print(g["ini"][:10], g["casa"], g["fora"], "erro", e, flush=True)
            continue
        ruim = 0; feito += 1; o = enxugar(r, seg(g["ini"])); del r
        with gzip.open(os.path.join(saida, g["id"] + ".json.gz"), "wt") as f:
            json.dump({"jogo": g, "odds": o}, f, separators=(",", ":"))
        if feito % 20 == 1:
            print(feito, g["ini"][:10], {b: len(x) for b, x in o.items()}, round(time.time() - t0), "s", flush=True)
    print("baixados", feito, "sem dados", vazio, "de", len(L), round((time.time() - t0) / 60, 1), "min", flush=True)


if __name__ == "__main__":
    olhar() if sys.argv[1] == "olhar" else coletar(sys.argv[2], sys.argv[3], float(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6]))
