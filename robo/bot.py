"""SharpEdge - bot de alertas no Telegram.

Compara as odds de props da NBA nas casas (betrebels, br365, 99play, 1win)
com a odd justa da Pinnacle e avisa no Telegram quando acha valor.

Uso (no PC, dentro da pasta do bot):
  python bot.py              roda sem parar (checa a cada N segundos)
  python bot.py --teste      manda um alerta de exemplo no Telegram
  python bot.py --uma-vez    faz uma checagem só e sai
  python bot.py --diagnostico  salva as respostas das casas em diag/ para ajustar os leitores
Só usa a biblioteca padrão do Python 3.9+.
"""
import json, math, os, re, socket, sys, time, unicodedata, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta

import cofre


# ---------------------------------------------------------------- DNS próprio
# Algumas operadoras não resolvem os nomes de certas casas (ex.: Pinnacle, 1win).
# Quando o DNS do PC falha, o bot pergunta ao DNS público via HTTPS (1.1.1.1 / 8.8.8.8).
_getaddrinfo_original = socket.getaddrinfo
_cache_dns = {}
_DOH = ["https://1.1.1.1/dns-query?type=A&name=", "https://8.8.8.8/resolve?type=A&name="]


def _doh(host):
    if host in _cache_dns and _cache_dns[host][1] > time.time():
        return _cache_dns[host][0]
    for base in _DOH:
        try:
            req = urllib.request.Request(base + urllib.parse.quote(host), headers={"accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                resp = json.loads(r.read().decode())
            ips = [a["data"] for a in resp.get("Answer", []) if a.get("type") == 1]
            if ips:
                _cache_dns[host] = (ips, time.time() + 300)
                return ips
        except Exception:  # noqa: BLE001
            continue
    return []


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        return _getaddrinfo_original(host, port, family, type, proto, flags)
    except socket.gaierror:
        if not isinstance(host, str) or re.fullmatch(r"[\d.]+|.*:.*", host):
            raise
        ips = _doh(host)
        if not ips:
            raise
        res = []
        for ip in ips:
            res += _getaddrinfo_original(ip, port, socket.AF_INET, type, proto, flags)
        return res


socket.getaddrinfo = _getaddrinfo

AQUI = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(AQUI, "config.json")
ESTADO_PATH = os.path.join(AQUI, "estado.json")
BRT = timezone(timedelta(hours=-3))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


# ---------------------------------------------------------------- utilidades
def log(*a):
    print(datetime.now(BRT).strftime("%H:%M:%S"), *a, flush=True)


def carregar(path, padrao):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return padrao


def salvar(path, dados):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def http_json(url, data=None, timeout=25, headers=None):
    h = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    h.update(headers or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def norm(nome):
    s = unicodedata.normalize("NFKD", str(nome)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def br(v, casas=2):
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(v):
    return ("+" if v >= 0 else "") + br(v * 100, 1) + "%"


def american_to_dec(a):
    return 1 + (a / 100 if a > 0 else 100 / -a)


# ---------------------------------------------------------------- matemática
PESO = {"fanduel": 1, "pinnacle": 1}


def devig(a, b):
    """Prob. justa do lado com odd a pelo método Shin, que em mercado de 2 lados é igual ao aditivo.
    Estudo com 1,45 milhão de resultados (Pinnacle Odds Dropper, dez/2026): Shin/aditivo foram os mais precisos,
    principalmente com margem de 7%+ (caso das props). O "potência" erra: superestima favoritos e subestima zebras."""
    x, y = 1 / a, 1 / b
    p = x - (x + y - 1) / 2
    return max(0.001, min(0.999, p))


def margem(a, b):
    """Margem (vig) do mercado: 1/a + 1/b - 1."""
    return 1 / a + 1 / b - 1


def p_over(mu, linha):
    k = math.floor(linha)
    if mu >= 12:
        sd = math.sqrt(1.6 * mu)
        return 1 - 0.5 * (1 + math.erf((k + 0.5 - mu) / sd / math.sqrt(2)))
    v = 1.35 * mu
    q = mu / v
    r = mu * q / (1 - q)
    c = 0.0
    for i in range(k + 1):
        c += math.exp(math.lgamma(i + r) - math.lgamma(r) - math.lgamma(i + 1) + r * math.log(q) + i * math.log(1 - q))
    return max(0.0, min(1.0, 1 - c))


def shift(p_ov, linha_ref, linha_casa):
    lo, hi = 0.05, 80.0
    for _ in range(70):
        m = (lo + hi) / 2
        if p_over(m, linha_ref) < p_ov:
            lo = m
        else:
            hi = m
    return p_over((lo + hi) / 2, linha_casa)


def analisa(lado_over, linha, odd, refs, mov_ext=None):
    """refs: [{nome, linha, a (odd do lado), b (outro lado), a0 (abertura)}]
    mov_ext: movimento já medido pelo histórico das referências (substitui a comparação com a abertura)."""
    sw = sp = 0.0
    estim = False
    mov = 0
    for r in refs:
        if not (r["a"] > 1 and r["b"] > 1):
            continue
        p = devig(r["a"], r["b"])
        if r["linha"] != linha:
            p_ov = p if lado_over else 1 - p
            s = shift(p_ov, r["linha"], linha)
            p = s if lado_over else 1 - s
            estim = True
        w = PESO.get(r["nome"].lower(), 0.4)
        sw += w
        sp += w * p
        a0 = r.get("a0") or 0
        if a0 > 1 and r["a"] < a0 - 0.02:
            mov += 1
        elif a0 > 1 and r["a"] > a0 + 0.02:
            mov -= 1
    if not sw:
        return None
    if mov_ext is not None:
        mov = mov_ext
    p = sp / sw
    ev = p * odd - 1
    f = 2
    if len(refs) >= 2 and not estim and mov >= 0:
        f = 3
    if mov > 0 and not estim:
        f = 3
    if estim:
        f = min(f, 2)
    if estim and len(refs) < 2 and mov <= 0:
        f = 1
    if mov < 0:
        f = 1
    ev_min = {3: 0.04, 2: 0.06, 1: 0.09}[f]  # props pedem EV maior que mercado principal
    mult = {3: 1, 2: 0.75, 1: 0.5}[f]
    return {"p": p, "justa": 1 / p, "ev": ev, "f": f, "ev_min": ev_min, "mult": mult,
            "estim": estim, "mov": mov, "suspeito": ev > 0.20}


# Gestão de banca (config.json -> "gestao"; o site usa a mesma, publicada em dados.json).
# Padrão "equilibrada" (banca R$ 300 somando as casas, unidade R$ 4,50 = 1,5%): 1/2 Kelly, sinal forte = 1 unidade,
# no máximo 2 unidades por jogador, 3 por jogo e 8 por dia. Se o método se provar, sobe a unidade aos poucos. Força média vale 3/4 e força baixa 1/2 da stake.
GESTAO = {"kelly": 0.5, "max_aposta": 0.015, "max_jogador": 0.03, "max_jogo": 0.045, "max_dia": 0.12, "unidade": 0.015}


def stake(a, odd, banca, usado_jogo, usado_dia, usado_jogador=0, maximo=None):
    """Kelly fracionado com tetos por aposta, jogador (props do mesmo jogador andam juntas), jogo e dia.
    Valor redondo (múltiplo de 5 a partir de R$ 20) para parecer apostador comum."""
    g = GESTAO
    teto = g["max_aposta"] * (1 if odd <= 2.5 else (0.75 if odd <= 4 else 0.5))  # odd alta oscila mais: teto menor
    k = min(max(0.0, (a["p"] * odd - 1) / (odd - 1)) * g["kelly"] * a["mult"], teto * a["mult"])
    lim = min(g["max_dia"] * banca - usado_dia, g["max_jogo"] * banca - usado_jogo, g["max_jogador"] * banca - usado_jogador)
    if maximo:
        lim = min(lim, float(maximo))
    if lim < 1 or k <= 0:
        return 0  # limite do dia/jogo/jogador atingido
    s = max(1.0, min(k * banca, lim))  # banca pequena: no mínimo R$ 1 (aposta mínima das casas)
    return 5 * math.floor(s / 5) if s >= 20 else (math.floor(s) if s >= 5 else math.floor(s * 2) / 2)  # banca pequena: aceita R$ 0,50


# ---------------------------------------------------------------- Pinnacle
STAT_PIN = {"Total Pts & Rebs & Asts": "Pts+Reb+Ast", "Total Threes Made": "Cestas de 3",
            "Total Assists": "Assistências", "Total Rebounds": "Rebotes", "Total Points": "Pontos"}
PIN = "https://guest.api.arcadia.pinnacle.com/0.1/leagues/487/"


def pinnacle():
    mats = http_json(PIN + "matchups")
    mkts = http_json(PIN + "markets/straight")
    precos = {}
    for m in mkts:
        if m.get("period") == 0 and m.get("type") == "total" and len(m.get("prices", [])) == 2:
            precos[m["matchupId"]] = m["prices"]
    props = []
    for x in mats:
        sp = x.get("special") or {}
        if sp.get("category") != "Player Props" or x["id"] not in precos:
            continue
        desc = sp.get("description", "")
        stat = next((v for k, v in STAT_PIN.items() if desc.endswith(k)), None)
        if not stat:
            continue
        jogador = desc[: -len(next(k for k, v in STAT_PIN.items() if v == stat))].strip()
        ids = {p["name"]: p["id"] for p in x.get("participants", [])}
        pr = {p["participantId"]: p for p in precos[x["id"]]}
        o, u = pr.get(ids.get("Over")), pr.get(ids.get("Under"))
        if not o or not u:
            continue
        times = {p.get("alignment"): p["name"] for p in (x.get("parent") or {}).get("participants", [])}
        props.append({"jogador": jogador, "stat": stat, "linha": float(o["points"]),
                      "over": american_to_dec(o["price"]), "under": american_to_dec(u["price"]),
                      "jogo": f'{times.get("away", "?")} x {times.get("home", "?")}',
                      "inicio": (x.get("parent") or {}).get("startTime") or x.get("startTime")})
    return props


# ---------------------------------------------------------------- FanDuel (2ª referência afiada em props da NBA)
FD = "https://sbapi.nj.sportsbook.fanduel.com/api/"
FD_AK = "FhMFpcPWXMeyZxOx"
STAT_FD = [("pts + reb + ast", "Pts+Reb+Ast"), ("points + rebounds + assists", "Pts+Reb+Ast"),
           ("pts + reb", "Pts+Reb"), ("pts + ast", "Pts+Ast"), ("reb + ast", "Reb+Ast"), ("made threes", "Cestas de 3"),
           ("three pointers", "Cestas de 3"), ("threes", "Cestas de 3"), ("rebounds", "Rebotes"), ("assists", "Assistências"),
           ("points", "Pontos")]


def _fd_stat(nome):
    n = nome.lower()
    if re.search(r"\d\+", n):
        return None  # "25+ Pts + Ast", "6+ Assists": mercado de marco (sim/não), não é Mais/Menos
    combo = any(c in n for c in ("pts + reb", "pts + ast", "reb + ast"))
    if any(x in n for x in ("alt ", "1st", "quarter", "half", "+ ", "milestone")) and not combo:
        return None
    for k, v in STAT_FD:
        if n.endswith(k) or f"- {k}" in n or f" {k}" == n[-len(k) - 1:]:
            return v
    return None


def nomes_completos(props):
    """A FanDuel abrevia o nome em alguns mercados ("S Gilgeous-Alexander" no Pts+Reb+Ast).
    Troca pelo nome completo visto nos outros mercados, para casar com as casas."""
    cheio = {}
    for p in props:
        partes = p["jogador"].split()
        if len(partes) >= 2 and len(partes[0].rstrip(".")) > 1:
            cheio.setdefault((partes[0][0].lower(), norm(" ".join(partes[1:]))), set()).add(p["jogador"])
    for p in props:
        partes = p["jogador"].split()
        if len(partes) >= 2 and len(partes[0].rstrip(".")) == 1:
            k = (partes[0][0].lower(), norm(" ".join(partes[1:])))
            if len(cheio.get(k, ())) == 1:
                p["jogador"] = next(iter(cheio[k]))
    return props


def fanduel():
    """Props da NBA na FanDuel, no mesmo formato da Pinnacle (+ fonte='fanduel').
    Lista os jogos, abre as abas 'Player ...' de cada um e lê os mercados Mais/Menos de cada jogador."""
    q = f"_ak={FD_AK}&timezone=America%2FNew_York"
    pag = http_json(f"{FD}content-managed-page?page=CUSTOM&customPageId=nba&{q}")
    evs = [e for e in pag.get("attachments", {}).get("events", {}).values() if " @ " in (e.get("name") or "")]
    props = []
    for e in evs:
        try:
            ini = datetime.fromisoformat(e["openDate"].replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            continue
        if not (timedelta(0) < ini - datetime.now(timezone.utc) < timedelta(hours=20)):
            continue  # só jogos que ainda não começaram e são de hoje
        fora, casa = e["name"].split(" @ ", 1)
        pg = http_json(f"{FD}event-page?eventId={e['eventId']}&{q}")
        tabs = pg.get("layout", {}).get("tabs", {})
        tabs = tabs.values() if isinstance(tabs, dict) else tabs
        nomes = [t.get("title", "") for t in tabs if t.get("title", "").lower().startswith("player")]
        for nome_tab in nomes:
            slug = nome_tab.lower().replace(" ", "-")
            d = http_json(f"{FD}event-page?eventId={e['eventId']}&tab={slug}&{q}")
            for m in d.get("attachments", {}).get("markets", {}).values():
                stat = _fd_stat(m.get("marketName", ""))
                runners = m.get("runners") or []
                if not stat or len(runners) != 2:
                    continue
                lados = {}
                for r in runners:
                    nm = (r.get("runnerName") or "").strip()
                    try:
                        odd = float(r["winRunnerOdds"]["trueOdds"]["decimalOdds"]["decimalOdds"])
                    except Exception:  # noqa: BLE001
                        try:
                            odd = american_to_dec(r["winRunnerOdds"]["americanDisplayOdds"]["americanOdds"])
                        except Exception:  # noqa: BLE001
                            continue
                    for lado in ("Over", "Under"):
                        if nm.endswith(" " + lado):
                            lados[lado] = (nm[: -len(lado) - 1].strip(), r.get("handicap"), odd)
                if "Over" in lados and "Under" in lados and lados["Over"][1] is not None and r.get("runnerStatus", "ACTIVE") == "ACTIVE":
                    jog, linha, o = lados["Over"]
                    if " - " in m.get("marketName", ""):
                        jog = m["marketName"].split(" - ")[0].strip()
                    props.append({"jogador": jog, "stat": stat, "linha": float(linha), "over": o, "under": lados["Under"][2],
                                  "jogo": f"{fora} x {casa}", "inicio": e["openDate"], "fonte": "fanduel"})
    return nomes_completos(props)


# ---------------------------------------------------------------- casas
# Cada leitor devolve [{jogador, stat, lado ('Mais de'/'Menos de'), linha, odd, link}]
STAT_PT = [("pontos, rebotes e assist", "Pts+Reb+Ast"), ("pts + reb + ast", "Pts+Reb+Ast"), ("pts+reb+ast", "Pts+Reb+Ast"),
           ("points, rebounds", "Pts+Reb+Ast"), ("cestas de 3", "Cestas de 3"), ("3 pontos", "Cestas de 3"),
           ("three", "Cestas de 3"), ("triplos", "Cestas de 3"), ("assist", "Assistências"),
           ("rebote", "Rebotes"), ("rebound", "Rebotes"), ("pontos", "Pontos"), ("points", "Pontos")]


def stat_de(txt):
    t = txt.lower()
    return next((v for k, v in STAT_PT if k in t), None)


def lado_linha(txt):
    t = txt.lower()
    lado = "Mais de" if re.search(r"\b(mais|over|acima)\b", t) else "Menos de" if re.search(r"\b(menos|under|abaixo)\b", t) else None
    n = re.search(r"(\d+[.,]5)", t)
    return lado, (float(n.group(1).replace(",", ".")) if n else None)


ALT = "https://sb2frontend-altenar2.biahosted.com/api/widget/"


def altenar(cfg_casa):
    """Casas na plataforma Altenar: betrebels, br365 (integration 24games2) e 99play (24games1)."""
    base = {"culture": "pt-BR", "timezoneOffset": "180", "integration": cfg_casa.get("integration", "betrebels"),
            "deviceType": "1", "numFormat": "en-GB", "countryCode": "BR"}
    q = lambda extra: urllib.parse.urlencode({**base, **extra})
    evs = http_json(ALT + "GetEvents?" + q({"sportId": cfg_casa.get("sportId", "67"), "eventCount": "0"}))
    champs = {c["id"]: c.get("name", "") for c in evs.get("champs", [])}
    nba = [e for e in evs.get("events", []) if champs.get(e.get("champId"), "").strip().lower() == "nba"]
    out = []
    for e in nba:
        try:
            d = http_json(ALT + "GetEventDetails?" + q({"eventId": e["id"]}))
        except Exception as ex:  # noqa: BLE001
            log(f'  {cfg_casa.get("integration")}: erro no jogo', e.get("name"), ex)
            continue
        odds = {o["id"]: o for o in d.get("odds", [])}
        link = cfg_casa.get("link_evento", cfg_casa.get("link", "")).replace("{id}", str(e["id"]))
        # As props de jogador ficam em childMarkets (um por jogador, com childName);
        # só valem os mercados "<stat> Mais de/Menos de" do jogo todo.
        for m in d.get("childMarkets", []):
            stat = STAT_ALT.get(re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", m.get("name", "")).encode("ascii", "ignore").decode().lower()))
            jogador = (m.get("childName") or "").strip()
            if not stat or not jogador:
                continue
            for oid in [i for grupo in m.get("desktopOddIds", m.get("oddIds", [])) for i in (grupo if isinstance(grupo, list) else [grupo])]:
                o = odds.get(oid)
                if not o or not o.get("price") or o.get("oddStatus", 0) != 0:
                    continue
                lado, linha = lado_linha(o.get("name", "") + " " + str(o.get("sv", m.get("sv", ""))).split("|")[0])
                if lado and linha is not None:
                    out.append({"jogador": jogador, "stat": stat, "lado": lado, "linha": linha, "odd": float(o["price"]),
                                "link": link, "odd_id": oid, "evento_id": e["id"]})
    return out


# nome do mercado (sem acentos/espaços) -> stat
STAT_ALT = {
    "pontosmaisdemenosdeincluindoprorrogacao": "Pontos",
    "rebotesmaisdemenosdeincluindoprorrogacao": "Rebotes",
    "assistenciasmaisdemenosdeincluindoprorrogacao": "Assistências",
    "3ptconseguidosmaisdemenosdeincluindoprorrogacao": "Cestas de 3",
    "pontosrebotesassistenciasmaisdemenosdeincluindoprorrogacao": "Pts+Reb+Ast",
    "ptsrebastmaisdemenosdeincluindoprorrogacao": "Pts+Reb+Ast",
    "ptsrebmaisdemenosdeincluindoprorrogacao": "Pts+Reb",
    "ptsastmaisdemenosdeincluindoprorrogacao": "Pts+Ast",
    "rebastmaisdemenosdeincluindoprorrogacao": "Reb+Ast",
}


# ---------------------------------------------------------------- 1win
# Lista de jogos: POST api-gateway.top-parser.com/matches/get-many (REST).
# Odds: socket.io em /push-server-v2/ (só WebSocket), mensagem "subscribe-match-odds".
# Props: grupos "Apostas especiais em jogador. <stat>", opções "<Jogador> Acima De 22.5".
WIN_API = "api-gateway.top-parser.com"
STAT_1WIN = {"pontos": "Pontos", "rebotes": "Rebotes", "assistencias": "Assistências",
             "lancamentosde3pontosconcretizados": "Cestas de 3", "pontosassistenciaserebotes": "Pts+Reb+Ast",
             "pontoserebotes": "Pts+Reb", "pontoseassistencias": "Pts+Ast"}


class WebSocket:
    """Cliente WebSocket mínimo (só biblioteca padrão) para o socket.io da 1win."""

    def __init__(self, host, path, headers, timeout=20):
        import base64, ssl
        raw = socket.create_connection((host, 443), timeout=timeout)
        self.s = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        key = base64.b64encode(os.urandom(16)).decode()
        h = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket", "Connection: Upgrade",
             f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"] + [f"{k}: {v}" for k, v in headers.items()]
        self.s.sendall(("\r\n".join(h) + "\r\n\r\n").encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            c = self.s.recv(4096)
            if not c:
                raise ConnectionError("WebSocket fechou no handshake")
            resp += c
        head, self.buf = resp.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.split(b"\r\n")[0].decode(errors="replace"))

    def _ler(self, n):
        while len(self.buf) < n:
            c = self.s.recv(65536)
            if not c:
                raise ConnectionError("WebSocket fechado")
            self.buf += c
        d, self.buf = self.buf[:n], self.buf[n:]
        return d

    def enviar(self, txt, op=1):
        import struct
        data = txt.encode()
        n = len(data)
        if n < 126:
            hdr = bytes([0x80 | op, 0x80 | n])
        elif n < 65536:
            hdr = bytes([0x80 | op, 0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr = bytes([0x80 | op, 0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def receber(self):
        import struct
        partes = []
        while True:
            b1, b2 = self._ler(2)
            op, n = b1 & 0x0F, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._ler(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._ler(8))[0]
            if b2 & 0x80:
                m = self._ler(4)
                payload = bytes(b ^ m[i % 4] for i, b in enumerate(self._ler(n)))
            else:
                payload = self._ler(n)
            if op == 8:
                raise ConnectionError("WebSocket fechado pelo servidor")
            if op == 9:
                self.enviar(payload.decode(errors="ignore"), op=10)
                continue
            if op in (0, 1, 2):
                partes.append(payload)
                if b1 & 0x80:
                    return b"".join(partes).decode("utf-8", "replace")

    def fechar(self):
        try:
            self.s.close()
        except OSError:
            pass


def _sem_acento(t):
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower())


def onewin(cfg_casa):
    p = cfg_casa.get("partner_id", "44ba10e5-7df2-47ab-a44d-dc93803c7a6e")
    site = cfg_casa.get("link", "https://one-vv9092.com/pt").rstrip("/")
    origem = re.match(r"https://[^/]+", site).group(0)
    hdr = {"Origin": origem, "Referer": origem + "/"}
    # As props da NBA ficam no torneio "NBA" e/ou num paralelo ("NBA. Team statistics (Singles only)"),
    # que só aparece quando as props abrem. Pega todos os torneios cujo nome bate com a regex.
    alvo = re.compile(cfg_casa.get("torneios_regex", r"^NBA(\.\s*(Team|Player).*)?$"), re.I)
    tor = http_json(f"https://{WIN_API}/tournaments/get-many?l=pt-BR&p={p}",
                    data={"service": "prematch", "sportId": 23, "include": {}}, headers=hdr)
    tids = [t["tournament"]["id"] for t in tor.get("result", {}).get("items", []) if alvo.search(t["tournament"].get("name", ""))]
    jogos = {}
    for tid in tids:
        r = http_json(f"https://{WIN_API}/matches/get-many?l=pt-BR&p={p}",
                      data={"service": "prematch", "sportId": 23, "excludeSportType": "polybet",
                            "tournamentId": tid, "limit": 100}, headers=hdr)
        jogos.update({m["id"]: m for m in r.get("result", {}).get("items", [])})
    if not jogos:
        return []
    ws = WebSocket(WIN_API, f"/push-server-v2/socket.io/?Language=pt&externalPartnerId={p}&EIO=4&transport=websocket",
                   {"User-Agent": UA, "Origin": origem, "x-external-partner-id": p})
    out = []
    try:
        ws.receber()            # "0{...}" abertura do engine.io
        ws.enviar("40")         # conecta no namespace
        ws.receber()            # "40{sid}"
        ws.enviar('42["subscribe",' + json.dumps({"messageType": "subscribe-match-odds",
                                                    "data": {"matchIds": list(jogos), "isBaseOddsGroups": False}}) + "]")
        faltam, fim = set(jogos), time.time() + 30
        while faltam and time.time() < fim:
            msg = ws.receber()
            if msg == "2":
                ws.enviar("3")  # ping/pong do engine.io
                continue
            if not msg.startswith('42["u"'):
                continue
            d = json.loads(msg[2:])[1]
            if d.get("messageType") != "match-odds-snapshot" or not d.get("data"):
                continue
            mid = d["data"].get("matchId")
            faltam.discard(mid)
            j = jogos.get(mid, {})
            link = f'{site}/betting/match/sport/{j.get("slug", "")}-{mid}'
            for g in d["data"].get("oddsGroups", []):
                nome = g.get("name", "")
                if not re.match(r"(?i)apostas especiais (em|de) jogador\.", nome):
                    continue
                stat = STAT_1WIN.get(_sem_acento(nome.split(".", 1)[1]))
                if not stat:
                    continue
                for o in g.get("oddsList", []):
                    lado = {"over": "Mais de", "under": "Menos de"}.get(o.get("outcome"))
                    v = (o.get("vars") or {}).get("v1")
                    if not lado or v is None or o.get("status") != 1 or not o.get("cf"):
                        continue
                    jogador = re.sub(r"\s+(Acima|Abaixo)\s+De\s+[\d.,]+\s*$", "", o.get("name", ""), flags=re.I).strip()
                    out.append({"jogador": jogador, "stat": stat, "lado": lado, "linha": float(v),
                                "odd": float(o["cf"]), "link": link})
    finally:
        ws.fechar()
    return out


# ---------------------------------------------------------------- Stake.jp
# A Stake não tem API pública de odds e o site barra leitura automática (verificação da Fastly),
# então o robô NÃO lê o site. Duas fontes autorizadas, ambas marcadas na odd ("origem"):
#  1) fornecedor licenciado de odds (OddsPapi, casa "stake"): liga sozinho quando existir a chave
#     O fornecedor só coleta 1 a 3 jogadores da Stake por jogo (nas outras casas são ~15): é limite dele, não nosso.
#     ODDSPAPI_KEY (segredo no GitHub). Plano grátis = 250 consultas/mês, gastas só perto dos jogos.
#  2) cotação manual: você vê a odd na Stake e manda no Telegram:  /stake Shai pontos acima 29.5 1.83
#     O robô responde na hora com odd justa, diferença e odd mínima, e compara a cada ciclo por 30 min.
ODDSPAPI = "https://api.oddspapi.io/v4/"
STAKE_LINK = "https://stake.jp/pt/sports/basketball/usa/nba"
STAT_ODDSPAPI = {"playertotals-points": "Pontos", "playertotals-rebounds": "Rebotes", "playertotals-assists": "Assistências",
                 "playertotals-3pointers": "Cestas de 3", "playertotals-3pointer": "Cestas de 3", "playertotals-ptsassreb": "Pts+Reb+Ast", "playertotals-ptsreb": "Pts+Reb",
                 "playertotals-ptsass": "Pts+Ast", "playertotals-assreb": "Reb+Ast"}
STAKE_CTX = {"estado": None, "refs": [], "nota": ""}  # o ciclo preenche (estado, referências da última checagem)


def _op_get(caminho, chave, **params):
    params["apiKey"] = chave.strip()
    try:
        return http_json(ODDSPAPI + caminho + "?" + urllib.parse.urlencode(params), timeout=40)
    except urllib.error.HTTPError as ex:  # mostra o motivo que o fornecedor deu (ex.: INVALID_API_KEY), sem a chave
        try:
            corpo = json.loads(ex.read().decode("utf-8", "ignore"))
            err = corpo.get("error", corpo) if isinstance(corpo, dict) else {}
            motivo = err.get("code") or err.get("message") or str(corpo)[:80]
        except Exception:  # noqa: BLE001
            motivo = ""
        raise RuntimeError(f"/{caminho} HTTP {ex.code} {motivo}".strip()) from None


def chave_oddspapi(txt):
    """A chave é um UUID; aceita se veio colada com aspas, espaços ou 'apiKey='. Sem UUID no texto -> None."""
    m = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", txt or "", re.I)
    return m.group() if m else None


def _nome_jogador(n):
    n = str(n or "").strip()
    if "," in n:  # "Gilgeous-Alexander, Shai" -> "Shai Gilgeous-Alexander"
        sob, _, nome = n.partition(",")
        n = f"{nome.strip()} {sob.strip()}"
    return n


def oddspapi_parse(resp, catalogo, slug="stake"):
    """Props de jogador de uma casa na resposta do OddsPapi (/odds-by-tournaments = lista de jogos, /odds = um jogo).
    catalogo: {marketId: {"tipo", "linha", "periodo", "outs": {outcomeId: nome}}} vindo de /markets."""
    out = []
    for j in resp if isinstance(resp, list) else [resp]:
        bk = (j.get("bookmakerOdds") or {}).get(slug)
        if not bk or bk.get("suspended") is True or bk.get("bookmakerIsActive") is False or j.get("statusId", 0) != 0:
            continue
        # o fornecedor manda ".../sports/e/e/e-e/46805816-times"; o fim (código e times) é igual ao da stake.jp
        caminho = re.search(r"/(\d+-[\w\-]+)", str(bk.get("fixturePath") or ""))
        link = f"{STAKE_LINK}/{caminho.group(1)}/markets/player-props" if caminho else STAKE_LINK
        for mid, m in (bk.get("markets") or {}).items():
            info = catalogo.get(str(mid))
            if not info or m.get("marketActive") is False or str(info.get("periodo", "result")).lower() not in ("result", "fulltime", ""):
                continue
            stat = STAT_ODDSPAPI.get(info["tipo"])
            if not stat:
                continue
            for oid, o in (m.get("outcomes") or {}).items():
                nome_out = str(info["outs"].get(str(oid), "")).lower()
                for p in (o.get("players") or {}).values():
                    if not p.get("active") or not p.get("price") or not p.get("playerName"):
                        continue
                    bo = str(p.get("bookmakerOutcomeId") or "").lower()
                    txt = nome_out + " " + bo
                    lado = "Mais de" if "over" in txt else "Menos de" if "under" in txt else None
                    linha = info.get("linha")
                    if linha in (None, 0) and p.get("bookmakerHandicap"):
                        linha = abs(float(p["bookmakerHandicap"]))
                    if linha in (None, 0):
                        mm = re.search(r"\d+(?:\.\d+)?", bo)
                        linha = float(mm.group()) if mm else None
                    if not lado or linha is None:
                        continue
                    out.append({"jogador": _nome_jogador(p["playerName"]), "stat": stat, "lado": lado, "linha": float(linha),
                                "odd": float(p["price"]), "link": link, "origem": "OddsPapi (fornecedor licenciado)",
                                "odd_em": p.get("changedAt") or p.get("bookmakerChangedAt")})
    return out


def ler_conta(conta, slug):
    """Resposta de /account: o plano fica dentro de "subscriptions" (a ativa)."""
    subs = conta.get("subscriptions") or [conta]
    sub = next((x for x in subs if x.get("is_active")), subs[0])
    casas = sub.get("bookmakers") or {}
    bk = casas.get(slug) if isinstance(casas, dict) else None
    return {"limite": sub.get("request_limit"), "usadas": sub.get("request_count"), "stake": slug in casas if casas else None,
            "props": (bk or {}).get("has_player_props"), "basquete": 11 in (sub.get("sport_ids") or [11])}


def intervalo_oddspapi(conta, agora):
    """Minutos entre consultas: divide o que resta do mês (menos 10% de folga) pelos dias, em ~10h de jogos por dia."""
    d = datetime.fromtimestamp(agora, timezone.utc)
    virada = datetime(d.year + d.month // 12, d.month % 12 + 1, 1, tzinfo=timezone.utc)
    dias = max(1.0, (virada - d).total_seconds() / 86400)
    limite = float(conta.get("limite") or 250)
    restam = limite * 0.9 - float(conta.get("usadas") or 0)
    return None if restam < 1 else max(2.0, 600 / (restam / dias))


def oddspapi_stake(cfg_casa, est, chave):
    """Consulta o fornecedor só com jogo nas próximas horas, no ritmo que a cota do mês permite."""
    op = est.setdefault("oddspapi", {})
    agora = time.time()
    slug = cfg_casa.get("slug_fornecedor", "stake")
    if "stake" not in op.get("conta", {}) or agora - op.get("conta_t", 0) > 3600:  # /account não gasta consulta
        op["conta"], op["conta_t"] = ler_conta(_op_get("account", chave), slug), agora
        log("oddspapi: plano", op["conta"])
    c = op["conta"]
    if c["stake"] is False:
        raise RuntimeError("o plano não inclui a Stake")
    if c["props"] is False:
        raise RuntimeError("o plano não inclui props de jogador da Stake")
    if not c["basquete"]:
        raise RuntimeError("o plano não inclui basquete")
    intervalo = float(cfg_casa.get("intervalo_fornecedor_min") or 0) or intervalo_oddspapi(c, agora)
    if intervalo is None:
        raise RuntimeError("consultas do mês acabaram; voltam no dia 1º")
    perto = any(0 < (horas_ate(r["inicio"]) or -1) <= 8 for r in STAKE_CTX["refs"] if r.get("inicio"))
    if not perto:
        STAKE_CTX["nota"] = "OddsPapi ligado, esperando jogo nas próximas 8h"
        return []
    if not op.get("catalogo") or agora - op.get("catalogo_t", 0) > 7 * 86400:
        cat = {}
        for m in _op_get("markets", chave, language="en"):
            if m.get("sportId") == 11 and m.get("playerProp") and m.get("marketType") in STAT_ODDSPAPI:
                cat[str(m["marketId"])] = {"tipo": m["marketType"], "linha": m.get("handicap"), "periodo": m.get("period", "result"),
                                           "outs": {str(x["outcomeId"]): x.get("outcomeName", "") for x in m.get("outcomes", [])}}
        op["catalogo"], op["catalogo_t"] = cat, agora
    if not op.get("nba_id"):
        tor = _op_get("tournaments", chave, sportId=11)
        nba = [x for x in tor if str(x.get("tournamentName", "")).strip().upper() == "NBA"]
        if not nba:
            raise RuntimeError("NBA não encontrada em /tournaments")
        op["nba_id"] = nba[0]["tournamentId"]
    if agora - op.get("odds_t", 0) >= 60 * intervalo:
        op["odds_t"] = agora
        resp = _op_get("odds-by-tournaments", chave, bookmaker=slug, tournamentIds=op["nba_id"], oddsFormat="decimal")
        op["ofertas"] = oddspapi_parse(resp, op["catalogo"], slug)
        op["jogos_lidos"] = len(resp) if isinstance(resp, list) else 1
        op["lido_t"] = agora
        c["usadas"] = (c.get("usadas") or 0) + 1
        log(f"oddspapi: {len(op['ofertas'])} props da Stake lidas")
    idade = (agora - op.get("lido_t", agora)) / 60
    conhecidos = {norm(r["jogador"]) for r in STAKE_CTX["refs"]}
    sem_ref = {}
    for o in op.get("ofertas", []):
        if norm(o["jogador"]) not in conhecidos:
            sem_ref[o["jogador"]] = sem_ref.get(o["jogador"], 0) + 1
    if len(sem_ref) != op.get("sem_ref"):  # nome escrito diferente faria a odd sumir da comparação sem aviso
        op["sem_ref"] = len(sem_ref)
        log("oddspapi: jogadores sem referência:", ", ".join(f"{k} ({v})" for k, v in sorted(sem_ref.items()))[:1500], "| link:", (op.get("ofertas") or [{}])[0].get("link"))
    STAKE_CTX["nota"] = (f"OddsPapi: {len(op.get('ofertas', []))} props de {len({o['jogador'] for o in op.get('ofertas', [])})} jogadores em {op.get('jogos_lidos', 0)} jogos, lido há {idade:.0f} min,"
                         f" próxima em {max(0, intervalo - (agora - op['odds_t']) / 60):.0f} min")
    if idade > float(cfg_casa.get("validade_fornecedor_min", 15)):  # odd velha não vira alerta: espera a próxima leitura
        return []
    return [{**o, "origem": f"{o['origem']}, lida há {idade:.0f} min"} for o in op.get("ofertas", [])]


def stakejp(cfg_casa):
    est = STAKE_CTX["estado"] if STAKE_CTX["estado"] is not None else {}
    est.get("oddspapi", {}).pop("diag", None)
    out, notas = [], []
    bruta = (os.environ.get("ODDSPAPI_KEY") or cfg_casa.get("oddspapi_key") or "").strip()
    chave = chave_oddspapi(bruta)
    if cfg_casa.get("fornecedor") == "oddspapi" and bruta and not chave:
        notas.append("a chave salva não é uma chave do OddsPapi (o formato não bate)")
    elif cfg_casa.get("fornecedor") == "oddspapi" and chave and time.time() < STAKE_CTX.get("pausa", 0):
        notas.append(STAKE_CTX["erro"])  # depois de um erro, tenta de novo só a cada 15 min
    elif cfg_casa.get("fornecedor") == "oddspapi" and chave:
        try:
            out += oddspapi_stake(cfg_casa, est, chave)
            notas.append(STAKE_CTX["nota"])
        except Exception as ex:  # noqa: BLE001
            STAKE_CTX["erro"], STAKE_CTX["pausa"] = f"fornecedor com erro ({str(ex)[:60]})", time.time() + 900
            notas.append(STAKE_CTX["erro"])
    else:
        notas.append("fornecedor desligado (sem chave)")
    agora, val = time.time(), 60 * float(cfg_casa.get("manual_validade_min", 30))
    man = [m for m in est.get("stake_manual", []) if agora - m["t"] < val]
    est["stake_manual"] = man
    for m in man:
        quando = datetime.fromtimestamp(m["t"], BRT).strftime("%H:%M")
        out.append({k: m[k] for k in ("jogador", "stat", "lado", "linha", "odd")} | {"link": STAKE_LINK, "origem": f"manual (você, às {quando})"})
    notas.append(f"{len(man)} manual")
    STAKE_CTX["nota"] = " · ".join(n for n in notas if n)
    return out


STAT_CMD = {"pontos": "Pontos", "ponto": "Pontos", "pts": "Pontos", "rebotes": "Rebotes", "reb": "Rebotes",
            "assistencias": "Assistências", "assist": "Assistências", "ast": "Assistências",
            "3": "Cestas de 3", "3pts": "Cestas de 3", "cestas": "Cestas de 3", "triplos": "Cestas de 3",
            "pra": "Pts+Reb+Ast", "pr": "Pts+Reb", "pa": "Pts+Ast", "ra": "Reb+Ast"}
LADO_CMD = {"acima": "Mais de", "mais": "Mais de", "over": "Mais de", "abaixo": "Menos de", "menos": "Menos de", "under": "Menos de"}
AJUDA_STAKE = ("Mande a odd que você viu na Stake.jp assim:\n<code>/stake Shai pontos acima 29.5 1.83</code>\n"
               "mercados: pontos, rebotes, assist, 3, pra, pr, pa, ra · lado: acima/abaixo\n"
               "<code>/stake limpar</code> apaga as cotações manuais.")


def ler_comando_stake(texto, refs):
    """'/stake Shai pontos acima 29.5 1.83' -> oferta (ou texto de erro)."""
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().strip()
    m = re.match(r"^/stake(?:@\w+)?\s+(.+?)\s+(\S+)\s+(\S+)\s+(\d+(?:[.,]\d+)?)\s+(\d+(?:[.,]\d+)?)\s*$", t, re.I)
    if not m:
        return None, AJUDA_STAKE
    nome, st, lado, linha, odd = m.groups()
    stat, ld = STAT_CMD.get(st.lower()), LADO_CMD.get(lado.lower())
    if not stat or not ld:
        return None, "Não entendi o mercado ou o lado.\n" + AJUDA_STAKE
    odd, linha = float(odd.replace(",", ".")), float(linha.replace(",", "."))
    if odd <= 1.01:
        return None, "Odd inválida."
    alvo = norm(nome)
    nomes = sorted({r["jogador"] for r in refs if r["stat"] == stat and alvo in norm(r["jogador"])}) or \
        sorted({r["jogador"] for r in refs if alvo in norm(r["jogador"])})
    if len(nomes) > 1:
        exatos = [n for n in nomes if norm(n) == alvo]
        if len(exatos) != 1:
            return None, "Mais de um jogador com esse nome: " + ", ".join(nomes[:6]) + ". Escreva o nome completo."
        nomes = exatos
    jogador = nomes[0] if nomes else nome.strip()
    return {"jogador": jogador, "stat": stat, "lado": ld, "linha": linha, "odd": odd}, None


def analisar_manual(cfg, estado, of):
    """Mesma conta do robô para uma cotação manual da Stake (sem gravar nada no histórico)."""
    todos = []
    comparar(STAKE_CTX["refs"], {"stake.jp": [{**of, "link": STAKE_LINK, "origem": "manual"}]},
             dict(estado.get("abertura", {})), todos, cfg, None, time.time(), None)
    return todos[0] if todos else None


def resposta_stake(cfg, estado, texto):
    if re.match(r"^/stake(?:@\w+)?\s+limpar\s*$", texto.strip(), re.I):
        estado["stake_manual"] = []
        return "Cotações manuais da Stake.jp apagadas."
    of, erro = ler_comando_stake(texto, STAKE_CTX["refs"])
    if erro:
        return erro
    estado.setdefault("stake_manual", []).append({**of, "t": time.time()})
    estado["stake_manual"] = estado["stake_manual"][-40:]
    cab = f"🎰 <b>Stake.jp · cotação manual</b>\n<b>{esc(of['jogador'])}</b> · {of['lado']} {br(of['linha'], 1)} {of['stat']} @ <b>{br(of['odd'])}</b>"
    x = analisar_manual(cfg, estado, of)
    if not x:
        return (cab + "\n\nSem referência (Pinnacle/FanDuel) para esse jogador e mercado agora, então não dá para calcular.\n"
                "Fica guardada 30 min: se a referência abrir, o robô compara sozinho.")
    fontes = " + ".join("FanDuel" if f == "fanduel" else "Pinnacle" for f in x.get("fontes", ["pinnacle"]))
    minimo = x["justa"] * (1 + x["ev_min"])
    if x["ev_min"] >= 1:  # regra do robô: fora da janela, nunca vira entrada
        motivo = ("faltam mais de 12h para o jogo: a referência ainda não está afiada, o robô só recomenda a partir de 12h antes"
                  if any("12h" in a for a in x.get("avisos", [])) else "odd fora da faixa que o robô aceita")
        return (cab + f"\n\nReferência ({' + '.join('FanDuel' if f == 'fanduel' else 'Pinnacle' for f in x.get('fontes', ['pinnacle']))}): "
                f"<b>{br(x['justa'])}</b> · diferença hoje <b>{pct(x['ev'])}</b>\n⏳ Ainda não: {motivo}.\n"
                "Fica guardada 30 min; mande de novo mais perto do jogo.")
    linha_ref = "" if x["ref_linha"] == of["linha"] else f" (linha {br(x['ref_linha'], 1)} ajustada)"
    veredito = ("✅ <b>Tem valor.</b> Entra na comparação do robô e vai pro site e pro alerta se passar na peneira."
                if x["ev"] >= x["ev_min"] else "❌ <b>Sem valor suficiente</b> nessa odd.")
    return (cab + f"\n\nReferência ({fontes}){linha_ref}: <b>{br(x['justa'])}</b>\nDiferença: <b>{pct(x['ev'])}</b> · {FORCA[x['f']]}"
            f"\n✅ Aposte se a odd estiver em <b>{br(minimo)} ou mais</b>\n{veredito}\nFonte da odd: você (manual). Guardada por 30 min.")


def nao_configurada(cfg_casa):
    return []


LEITORES = {"altenar": altenar, "1win": onewin, "stakejp": stakejp, "pendente": nao_configurada}


# ---------------------------------------------------------------- comparação
def horas_ate(iso):
    try:
        return (datetime.fromisoformat(iso.replace("Z", "+00:00")) - datetime.now(timezone.utc)).total_seconds() / 3600
    except Exception:  # noqa: BLE001
        return None


# como cada lista aparece escrita na página da br365/99play
LISTA_ALT = {"Cestas de 3": "3pt conseguidos", "Pts+Reb": "Pontos-Rebotes", "Pts+Ast": "Pontos-Assistências",
             "Pts+Reb+Ast": "Pontos - Rebotes- Assistências", "Reb+Ast": "Rebotes-Assistências"}


LISTA_STAKE = {"Cestas de 3": "Três Convertidos", "Pts+Reb": "Pontos + Rebotes", "Pts+Ast": "Pontos + Assistências",
               "Pts+Reb+Ast": "Pontos + Assistências + Rebotes", "Reb+Ast": "Assistências + Rebotes"}


def onde_clicar(x):
    """Caminho na casa até a odd (as casas não aceitam link que já coloca a odd no cupom)."""
    ln = f'{x["linha"]:g}'.replace(".", ",")
    if x.get("odd_id"):  # plataforma Altenar (br365, 99play)
        # Há duas listas por estatística: a primeira só tem "Mais de"; o "Menos de" fica na lista "… Mais de/Menos de", mais abaixo e fechada.
        lista = LISTA_ALT.get(x["stat"], x["stat"])
        return (f'aba "Especiais de Jogadores" → desça até a lista "{lista} Mais de/Menos de" e abra (a lista "{lista}" sozinha não tem Menos de)'
                f' → "Mostrar todos os jogadores" → {x["jogador"]} → {x["lado"]} {ln}')
    if "1win" in str(x.get("casa", "")).lower():
        lado = "Acima De" if x["lado"] == "Mais de" else "Abaixo De"
        return f'aba "Apostas em jogadores" → "Apostas especiais em jogador. {x["stat"]}" → {x["jogador"]} {lado} {ln}'
    if "stake" in str(x.get("casa", "")).lower():
        lado = "Acima" if x["lado"] == "Mais de" else "Abaixo"
        return f'Mercados → aba "Aposta ao Jogador" → {x["jogador"]} → "{LISTA_STAKE.get(x["stat"], x["stat"])}" → escolha a linha {ln} na setinha → {lado}'
    return f'mercados de jogador → {x["stat"]} → {x["jogador"]} → {x["lado"]} {ln}'


# ---------------------------------------------------------------- movimento das referências
# Guarda, para cada jogador/estatística em cada referência, a chance justa (sem margem) ao longo do tempo.
# Mede o movimento em chance real, então pega também quando a referência troca de linha (ex.: 3,5 -> 2,5).
JANELA_MOV = 90 * 60   # compara com o que a referência dizia há até 90 min
LIMIAR_MOV = 0.0075    # 0,75 ponto de chance ≈ queda de 0,03 na odd perto de 2,00 (o "Fixed Limit")


def registrar_refs(estado, refs, agora):
    hist = estado.setdefault("ref_hist", {})
    principal = {}
    for r in refs:  # várias linhas do mesmo jogador: fica a mais equilibrada (a linha principal)
        if not (r.get("over", 0) > 1 and r.get("under", 0) > 1):
            continue
        k = f'{r.get("fonte", "pinnacle")}|{norm(r["jogador"])}|{r["stat"]}'
        p = devig(r["over"], r["under"])
        if k not in principal or abs(p - 0.5) < abs(principal[k][1] - 0.5):
            principal[k] = (r["linha"], p)
    for k, (linha, p) in principal.items():
        h = hist.setdefault(k, [])
        if not h or h[-1][1] != linha or abs(h[-1][2] - p) > 0.002:
            h.append([int(agora), linha, round(p, 4)])
    for k in list(hist):
        hist[k] = [e for e in hist[k] if agora - e[0] < 4 * 3600][-240:]
        if not hist[k]:
            del hist[k]


def movimento(estado, fonte, jogador, stat, over, linha, agora):
    """Quanto a chance real do nosso lado mudou na referência (em pontos de 0 a 1) e há quantos minutos."""
    h = estado.get("ref_hist", {}).get(f"{fonte}|{norm(jogador)}|{stat}")
    if not h or len(h) < 2:
        return 0.0, 0
    antes = [e for e in h if e[0] <= agora - JANELA_MOV]
    base = antes[-1] if antes else h[0]

    def lado(e):
        p_ov = e[2] if e[1] == linha else shift(e[2], e[1], linha)
        return p_ov if over else 1 - p_ov
    return lado(h[-1]) - lado(base), int((agora - base[0]) / 60)


def marca_parada(item, hist, agora):
    """Linha atrasada: a chance real na referência (Pinnacle/FanDuel) subiu a favor do nosso lado
    e a casa não mexeu na odd desde então. É o sinal mais forte do método (a casa está lenta)."""
    k = f'{item["casa"]}|{norm(item["jogador"])}|{item["stat"]}|{item["lado"]}|{item["linha"]}'
    h = hist.get(k)
    if not h or abs(h["odd"] - item["odd"]) > 1e-9 or "p" not in h:
        hist[k] = {"odd": item["odd"], "p": item["p"], "t": agora}
        return k
    queda = item["p"] / h["p"] - 1 if h["p"] > 0 else 0  # quanto a odd justa caiu desde a última mexida da casa
    if item["p"] - h["p"] >= LIMIAR_MOV:
        mins = int((agora - h["t"]) / 60)
        item["parada"] = {"queda": round(queda, 4), "min": mins}
        item["avisos"].insert(0, f"casa parada: a referência caiu {queda * 100:.0f}% e a {item['casa']} não mexeu há {mins} min")
    return k


def comparar(pin, ofertas_por_casa, abertura, todos=None, cfg=None, hist=None, agora=None, estado=None):
    cfg = cfg or {}
    agora = agora or time.time()
    odd_min, odd_max = float(cfg.get("odd_min", 1.50)), float(cfg.get("odd_max", 6.0))
    vig_max = float(cfg.get("margem_max_pinnacle", 0.10))
    idx = {}
    for p in pin:
        idx.setdefault((norm(p["jogador"]), p["stat"]), []).append(p)
    achados, vivos = [], set()
    for casa, ofertas in ofertas_por_casa.items():
        for of in ofertas:
            refs_todas = idx.get((norm(of["jogador"]), of["stat"]))
            if not refs_todas:
                continue
            over = of["lado"] == "Mais de"
            # uma referência por fonte (Pinnacle, FanDuel): a linha mais próxima da casa
            por_fonte = {}
            for r in refs_todas:
                f_ = r.get("fonte", "pinnacle")
                if abs(r["linha"] - of["linha"]) <= 2 and (f_ not in por_fonte or abs(r["linha"] - of["linha"]) < abs(por_fonte[f_]["linha"] - of["linha"])):
                    por_fonte[f_] = r
            if not por_fonte:
                continue
            refs, evs = [], {}
            for f_, r in por_fonte.items():
                a_, b_ = (r["over"], r["under"]) if over else (r["under"], r["over"])
                a0_ = abertura.setdefault(f'{f_}|{norm(r["jogador"])}|{r["stat"]}|{r["linha"]}|{"o" if over else "u"}', a_)
                refs.append({"nome": f_, "linha": r["linha"], "a": a_, "b": b_, "a0": a0_})
                one = analisa(over, of["linha"], of["odd"], [refs[-1]])
                if one:
                    evs[f_] = one["ev"]
            ref = por_fonte.get("pinnacle") or next(iter(por_fonte.values()))
            a, b, a0 = next((x["a"], x["b"], x["a0"]) for x in refs if x["nome"] == ref.get("fonte", "pinnacle"))
            movs = {}  # movimento de cada referência no histórico (chance do nosso lado)
            if estado is not None:
                for f_ in por_fonte:
                    d, mins = movimento(estado, f_, of["jogador"], of["stat"], over, of["linha"], agora)
                    if abs(d) >= LIMIAR_MOV:
                        movs[f_] = (d, mins)
            mov_ext = sum(1 if d > 0 else -1 for d, _ in movs.values()) if estado is not None else None
            an = analisa(over, of["linha"], of["odd"], refs, mov_ext)
            if not an:
                continue
            fontes = sorted(por_fonte)
            if len(evs) >= 2 and min(evs.values()) < 0:
                an["f"], an["mult"], an["ev_min"] = 1, 0.5, max(an["ev_min"], 0.09)  # as referências discordam
            vig = margem(a, b)
            if vig > vig_max:
                continue  # Pinnacle com margem alta nesse mercado = referência pouco confiável
            avisos = []
            fonte_ref = ref.get("fonte", "pinnacle")
            limite_vig = 0.085 if fonte_ref == "fanduel" else 0.07  # FanDuel trabalha normalmente com ~7%
            if vig > limite_vig:
                an["ev_min"] += 0.01
                avisos.append(f"margem alta na {'FanDuel' if fonte_ref == 'fanduel' else 'Pinnacle'}")
            h = horas_ate(ref["inicio"])
            if h is not None and h > 12:
                an["ev_min"] = max(an["ev_min"], 9.0)  # cedo demais: a Pinnacle ainda não está afiada
                avisos.append("mais de 12h para o jogo")
            elif h is not None and h > 6:
                an["ev_min"] += 0.01
                avisos.append("linha cedo (Pinnacle ainda com limite baixo)")
            if h is not None and 0 < h <= 2:
                avisos.append("últimas 2h: a melhor janela")
            queda = a0 / a - 1 if a > 1 else 0
            if queda >= 0.03:
                avisos.append(f"steam: {'FanDuel' if fonte_ref == 'fanduel' else 'Pinnacle'} caiu {queda * 100:.0f}% desde a abertura")
            if not (odd_min <= of["odd"] <= odd_max):
                an["ev_min"] = max(an["ev_min"], 9.0)  # fora da faixa de odds: nunca vira entrada
                avisos.append("odd fora da faixa")
            for f_, (d, mins) in movs.items():
                nome_f = "FanDuel" if f_ == "fanduel" else "Pinnacle"
                avisos.append(f"{nome_f} {'a favor' if d > 0 else 'contra'}: chance {'+' if d > 0 else ''}{d * 100:.1f} pts em {mins} min")
            if an["mov"] < 0:
                avisos.append("mercado indo contra: a referência subiu (exige EV maior)")
            if len(evs) >= 2:
                avisos.append("Pinnacle e FanDuel concordam" if min(evs.values()) >= 0 else "Pinnacle e FanDuel discordam")
            item = {**of, "casa": casa, "jogo": ref["jogo"], "inicio": ref["inicio"], "fontes": fontes, "ev_fontes": evs,
                    "ref_linha": ref["linha"], "ref_a": a, "ref_a0": a0, "ref_b": b, "vig": vig, "avisos": avisos, **an}
            item["onde"] = onde_clicar(item)
            if hist is not None:
                vivos.add(marca_parada(item, hist, agora))
            # casa em atraso confirmado (a referência andou a nosso favor e a casa ficou parada):
            # vira força alta mesmo com uma referência só, desde que a linha não seja estimada e ninguém discorde
            if (item.get("parada") and not an["estim"] and an["mov"] >= 0 and item["f"] < 3
                    and not (len(evs) >= 2 and min(evs.values()) < 0) and item["ev_min"] < 9):
                item["ev_min"] -= {2: 0.06, 1: 0.09}[item["f"]] - 0.04
                item["f"], item["mult"] = 3, 1
                item["avisos"].insert(1, "força alta por atraso confirmado da casa")
            if todos is not None:
                todos.append(item)
            if item["ev"] >= item["ev_min"]:
                achados.append(item)
    if hist is not None:
        for k in list(hist):
            if k not in vivos:
                del hist[k]
    achados.sort(key=lambda x: x["ev"] * x["mult"] * (1.5 if x.get("parada") else 1), reverse=True)
    # mesma aposta em várias casas: fica a melhor, as outras viram "também em"
    melhor = {}
    for x in achados:
        k = (norm(x["jogador"]), x["stat"], x["lado"])
        if k in melhor:
            melhor[k].setdefault("outras", []).append({"casa": x["casa"], "odd": x["odd"], "linha": x["linha"], "ev": x["ev"], "link": x.get("link", "")})
        else:
            melhor[k] = x
    return list(melhor.values())


def cruzar_casas(ofertas_por_casa, pin_idx=None):
    """Surebet: Mais numa casa + Menos em outra, mesma linha, com 1/a + 1/b < 1 (lucro garantido).
    Middle: Mais na linha menor numa casa e Menos na linha maior em outra; se cair no meio, ganha as duas."""
    por = {}
    for casa, ofs in ofertas_por_casa.items():
        for o in ofs:
            por.setdefault((norm(o["jogador"]), o["stat"]), []).append({**o, "casa": casa})
    res = []
    for (_, stat), lst in por.items():
        overs = [o for o in lst if o["lado"] == "Mais de"]
        unders = [o for o in lst if o["lado"] == "Menos de"]
        for ov in overs:
            for un in unders:
                if ov["casa"] == un["casa"] or un["linha"] < ov["linha"]:
                    continue
                soma = 1 / ov["odd"] + 1 / un["odd"]
                if un["linha"] == ov["linha"] and soma < 0.995:
                    tipo, ganho = "surebet", 1 / soma - 1
                elif un["linha"] > ov["linha"] and soma < 1.06:
                    tipo, ganho = "middle", 1 / soma - 1  # retorno se não cair no meio (pode ser negativo)
                else:
                    continue
                st_ov = 1 / ov["odd"] / soma  # fração da stake total em cada lado (retorno igual)
                res.append({"tipo": tipo, "jogador": ov["jogador"], "stat": stat, "ganho": ganho,
                            "meio": [ov["linha"], un["linha"]], "frac_mais": st_ov,
                            "mais": {k: ov.get(k) for k in ("casa", "odd", "linha", "link")},
                            "menos": {k: un.get(k) for k in ("casa", "odd", "linha", "link")}})
    res.sort(key=lambda r: (r["tipo"] != "surebet", -r["ganho"]))
    return res[:30]


def cobertura(todos):
    """Apostas de cobertura (Mr. Liiiimited): quase sem custo (EV entre -2,5% e 0), em mercado popular
    (Mais de, pontos ou PRA de jogador conhecido), para a conta parecer de apostador comum."""
    ok = [t for t in todos if -0.025 <= t["ev"] < 0 and t["lado"] == "Mais de"
          and t["stat"] in ("Pontos", "Pts+Reb+Ast") and 1.6 <= t["odd"] <= 2.4 and not t.get("estim")]
    ok.sort(key=lambda t: t["ev"], reverse=True)
    vistos, out = set(), []
    for t in ok:
        k = (t["casa"], norm(t["jogador"]))
        if k not in vistos:
            vistos.add(k)
            out.append(t)
    return out[:12]


# ---------------------------------------------------------------- Telegram
FORCA = {3: "🟢 força alta", 2: "🟡 força média", 1: "🔴 força baixa"}


def hora(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(BRT).strftime("%d/%m %H:%M")
    except Exception:  # noqa: BLE001
        return ""


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def mensagem(x, pos, st, banca):
    """Alerta curto: odd justa da referência x odd da casa, a diferença e onde apostar."""
    fontes = " + ".join("FanDuel" if f == "fanduel" else "Pinnacle" for f in x.get("fontes", ["pinnacle"]))
    linhas = ["◆ <b>SHARPEDGE</b> · 🔥 <b>ODD DESREGULADA</b>",
              f"<b>{esc(x['jogador'])}</b> · {x['lado']} {br(x['linha'], 1)} {x['stat']}",
              f"{esc(x['jogo'])} · {hora(x['inicio'])}",
              "",
              f"Referência ({fontes}): <b>{br(x['justa'])}</b>",
              f"{esc(x['casa']).upper()}: <b>{br(x['odd'])}</b>" + (f" <i>(odd: {esc(x['origem'])})</i>" if x.get("origem") else ""),
              f"Diferença: <b>{pct(x['ev'])}</b>",
              f"✅ Aposte se a odd estiver em <b>{br(x.get('odd_min') or x['justa'] * (1 + x['ev_min']))} ou mais</b>"]
    if x.get("parada"):
        linhas.append(f"Casa parada há {x['parada']['min']} min (referência caiu {x['parada']['queda'] * 100:.0f}%)")
    if x.get("noticia"):
        linhas.append(f"📰 Notícia: {esc(x['noticia']['jogador'])} está fora (há {x['noticia']['min']} min)")
    if x.get("outras"):
        linhas.append("Também em: " + ", ".join(f"{esc(o['casa'])} {br(o['odd'])}" for o in x["outras"]))
    if x["suspeito"]:
        linhas.append("❗ Diferença muito alta: confira se o jogador vai jogar")
    un = banca * GESTAO["unidade"]
    linhas += ["", f"💰 <b>Stake: R$ {br(st)} = {br(st / un, 1)} unidade(s)</b>",
               f"1 unidade = R$ {br(un)} ({GESTAO['unidade'] * 100:g}% da banca de R$ {br(banca)})"]
    if x.get("link", "").startswith("https://"):
        linhas.append(f'👉 <a href="{esc(x["link"])}">Abrir o jogo na {esc(x["casa"])}</a>')
        if x.get("onde"):
            linhas.append(f'↳ {esc(x["onde"])}')
    return "\n".join(linhas)


def tg(cfg, metodo, dados):
    return http_json(f"https://api.telegram.org/bot{cfg['telegram_token']}/{metodo}", data=dados,
                     timeout=int(dados.get("timeout", 0)) + 15)


def chat_id(cfg):
    if cfg.get("telegram_chat_id"):
        return cfg["telegram_chat_id"]
    r = tg(cfg, "getUpdates", {"allowed_updates": ["message", "my_chat_member", "channel_post", "edited_message"]})
    res = r.get("result", [])
    log("telegram getUpdates:", r.get("ok"), len(res), "atualizações, tipos:", sorted({k for u in res for k in u if k != "update_id"}))
    msgs = [u.get("message") or u.get("edited_message") or u.get("channel_post") for u in res]
    msgs = [m for m in msgs if m] or [{"chat": u["my_chat_member"]["chat"]} for u in res if u.get("my_chat_member")]
    if not msgs:
        try:
            nome = "@" + tg(cfg, "getMe", {})["result"]["username"]
        except Exception:  # noqa: BLE001
            nome = "o seu bot"
        try:
            wh = tg(cfg, "getWebhookInfo", {})["result"].get("url")
        except Exception:  # noqa: BLE001
            wh = ""
        sys.exit(f"Nenhuma mensagem recebida por {nome}. Mande 'oi' para {nome} no Telegram e rode de novo."
                 + (" (o bot tem um webhook ligado, que consome as mensagens)" if wh else ""))
    cfg["telegram_chat_id"] = msgs[-1]["chat"]["id"]
    salvar(CFG_PATH, cfg)
    log("chat do Telegram encontrado e salvo")
    return cfg["telegram_chat_id"]


def enviar(cfg, texto, botoes=None):
    d = {"chat_id": chat_id(cfg), "text": texto, "parse_mode": "HTML", "disable_web_page_preview": True}
    if botoes:
        d["reply_markup"] = {"inline_keyboard": botoes}
    return tg(cfg, "sendMessage", d)


# ---------------------------------------------------------------- botão "Fiz a aposta"
# O alerta leva um botão. Ao tocar, a aposta (odd e stake indicadas) vai para a caderneta:
# fica em estado["apostas_tg"], que é publicada junto com os dados e o site junta na caderneta.
def enviar_alerta(cfg, texto, botoes):
    """Envia o alerta; se o Telegram recusar, tenta de novo e por fim manda sem formatação. Nunca derruba a rodada."""
    simples = re.sub(r"<[^>]+>", "", texto).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    for n, manda in enumerate((lambda: enviar(cfg, texto, botoes), lambda: enviar(cfg, texto, botoes),
                               lambda: tg(cfg, "sendMessage", {"chat_id": chat_id(cfg), "text": simples}))):
        try:
            manda()
            return True
        except Exception as ex:  # noqa: BLE001
            log(f"telegram: alerta recusado (tentativa {n + 1})", str(ex)[:100])
            time.sleep(2)
    return False


def odd_minima(x, cfg):
    """Menor odd que ainda vale: o EV mínimo do filtro dos alertas (hoje 10%) contra a odd justa."""
    ev = max(float((cfg.get("filtro_alertas") or {}).get("ev_min_pct", 0)) / 100, x.get("ev_min", 0))
    return round(x["justa"] * (1 + ev), 2)


def botoes_alerta(x, aid, st, registrada=False):
    linhas = []
    if x.get("link", "").startswith("https://"):
        linhas.append([{"text": f"👉 Abrir na {x['casa']}", "url": x["link"]}])
    if registrada:
        linhas.append([{"text": "✅ Registrada na caderneta", "callback_data": "ok"}])
    else:
        linhas.append([{"text": f"✅ Fiz a aposta · R$ {br(st)} @ {br(x['odd'])}", "callback_data": f"ap|{aid}"}])
    return linhas


def ler_filtros(cod):
    """Código que o site monta no botão "salvar em todos os aparelhos": f_<ev>_<hmin>_<hmax>_<odd máx>_<casas escondidas>,
    números x100 e casas só com letras/números, separadas por hífen."""
    m = re.fullmatch(r"f_(\d{1,5})_(\d{1,5})_(\d{1,5})_(\d{1,6})_([a-z0-9-]*)", cod.strip())
    if not m:
        return None
    ev, hmin, hmax, omax = (int(x) / 100 for x in m.groups()[:4])
    return {"ev": ev, "hmin": hmin, "hmax": hmax, "omax": omax, "casas": [c for c in m.group(5).split("-") if c]}


# ---------------------------------------------------------------- caderneta igual em todos os aparelhos
# A lista oficial é estado["apostas_tg"]. O que foi feito à mão num aparelho (aposta nova, apagada ou resultado corrigido)
# chega por uma mensagem "/sync <código>" que o site monta e você envia no Telegram.
STATS_SYNC = ("Pontos", "Rebotes", "Assistências", "Cestas de 3", "Pts+Reb+Ast", "Pts+Reb", "Pts+Ast", "Reb+Ast")
RES_SYNC = ("pendente", "ganhou", "perdeu", "anulada", "devolvida")


def _n(v, lo, hi, nulo=False):
    if v is None and nulo:
        return None
    v = float(v)
    if not lo <= v <= hi:
        raise ValueError("número fora da faixa")
    return v


def aplicar_sync(estado, cod):
    """Código da mensagem /sync do Telegram (reserva, quando o envio automático falha)."""
    import base64
    cod = "".join(cod.split())
    return aplicar_recado(estado, json.loads(base64.urlsafe_b64decode(cod + "=" * (-len(cod) % 4)).decode("utf-8")))


def aplicar_recado(estado, j):
    """Aplica o que foi feito num aparelho na lista oficial. Repetir o mesmo recado não muda nada. Devolve (novas, apagadas, corrigidas, repetidas)."""
    idok = lambda i: isinstance(i, str) and re.fullmatch(r"[A-Za-z0-9]{3,24}", i)
    novas = []
    for c in j.get("n", []):  # confere tudo antes de mexer na lista
        i, criado, jog, st, lado, linha, casa, odd, stake_, ini, jogo, ev, justa, forca, h, fech, atual, res, valor, mt = c
        if not idok(i) or not str(jog).strip():
            raise ValueError("aposta inválida")
        novas.append({"id": i, "criado": int(_n(criado, 0, 4e12)), "jogador": str(jog)[:60], "stat": STATS_SYNC[int(_n(st, 0, 7))],
                      "lado": "Menos de" if lado else "Mais de", "linha": _n(linha, 0, 200), "casa": str(casa)[:30], "odd": _n(odd, 1.001, 1000),
                      "stake": _n(stake_, 0.01, 1e6), "inicio": datetime.fromtimestamp(_n(ini, 1, 4e9), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ini else "",
                      "jogo": str(jogo or "")[:80], "ev": _n(ev, -1, 100, True), "justa": _n(justa, 0, 1000, True), "forca": _n(forca, 0, 9, True),
                      "h": _n(h, -1e4, 1e4, True), "fech": _n(fech or 0, 0, 1000), "atual": _n(atual, 0, 1000, True), "res": RES_SYNC[int(_n(res, 0, 4))],
                      "valor": _n(valor, 0, 300, True), "manual_t": _n(mt or 0, 0, 4e12), "manual": bool(mt)})
    corr = [(i, RES_SYNC[int(_n(r, 0, 4))], _n(t, 1, 4e12)) for i, r, t in j.get("r", []) if idok(i)]
    filtros = contas = None
    if j.get("f"):  # filtros da página Gestão
        filtros = {**(ler_filtros(str(j["f"][0])) or {}), "t": _n(j["f"][1], 0, 4e9)}
        if "ev" not in filtros:
            raise ValueError("filtro inválido")
    if j.get("c"):  # situação das contas nas casas
        contas = {"t": _n(j["c"][1], 0, 4e12), "v": {str(k)[:30]: {"st": v["st"] if v.get("st") in ("ok", "lim", "blk") else "ok", "max": _n(v.get("max") or 0, 0, 1e6)}
                                                    for k, v in list(j["c"][0].items())[:30]}}
    if filtros and filtros["t"] > ((estado.get("prefs") or {}).get("t") or 0):
        estado["prefs"] = filtros
    if contas and contas["t"] > ((estado.get("contas") or {}).get("t") or 0):
        estado["contas"] = contas
    regs, fora = estado.setdefault("apostas_tg", []), estado.setdefault("apostas_apagadas", [])
    n = d = c_ = rep = 0
    for i in j.get("d", []):
        if idok(i) and i not in fora:
            fora.append(i)
            d += any(a["id"] == i for a in regs)
    regs[:] = [a for a in regs if a["id"] not in fora]
    igual = lambda a: (norm(a["jogador"]), a["stat"], a["lado"], float(a["linha"]), a["casa"], round(float(a["odd"]), 2), float(a["stake"]), int(ts(a.get("inicio")) or 0) // 60)
    for a in novas:
        if a["id"] in fora or any(x["id"] == a["id"] for x in regs):
            continue
        gemea = next((x for x in regs if igual(x) == igual(a)), None)
        if gemea:  # a mesma aposta digitada em dois aparelhos: fica uma só, com o fechamento que faltar
            for c in ("fech", "atual"):
                if not (gemea.get(c) or 0) > 1 and (a.get(c) or 0) > 1:
                    gemea[c] = a[c]
            fora.append(a["id"])
            rep += 1
            continue
        regs.append(a)
        n += 1
    for i, r, t in corr:
        for a in regs:
            if a["id"] == i and t > (a.get("manual_t") or 0):
                a.update(res=r, manual=True, manual_t=t)
                c_ += 1
    del fora[:-1000]
    return n, d, c_, rep


def ler_recados(estado, api="https://api.github.com"):
    """Lê o que os aparelhos (já logados com a senha) mandaram para o repositório privado e aplica na caderneta oficial."""
    tk = os.environ.get("CADERNETA_TOKEN", "").strip()
    if not tk or not estado.get("trancado"):
        return
    desde = f"&since={estado['canal_desde']}" if estado.get("canal_desde") else ""
    for pag in range(1, 11):
        lote = http_json(f"{api}/repos/{cofre.REPO_CADERNETA}/issues/1/comments?per_page=100&page={pag}{desde}",
                         headers={"Accept": "application/vnd.github+json", "Authorization": "Bearer " + tk})
        for m in lote:
            try:
                r = aplicar_recado(estado, json.loads(m["body"]))
                if any(r):
                    log("caderneta: %d novas, %d apagadas, %d corrigidas, %d repetidas (site)" % r)
            except Exception:  # noqa: BLE001
                log("caderneta: recado inválido ignorado")
            estado["canal_desde"] = m["updated_at"]
        if len(lote) < 100:
            break


def cuidar_apostas(estado, todos, pj, agora):
    """Resultado e odd de fechamento das suas apostas na lista oficial, para não depender do aparelho em que o site foi aberto."""
    casas = {(t["casa"], norm(t["jogador"]), t["stat"], t["lado"], float(t["linha"])): t["odd"] for t in todos}
    for l in estado.get("lab", []):  # última odd da casa antes do jogo, para a aposta que só chega à caderneta depois do início
        if (ts(l.get("inicio")) or 0) > agora:
            o = casas.get((l["casa"], norm(l["jogador"]), l["stat"], l["lado"], float(l["linha"])))
            if o:
                l["odd_ult"] = round(o, 3)
    for a in estado.get("apostas_tg", []):
        t0 = ts(a.get("inicio"))
        if not t0:
            continue
        nj, linha = norm(a["jogador"]), float(a["linha"])
        if agora < t0:
            p, o = pj.get((nj, a["stat"], linha)), casas.get((a["casa"], nj, a["stat"], a["lado"], linha))
            if p and 0 < p < 1:
                a["fech"] = round(1 / (p if a["lado"] == "Mais de" else 1 - p), 3)
            if o:
                a["atual"] = round(o, 3)
            continue
        if not (a.get("fech") or 0) > 1 or not (a.get("atual") or 0) > 1:  # sem fechamento guardado: usa o do laboratório, da mesma linha e casa
            for l in estado.get("lab", []):
                if (l["casa"] == a["casa"] and l["stat"] == a["stat"] and l["lado"] == a["lado"] and float(l["linha"]) == linha
                        and norm(l["jogador"]) == nj and abs((ts(l["inicio"]) or 0) - t0) < 4 * 3600):
                    if not (a.get("fech") or 0) > 1 and l.get("justa_fech"):
                        a["fech"] = l["justa_fech"]
                    if not (a.get("atual") or 0) > 1 and l.get("odd_ult"):
                        a["atual"] = l["odd_ult"]
        if a.get("res", "pendente") == "pendente" and not a.get("manual") and agora - t0 > 1.5 * 3600:
            r = resultado_de(estado, a)
            if r:
                a["res"], a["valor"] = r
                a["auto"] = True


def nome_do_bot(cfg, estado):
    """@ do robô no Telegram, para o site montar o link que salva os filtros."""
    if not estado.get("bot_nome") and cfg.get("telegram_token") and "COLE" not in cfg["telegram_token"]:
        try:
            estado["bot_nome"] = tg(cfg, "getMe", {})["result"]["username"]
        except Exception as ex:  # noqa: BLE001
            log("telegram: erro no getMe", str(ex)[:60])
    return estado.get("bot_nome", "")


def toque_blowout(dado, api="https://api.github.com"):
    """Botão de um aviso do BLOWOUT ENGINE (outro motor). O Telegram só deixa um programa ler os botões, e é este; aqui o toque é apenas
    repassado para a caixa de recados privada daquele motor. Não toca em nada do EV+ nem da caderneta."""
    _, q, eid = dado.split("|", 2)
    acao, resp = {"c": ("confirmar", "Registrada ✅ Se a odd foi outra, ajuste no site."), "d": ("descartar", "Certo, ficou de fora."), "r": ("reabrir", "Desfeito.")}[q]
    tk = os.environ.get("CADERNETA_TOKEN", "").strip()
    if not tk:
        return "Não consigo registrar daqui. Use a aba Blowout do site."
    http_json(f"{api}/repos/{cofre.REPO_CADERNETA}/issues/2/comments", {"body": json.dumps({"m": "entrada", "id": eid, "acao": acao, "t": int(time.time() * 1000)})},
              headers={"Accept": "application/vnd.github+json", "Authorization": "Bearer " + tk})
    return resp


def processar_telegram(cfg, estado, espera=0):
    """Lê os toques nos botões (espera até `espera` s por eles) e registra as apostas."""
    try:
        r = tg(cfg, "getUpdates", {"offset": estado.get("tg_offset", 0), "timeout": int(espera),
                                   "allowed_updates": ["callback_query", "message"]})
    except Exception as ex:  # noqa: BLE001
        log("telegram: erro lendo botões", str(ex)[:80])
        time.sleep(min(espera, 5))
        return
    info, regs = estado.setdefault("alertas_info", {}), estado.setdefault("apostas_tg", [])
    for u in r.get("result", []):
        estado["tg_offset"] = u["update_id"] + 1
        q = u.get("callback_query")
        msg_txt = u.get("message") or {}
        if not q and str(msg_txt.get("text", "")).lower().startswith("/stake"):
            if str(msg_txt.get("chat", {}).get("id")) == str(cfg.get("telegram_chat_id")):  # só o seu chat
                try:
                    enviar(cfg, resposta_stake(cfg, estado, msg_txt["text"]))
                    log("stake.jp: cotação manual recebida")
                except Exception as ex:  # noqa: BLE001
                    log("stake.jp: erro no comando", str(ex)[:100])
            continue
        if not q and re.match(r"^/start\s+f_", str(msg_txt.get("text", ""))):
            if str(msg_txt.get("chat", {}).get("id")) == str(cfg.get("telegram_chat_id")):  # só o seu chat
                p = ler_filtros(msg_txt["text"].split(None, 1)[1])
                if p:
                    estado["prefs"] = {**p, "t": time.time()}
                    log("filtros do site salvos pelo Telegram")
                try:
                    enviar(cfg, (f"✅ <b>Filtros do site salvos</b>\nEV mínimo: {p['ev']:g}% · de {p['hmin']:g}h a {p['hmax']:g}h antes · odd máxima: "
                                 f"{br(p['omax']) if p['omax'] else 'sem limite'}\nEm até 3 minutos vale no celular e no computador.") if p else
                           "Não entendi os filtros. Salve de novo pela página Gestão do site.")
                except Exception as ex:  # noqa: BLE001
                    log("filtros: erro respondendo", str(ex)[:80])
            continue
        if not q and re.match(r"^/sync\s", str(msg_txt.get("text", ""))):
            if str(msg_txt.get("chat", {}).get("id")) == str(cfg.get("telegram_chat_id")):  # só o seu chat
                try:
                    n_, d_, c_, rep_ = aplicar_sync(estado, msg_txt["text"].split(None, 1)[1])
                    regs = estado["apostas_tg"]
                    log(f"caderneta: {n_} novas, {d_} apagadas, {c_} corrigidas, {rep_} repetidas")
                    resp = (f"✅ <b>Caderneta atualizada</b>\n{n_} aposta(s) nova(s) · {d_} apagada(s) · {c_} resultado(s) corrigido(s)"
                            + (f" · {rep_} repetida(s) ignorada(s)" if rep_ else "") + "\nEm alguns minutos fica igual em todos os aparelhos.")
                except Exception as ex:  # noqa: BLE001
                    log("caderneta: código recusado", str(ex)[:100])
                    resp = "Não entendi o código da caderneta, e nada foi alterado. Abra o site e toque de novo em \"Enviar para todos os aparelhos\"."
                try:
                    enviar(cfg, resp)
                except Exception as ex:  # noqa: BLE001
                    log("caderneta: erro respondendo", str(ex)[:80])
            continue
        if not q:
            continue
        dado, msg, texto = q.get("data", ""), q.get("message") or {}, "Ok"
        if str((msg.get("chat") or {}).get("id")) != str(cfg.get("telegram_chat_id")):
            log("telegram: toque de outro chat ignorado")  # só o seu chat registra aposta
            continue
        if dado.startswith("bl|"):
            try:
                texto = toque_blowout(dado)
                log("blowout: toque repassado")  # sem detalhes: este registro é público
            except Exception as ex:  # noqa: BLE001
                texto = "Não consegui registrar agora. Tente de novo ou use o site."
                log("blowout: erro repassando o toque", type(ex).__name__)
        if dado.startswith("ap|"):
            aid = dado[3:]
            x = info.get(aid)
            if not x:
                texto = "Alerta antigo: registre pelo site."
            elif any(a["id"] == "tg" + aid for a in regs):
                texto = "Essa aposta já está na caderneta."
            else:
                regs.append({**x, "id": "tg" + aid, "criado": int(time.time() * 1000), "res": "pendente", "fech": 0})
                texto = f"Registrada: R$ {br(x['stake'])} @ {br(x['odd'])} na {x['casa']}"
                log("aposta registrada pelo Telegram")  # sem detalhes: este registro é público
                try:
                    tg(cfg, "editMessageReplyMarkup", {"chat_id": msg["chat"]["id"], "message_id": msg["message_id"],
                                                       "reply_markup": {"inline_keyboard": botoes_alerta(x, aid, x["stake"], True)}})
                except Exception:  # noqa: BLE001
                    pass
        try:
            tg(cfg, "answerCallbackQuery", {"callback_query_id": q["id"], "text": texto})
        except Exception:  # noqa: BLE001
            pass  # toque antigo: o Telegram não aceita mais resposta
    estado["apostas_tg"] = regs[-3000:]  # é a caderneta oficial: cortar cedo mudaria o lucro total
    agora = time.time()
    for k in [k for k, v in info.items() if agora - v.get("t", 0) > 72 * 3600]:  # guarda até sair o relatório
        del info[k]
    salvar(ESTADO_PATH, estado)


def apostado_hoje(estado):
    """Soma do que VOCÊ registrou hoje no Telegram (botão de aposta). Alerta enviado não é aposta feita."""
    hoje = datetime.now(BRT).date()
    return sum(float(a.get("stake") or 0) for a in estado.get("apostas_tg", [])
               if datetime.fromtimestamp(a.get("criado", 0) / 1000, BRT).date() == hoje)


def esperar(cfg, estado, segundos, pode_enviar):
    """Espera até a próxima checagem; com Telegram ligado, registra os toques na hora."""
    fim = time.time() + segundos
    while True:
        falta = fim - time.time()
        if falta <= 1:
            return
        if pode_enviar:
            processar_telegram(cfg, estado, min(25, falta))
        else:
            time.sleep(falta)


# ---------------------------------------------------------------- ciclo
# ---------------------------------------------------------------- gatilho por lesão
# Quando um jogador passa a "Out" no relatório da ESPN, as props dos colegas mudam na Pinnacle/FanDuel
# em minutos e as casas lentas demoram. O robô avisa a notícia, olha mais rápido por 20 min
# e marca as oportunidades daquele jogo com a notícia.
def apelido(time_nome):
    return norm(time_nome).split()[-1] if time_nome else ""


def lesoes():
    d = http_json(ESPN + "injuries")
    out = {}
    for t in d.get("injuries", []):
        for i in t.get("injuries", []):
            a = i.get("athlete") or {}
            if a.get("displayName"):
                out[norm(a["displayName"])] = {"nome": a["displayName"], "time": t.get("displayName", ""),
                                               "status": i.get("status", ""), "data": i.get("date", ""),
                                               "coment": i.get("shortComment", "")}
    return out


def checar_lesoes(cfg, estado, refs, agora, pode_enviar):
    """Compara o relatório com o anterior; devolve as notícias novas de jogadores fora em jogos próximos."""
    try:
        atual = lesoes()
    except Exception as ex:  # noqa: BLE001
        log("lesões: erro", str(ex)[:80])
        return
    ant = estado.get("lesoes")
    estado["lesoes"] = {k: v["status"] for k, v in atual.items()}
    noticias = [n for n in estado.get("noticias", []) if agora - n["quando"] < 6 * 3600]
    if ant is None:  # primeira leitura: só guarda a foto
        estado["noticias"] = noticias
        return
    jogos = {}  # apelido do time -> (jogo, início) dos jogos das próximas 12h
    for r in refs:
        h = horas_ate(r["inicio"])
        if h is not None and -0.5 < h < 12:
            for lado in r["jogo"].split(" x "):
                jogos[apelido(lado)] = (r["jogo"], r["inicio"])
    for k, v in atual.items():
        if v["status"].lower() != "out" or ant.get(k, "").lower() == "out":
            continue
        if k not in ant:  # entrou agora no relatório: só conta se a notícia é recente
            d = ts(v["data"])
            if not d or agora - d > 3 * 3600:
                continue
        jg = jogos.get(apelido(v["time"]))
        if not jg:
            continue
        n = {"jogador": v["nome"], "time": v["time"], "jogo": jg[0], "inicio": jg[1], "quando": agora,
             "antes": ant.get(k) or "fora do relatório"}
        noticias.append(n)
        estado["noticia_ate"] = agora + 60 * float(cfg.get("minutos_modo_rapido", 20))
        log(f"LESÃO: {v['nome']} ({v['time']}) agora Out · {jg[0]}")
        if pode_enviar and cfg.get("alertar_lesoes", False):  # padrão: lesão sozinha não vai pro Telegram, só dentro do alerta de odd
            enviar(cfg, f"◆ <b>SHARPEDGE</b> · 🚑 <b>NOTÍCIA: {esc(v['nome'])} FORA</b>\n{esc(v['time'])} · {esc(jg[0])} · {hora(jg[1])}\n"
                        f"Antes: {esc(n['antes'])}\n{esc(v['coment'])[:200]}\n\n"
                        "As props dos colegas devem mudar. O robô está olhando a cada 30 s nos próximos 20 min.")
    estado["noticias"] = noticias


def marcar_noticias(achados, estado, agora):
    for x in achados:
        for n in estado.get("noticias", []):
            if apelido(n["time"]) in {apelido(t) for t in x.get("jogo", "").split(" x ")} and norm(n["jogador"]) != norm(x["jogador"]) and agora - n["quando"] < 3 * 3600:
                x["noticia"] = {"jogador": n["jogador"], "min": int((agora - n["quando"]) / 60)}
                x.setdefault("avisos", []).append(f"notícia: {n['jogador']} fora")
                break


def motivo_fora(x, cfg, cortes=None):
    """Seleção das melhores (pedido do usuário em 18/12/2026). "" = vai para o Telegram; senão, o motivo.
    Critérios tirados do laboratório (366 unders, 17-18/12), medindo o EV contra a odd justa do fechamento:
    força alta +2,8% x força média +0,5%; força alta sem "casa parada" +3,9% x com casa parada +1,1%."""
    fa = cfg.get("filtro_alertas") or {}
    h = horas_ate(x["inicio"])
    if fa.get("lados") and x["lado"] not in fa["lados"]:
        return "lado fora do método"
    if x["f"] < int(cfg.get("alerta_forca_min", 3)):
        return "sinal sem confirmação forte"
    if x["ev"] * 100 < float(fa.get("ev_min_pct", 0)):
        return f"vantagem abaixo de {float(fa['ev_min_pct']):g}%"
    if fa.get("sem_parada") and x.get("parada") and not x.get("noticia"):  # com lesão, a casa atrasada interessa
        return "só atraso da casa"
    if h is not None and not float(fa.get("horas_min", 0)) <= h <= float(fa.get("horas_max", 12)):
        return "fora do horário"
    if float(fa.get("odd_max", 0)) > 0 and x["odd"] > float(fa["odd_max"]):
        return "odd alta demais"
    if x["casa"] in fa.get("casas_fora", []):
        return "casa fora do filtro"
    if fa.get("exigir_movimento") and not (x.get("mov", 0) > 0 or x.get("parada")):
        return "referência não se moveu"
    for k in grupos_do_estudo(x):
        if k in (cortes or {}):
            return f"cortado pelo estudo ({k})"
    return ""


def primeiro_jogo(estado, agora):
    """Horário do primeiro jogo da noite, pela agenda da ESPN (não depende das odds). Guarda por 30 min."""
    s, dia = estado.setdefault("superv", {}), noite(agora)
    if s.get("dia") != dia:
        s.clear()
        s.update(dia=dia, feitos=[], lido=0, t0=None)
    if agora - s["lido"] > 1800:
        s["lido"] = agora
        d = datetime.fromtimestamp(agora - 6 * 3600, BRT).strftime("%Y%m%d")
        ini = [ts(e["date"]) for e in http_json(ESPN + "scoreboard?dates=" + d).get("events", [])]
        s["t0"] = min([i for i in ini if i], default=None)
    return s["t0"]


def momento_supervisor(estado, agora):
    """"3h" ou "1h" quando for a hora de chamar o supervisor (uma vez cada por noite)."""
    t0 = primeiro_jogo(estado, agora)
    h = (t0 - agora) / 3600 if t0 else None
    if h is None:
        return None
    for nome, ate, desde in (("3h", 3.0, 1.5), ("1h", 1.0, 0.1)):
        if desde < h <= ate and nome not in estado["superv"]["feitos"]:
            return nome
    return None


def chamar_supervisor(estado, agora):
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    m = momento_supervisor(estado, agora)
    if not m:
        return
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/supervisor.yml/dispatches",
                                 data=json.dumps({"ref": "main", "inputs": {"momento": m}}).encode(), method="POST",
                                 headers={"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"], "Accept": "application/vnd.github+json", "User-Agent": "odds-bot"})
    urllib.request.urlopen(req, timeout=20).close()
    estado["superv"]["feitos"].append(m)
    log("supervisor chamado:", m)


def ciclo(cfg, estado):
    hoje = datetime.now(BRT).strftime("%Y-%m-%d")
    if estado.get("dia") != hoje:
        estado.update({"dia": hoje, "usado_dia": 0, "usado_jogo": {}, "usado_jogador": {}, "alertados": {}, "alertado_jog": {}, "abertura": {}, "visto": {}, "casa_hist": {}})
    status = {}
    # todas as casas são lidas ao mesmo tempo: a odd errada some em 1 ou 2 minutos, e em fila a leitura levava ~13 s
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(8)
    f_pin = pool.submit(pinnacle)
    f_fd = pool.submit(fanduel) if cfg.get("fanduel", True) else None
    f_casas = {n: pool.submit(LEITORES.get(c.get("leitor", "pendente"), nao_configurada), c)
               for n, c in cfg["casas"].items() if c.get("ativo") and c.get("leitor") != "stakejp"}  # a Stake usa as referências: fica para depois
    pool.shutdown(wait=False)
    try:
        pin = f_pin.result()
        status["pinnacle"] = f"{len(pin)} props"
    except Exception as ex:  # noqa: BLE001
        pin, status["pinnacle"] = [], f"falhou ({ex})"
    log(f"pinnacle: {status['pinnacle']}")
    fd = []
    if f_fd:
        try:
            fd = f_fd.result()
            status["fanduel"] = f"{len(fd)} props"
        except Exception as ex:  # noqa: BLE001
            status["fanduel"] = f"falhou ({str(ex)[:60]})"
        log(f"fanduel: {status['fanduel']}")
    ofertas = {}
    STAKE_CTX["estado"], STAKE_CTX["refs"] = estado, pin + fd
    for nome, c in cfg["casas"].items():
        if not c.get("ativo"):
            continue
        try:
            ofertas[nome] = f_casas[nome].result() if nome in f_casas else LEITORES[c["leitor"]](c)
            status[nome] = f"{len(ofertas[nome])} odds" + (f" · {STAKE_CTX['nota']}" if c.get("leitor") == "stakejp" else "")
        except Exception as ex:  # noqa: BLE001
            status[nome] = f"falhou ({ex})"
        log(f"{nome}: {status[nome]}")
    todos = []
    agora = time.time()
    registrar_refs(estado, pin + fd, agora)
    achados = comparar(pin + fd, ofertas, estado["abertura"], todos, cfg, estado.setdefault("casa_hist", {}), agora, estado)
    # lados com que trabalhamos (config "lados"; hoje só "Menos de" = under): o resto não vira oportunidade
    lados = cfg.get("lados") or []
    if lados:
        achados = [x for x in achados if x["lado"] in lados]
    hs = [horas_ate(p["inicio"]) for p in pin + fd]
    hs = [h for h in hs if h is not None and h > 0]
    estado["prox_jogo_h"] = min(hs) if hs else None
    pj = {}
    try:
        pj = lab_registrar(estado, achados, pin + fd, agora)
        buscar_resultados(estado, agora)
        lab_liquidar(estado, agora)
    except Exception as ex:  # noqa: BLE001
        log("laboratório:", str(ex)[:150])
    visto = estado.setdefault("visto", {})
    ativos = set()
    for x in achados:  # há quanto tempo a odd está desregulada
        k = f"{x['casa']}|{norm(x['jogador'])}|{x['stat']}|{x['lado']}|{x['linha']}"
        ativos.add(k)
        x["desde"] = visto.setdefault(k, agora)
    for k in list(visto):
        if k not in ativos:
            del visto[k]
    pode_enviar = bool(cfg.get("telegram_token")) and "COLE" not in cfg["telegram_token"]
    checar_lesoes(cfg, estado, pin + fd, agora, pode_enviar)
    try:
        relatorio_alertas(cfg, estado, agora, pode_enviar)
    except Exception as ex:  # noqa: BLE001
        log("relatório: erro", str(ex)[:150])
    marcar_noticias(achados, estado, agora)
    for x in achados:
        x["odd_min"] = odd_minima(x, cfg)
        x["fora"] = motivo_fora(x, cfg, estado.get("cortes"))
        x["top"] = not x["fora"]
    tops = {f'{x["casa"]}|{norm(x["jogador"])}|{x["stat"]}|{x["lado"]}|{x["linha"]}|{str(x["inicio"])[:10]}' for x in achados if x["top"]}
    envs = {f'{a["casa"]}|{norm(a["jogador"])}|{a["stat"]}|{a["lado"]}|{a["linha"]}|{str(a["inicio"])[:10]}' for a in estado.get("alertas_info", {}).values()}
    cortadas = {f'{x["casa"]}|{norm(x["jogador"])}|{x["stat"]}|{x["lado"]}|{x["linha"]}|{str(x["inicio"])[:10]}' for x in achados if x["fora"].startswith("cortado")}
    for l in estado.get("lab", []):  # marca no laboratório as selecionadas e as enviadas, para medir se a seleção acerta
        if l["k"] in cortadas:
            l["cort"] = True
        if l["k"] in tops:
            l["top"] = True
        if l["k"] in envs:
            l["env"] = True
    salvar(os.path.join(AQUI, "oportunidades.json"), achados)
    banca = float(cfg["banca"])
    novos = 0
    # Pedido do usuário: alerta NUNCA é bloqueado por limite de banca (dia, jogo ou jogador).
    # A gestão só define o valor sugerido; o total registrado no dia vai no alerta como informação.
    estado["usado_dia"] = apostado_hoje(estado)
    try:
        chamar_supervisor(estado, agora)
    except Exception as ex:  # noqa: BLE001
        log("supervisor: erro ao chamar", str(ex)[:100])
    for pos, x in enumerate(achados, 1):
        chave = f"{x['casa']}|{norm(x['jogador'])}|{x['stat']}|{x['lado']}|{x['linha']}"
        ant = estado["alertados"].get(chave)
        if ant and x["odd"] < ant + 0.03:
            continue  # já avisado e a odd não melhorou
        if not x["top"]:
            continue  # não está entre as melhores: aparece no site, em observação
        kj = f"{norm(x['jogador'])}|{x['inicio'][:10]}"
        ja = estado.setdefault("alertado_jog", {}).get(kj)
        if (cfg.get("filtro_alertas") or {}).get("uma_por_jogador") and ja is not None and x["ev"] < ja + 0.03:
            x["top"], x["fora"] = False, "já tem aposta melhor desse jogador"  # o site mostra só o que vai ao Telegram
            continue  # já foi a melhor aposta desse jogador; outra só se for bem melhor (+3 pontos de vantagem)
        if novos >= int(cfg.get("max_alertas_por_ciclo", 5)):
            break  # as próximas ficam para o ciclo seguinte (sem spam)
        st = stake(x, x["odd"], banca, 0, 0, 0, cfg["casas"].get(x["casa"], {}).get("stake_max")) or 1
        x["stake"] = st
        if not pode_enviar:
            # sem token: só mostra no painel, sem gastar a banca do dia nem marcar como avisado
            log(f"[sem token, não enviado] {x['casa']} {x['jogador']} {x['lado']} {x['linha']} {x['stat']} @{x['odd']} EV {pct(x['ev'])}")
            continue
        aid = format(int(time.time() * 1000) % 10**10, "x") + format(pos, "x")
        estado.setdefault("alertas_info", {})[aid] = {
            "t": time.time(), "jogador": x["jogador"], "stat": x["stat"], "lado": x["lado"], "linha": x["linha"],
            "casa": x["casa"], "odd": x["odd"], "stake": st, "inicio": x["inicio"], "jogo": x["jogo"], "link": x.get("link", ""),
            "ev": x["ev"], "justa": x["justa"], "odd_min": x["odd_min"], "forca": x["f"], "h": round(horas_ate(x["inicio"]) or 0, 1), "antes": ant}
        subiu = f"🔁 <b>A ODD SUBIU</b> desde o alerta anterior: era {br(ant)}, agora {br(x['odd'])}\n" if ant else ""
        if not enviar_alerta(cfg, subiu + mensagem(x, pos, st, banca) + f"\n📒 Hoje: R$ {br(estado['usado_dia'])} em apostas registradas",
                             botoes_alerta(x, aid, st)):
            del estado["alertas_info"][aid]  # não chegou: tenta de novo na próxima rodada, sem parar os outros nem o site
            continue
        estado["alertados"][chave] = x["odd"]
        estado["alertado_jog"][kj] = max(x["ev"], ja or 0)
        novos += 1
    salvar(ESTADO_PATH, estado)
    try:
        painel(status, achados, todos, banca, pode_enviar)
    except Exception as ex:  # noqa: BLE001
        log("painel: erro", ex)
    try:
        atualizar_clv(pin)
    except Exception as ex:  # noqa: BLE001
        log("clv: erro", ex)
    log(f"{len(achados)} oportunidades, {novos} alertas {'enviados' if pode_enviar else 'NÃO enviados (sem token)'}")
    try:
        cruz = cruzar_casas(ofertas)
    except Exception as ex:  # noqa: BLE001
        cruz = []
        log("cruzar: erro", ex)
    if pode_enviar and cfg.get("alertar_surebets", False):  # desligado: o foco é o método EV+
        for r in [r for r in cruz if r["tipo"] == "surebet" and r["ganho"] >= 0.015][:2]:
            ch = f"sure|{norm(r['jogador'])}|{r['stat']}|{r['mais']['casa']}|{r['menos']['casa']}|{r['meio'][0]}"
            if ch in estado["alertados"]:
                continue
            tot = max(10, math.floor(float(cfg["banca"]) * 0.02))
            enviar(cfg, f"<b>💎 SUREBET +{pct(r['ganho'])}</b>\n<b>{esc(r['jogador'])}</b> · {r['stat']} {br(r['meio'][0], 1)}\n"
                        f"Mais de @{br(r['mais']['odd'])} na {esc(r['mais']['casa'])}: R$ {br(tot * r['frac_mais'])}\n"
                        f"Menos de @{br(r['menos']['odd'])} na {esc(r['menos']['casa'])}: R$ {br(tot * (1 - r['frac_mais']))}\n"
                        "Lucro garantido se as duas entrarem. Aposte primeiro na casa que muda mais rápido.")
            estado["alertados"][ch] = 1
        salvar(ESTADO_PATH, estado)
    try:
        est_ = estudo(estado.get("lab", []), agora, estado.get("cortes"))
    except Exception as ex:  # noqa: BLE001
        est_ = None
        log("estudo: erro", str(ex)[:150])
    try:
        cuidar_apostas(estado, todos, pj, agora)
    except Exception as ex:  # noqa: BLE001
        log("caderneta: erro ao atualizar", str(ex)[:120])
    dados = {"atualizado": time.time(), "estudo": est_, "apagadas": estado.get("apostas_apagadas", []), "contas": estado.get("contas"), "status": status, "oportunidades": achados, "cruzadas": cruz,
             "cobertura": cobertura(todos),
             "perto": sorted([t for t in todos if t["ev"] < t["ev_min"]], key=lambda t: t["ev"], reverse=True)[:40],
             "pinnacle": pin, "tg": pode_enviar, "banca_robo": banca, "gestao": GESTAO, "lados": cfg.get("lados") or [], "forca_min": int(cfg.get("alerta_forca_min", 3)),
             "bot": nome_do_bot(cfg, estado), "prefs": estado.get("prefs"),
             "lab": estado.get("lab", []), "apostas_tg": estado.get("apostas_tg", []),
             "enviados": sorted(({"id": k, **v} for k, v in estado.get("alertas_info", {}).items() if time.time() - v["t"] < 36 * 3600),
                                key=lambda v: -v["t"]),
             # odd atual de cada casa em cada linha: o site compara com a odd que você pegou
             "atuais": [{"j": norm(t["jogador"]), "s": t["stat"], "l": t["linha"], "d": "o" if t["lado"] == "Mais de" else "u",
                         "c": t["casa"], "o": round(t["odd"], 3)} for t in todos],
             "refs": [{"j": k[0], "s": k[1], "l": k[2], "p": round(v, 4)} for k, v in pj.items()],
             "resultados": [{"inicio": g["inicio"], "times": g["times"], "j": g["j"]} for g in estado.get("jogos", {}).values()]}
    try:
        publicar_github(cfg, dados)
    except Exception as ex:  # noqa: BLE001
        log("github: não publicou", str(ex)[:200])
    return dados


# ---------------------------------------------------------------- laboratório (apostas de papel) + resultados ESPN
# Cada linha que passa na peneira vira uma "aposta de papel" de 1 unidade, mesmo que você não aposte.
# Depois do jogo o resultado vem do box score da ESPN. Assim dá para medir se o método se paga e em que condições.
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
STAT_ESPN = {"Pontos": ("points",), "Rebotes": ("rebounds",), "Assistências": ("assists",), "Cestas de 3": ("threes",),
             "Pts+Reb+Ast": ("points", "rebounds", "assists"), "Pts+Reb": ("points", "rebounds"),
             "Pts+Ast": ("points", "assists"), "Reb+Ast": ("rebounds", "assists")}


def ts(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        return None


def justas_atuais(refs):
    """Chance do 'Mais de' por (jogador, stat, linha): média das fontes (Pinnacle/FanDuel), sem margem."""
    acc = {}
    for r in refs:
        if r.get("over", 0) > 1 and r.get("under", 0) > 1:
            acc.setdefault((norm(r["jogador"]), r["stat"], float(r["linha"])), []).append(devig(r["over"], r["under"]))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def fechamento(linhas, linha):
    """(chance do 'Mais de', estimada?) na linha da casa. Se a referência mudou de linha, converte a mais próxima:
    antes o fechamento se perdia justo quando o mercado mais se mexia, e o estudo ficava torto."""
    perto = [(abs(li - linha), li, p) for li, p in linhas or [] if abs(li - linha) <= 3]
    if not perto:
        return None, False
    d, li, p = min(perto)
    p = p if d == 0 else shift(p, li, linha)
    return (p, d > 0) if 0.01 < p < 0.99 else (None, False)


def lab_registrar(estado, achados, refs, agora):
    lab = estado.setdefault("lab", [])
    idx = {l["k"]: l for l in lab}
    for x in achados:
        t0 = ts(x["inicio"])
        if t0 is None or t0 <= agora:
            continue
        k = f'{x["casa"]}|{norm(x["jogador"])}|{x["stat"]}|{x["lado"]}|{x["linha"]}|{str(x["inicio"])[:10]}'
        if k in idx:
            idx[k]["odd_max"] = max(idx[k].get("odd_max", 0), x["odd"])
            continue
        l = {"k": k, "casa": x["casa"], "jogador": x["jogador"], "stat": x["stat"], "lado": x["lado"], "linha": x["linha"],
             "odd": x["odd"], "odd_max": x["odd"], "justa": round(x["justa"], 3), "ev": round(x["ev"], 4), "f": x["f"],
             "parada": bool(x.get("parada")), "inicio": x["inicio"], "jogo": x["jogo"], "visto": int(agora),
             "h": round((t0 - agora) / 3600, 2), "res": "pendente"}
        lab.append(l)
        idx[k] = l
    pj = justas_atuais(refs)
    por_jog = {}
    for (j, s, li), p in pj.items():
        por_jog.setdefault((j, s), []).append((li, p))
    for l in lab:  # odd justa no fechamento (CLV): o último valor antes do jogo começar
        t0 = ts(l["inicio"])
        if l["res"] == "pendente" and t0 and t0 > agora:
            p, est = fechamento(por_jog.get((norm(l["jogador"]), l["stat"])), float(l["linha"]))
            if p:
                l["justa_fech"] = round(1 / (p if l["lado"] == "Mais de" else 1 - p), 3)
                l["fech_t"], l["fech_est"] = int(agora), est
    estado["lab"] = [l for l in lab if (ts(l["inicio"]) or agora) > agora - 45 * 86400]
    return pj


def buscar_resultados(estado, agora):
    """Box score dos jogos terminados (ESPN), no máximo a cada 5 min."""
    jogos = estado.setdefault("jogos", {})
    if agora - estado.get("res_checado", 0) < 300:
        return
    estado["res_checado"] = agora
    datas = {time.strftime("%Y%m%d", time.gmtime(agora - 5 * 3600 - d * 86400)) for d in (0, 1)}
    for l in estado.get("lab", []) + list(estado.get("alertas_info", {}).values()) + [a for a in estado.get("apostas_tg", []) if agora - (ts(a.get("inicio")) or 0) < 9 * 86400]:
        t0 = ts(l.get("inicio"))
        if l.get("res", "pendente") == "pendente" and t0 and agora - t0 > 2.5 * 3600:
            datas.add(time.strftime("%Y%m%d", time.gmtime(t0 - 5 * 3600)))
    for d in sorted(datas)[-4:]:
        try:
            evs = http_json(ESPN + "scoreboard?dates=" + d).get("events", [])
        except Exception as ex:  # noqa: BLE001
            log("espn:", d, str(ex)[:80])
            continue
        for e in evs:
            if e["id"] in jogos or not e.get("status", {}).get("type", {}).get("completed"):
                continue
            try:
                sm = http_json(ESPN + "summary?event=" + e["id"])
            except Exception:  # noqa: BLE001
                continue
            js = {}
            for time_ in sm.get("boxscore", {}).get("players", []):
                for bloco in time_.get("statistics", [])[:1]:
                    ks = bloco.get("keys", [])
                    pos = {k: i for i, k in enumerate(ks)}
                    for a in bloco.get("athletes", []):
                        st = a.get("stats") or []
                        def v(chave):
                            i = pos.get(chave)
                            try:
                                return int(str(st[i]).split("-")[0]) if i is not None and i < len(st) else 0
                            except ValueError:
                                return 0
                        jogou = bool(st) and not a.get("didNotPlay") and v("minutes") > 0
                        js[norm(a["athlete"]["displayName"])] = {
                            "points": v("points"), "rebounds": v("rebounds"), "assists": v("assists"),
                            "threes": v("threePointFieldGoalsMade-threePointFieldGoalsAttempted"), "jogou": jogou}
            times = [c["team"]["displayName"] for c in e["competitions"][0]["competitors"]]
            jogos[e["id"]] = {"inicio": e["date"], "times": times, "j": js}
            log(f"espn: resultado de {' x '.join(times)} ({len(js)} jogadores)")
    for gid in [g for g, v in jogos.items() if (ts(v["inicio"]) or agora) < agora - 10 * 86400]:
        del jogos[gid]


def achar_jogador(jogos, inicio, jogador):
    t0, n = ts(inicio), norm(jogador)
    for g in jogos.values():
        tg_ = ts(g["inicio"])
        if t0 and tg_ and abs(tg_ - t0) < 4 * 3600 and n in g["j"]:
            return g["j"][n]
    return None


def fora_da_lista(jogos, inicio, jogador, jogo):
    """True se o jogo já acabou e o jogador nem aparece na súmula (não foi relacionado: a casa anula a aposta).
    Se houver alguém de nome parecido na súmula, devolve False: pode ser só grafia diferente."""
    t0, n = ts(inicio), norm(jogador)
    times = {apelido(x) for x in str(jogo or "").split(" x ")}
    for g in jogos.values():
        tg_ = ts(g["inicio"])
        if t0 and tg_ and abs(tg_ - t0) < 4 * 3600 and times & {apelido(x) for x in g["times"]} and g["j"]:
            return n not in g["j"] and not any(k[-5:] == n[-5:] and k[:1] == n[:1] for k in g["j"])
    return False


def resultado_de(estado, a):
    """(resultado, valor) de uma aposta, ou None se ainda não dá para saber."""
    jogos = estado.get("jogos", {})
    js = achar_jogador(jogos, a["inicio"], a["jogador"])
    if js:
        return liquidar(a, js)
    return ("anulada", None) if fora_da_lista(jogos, a["inicio"], a["jogador"], a.get("jogo")) else None


def liquidar(aposta, js):
    """Devolve (resultado, valor) de uma aposta Mais/Menos com o box score do jogador."""
    if not js["jogou"]:
        return "anulada", None
    v = sum(js[c] for c in STAT_ESPN.get(aposta["stat"], ("points",)))
    if v == aposta["linha"]:
        return "devolvida", v
    ganhou = v > aposta["linha"] if aposta["lado"] == "Mais de" else v < aposta["linha"]
    return ("ganhou" if ganhou else "perdeu"), v


def noite(t0):
    return datetime.fromtimestamp(t0 - 6 * 3600, BRT).strftime("%d/%m")  # a noite da NBA (jogos até a madrugada)


def na_selecao(l):
    """A linha passa no critério atual de "melhores"? (vale também para as linhas antigas do laboratório)"""
    return bool(l.get("top")) or (not l.get("cort") and l["lado"] == "Menos de" and l["f"] == 3 and l["ev"] >= 0.05 and not l.get("parada"))


def unicas(linhas, por_jogador=False):
    """Mesma aposta em várias casas conta uma vez (a de maior vantagem); por_jogador: só a melhor de cada jogador na noite."""
    v = {}
    for l in sorted(linhas, key=lambda l: -l["ev"]):
        v.setdefault((noite(ts(l["inicio"]) or 0), norm(l["jogador"])) + (() if por_jogador else (l["stat"], l["linha"], l["lado"])), l)
    return list(v.values())


GRUPO_UNICO = 1797670800  # 19/12/2026 06:00


def nossas(lab):
    """O grupo único (pedido do usuário em 19/12/2026): o que passou no filtro = foi ao Telegram = aparece no site.
    Antes de 19/12 o filtro era outro e um limite segurou alertas: nesses dias vale o filtro atual aplicado para trás."""
    lab = [l for l in lab if l["lado"] == "Menos de"]
    novo = lambda l: (ts(l["inicio"]) or 0) >= GRUPO_UNICO
    return [l for l in lab if novo(l) and l.get("env")] + unicas([l for l in lab if not novo(l) and na_selecao(l)], True)


# ---------------------------------------------------------------- estudo do método (roda depois de cada noite)
# Pedido do usuário em 19/12/2026: aprender com as análises e tirar o que dá errado, sem confundir azar com erro.
# Quem decide é a odd de FECHAMENTO, não o placar: green/red de poucas apostas é quase só sorte, e o fechamento mostra
# com muito menos apostas se a odd pega era boa. Apostas do mesmo jogo andam juntas, então a incerteza é medida por jogo.
EST_N, EST_NOITES, EST_Z = 50, 5, 2.6  # mínimo para dar veredito; 2.6 = 99% (são vários grupos olhados toda noite)


def grupos_do_estudo(l):
    o = l["odd"]
    return ["Mercado: " + l["stat"], "Casa: " + l["casa"],
            "Odd: " + ("abaixo de 1,80" if o < 1.8 else "de 1,80 a 1,99" if o < 2 else "2,00 ou mais")]


def medir(ls):
    """Vantagem contra o fechamento (clv), com margem de erro por jogo, e quanto do placar foi sorte."""
    por_jogo, sorte, lucro, esperado, var, w = {}, 0.0, 0.0, 0.0, 0.0, 0
    for l in ls:
        p = 1 / l["justa_fech"]
        por_jogo.setdefault((noite(ts(l["inicio"])), l["jogo"]), []).append(l["odd"] * p - 1)
        if l["res"] in ("ganhou", "perdeu"):
            g = l["res"] == "ganhou"
            w += g
            lucro += l["odd"] - 1 if g else -1
            esperado += l["odd"] * p - 1
            var += l["odd"] ** 2 * p * (1 - p)
    n = len(ls)
    if not n:
        return {"n": 0, "noites": 0, "jogos": 0, "clv": None, "erro": None, "w": 0, "fechadas": 0, "lucro": 0, "esperado": 0, "dp": 0, "veredito": "juntando"}
    m = sum(map(sum, por_jogo.values())) / n
    k = len(por_jogo)
    ep = math.sqrt(k / (k - 1) * sum(sum(x - m for x in v) ** 2 for v in por_jogo.values())) / n if k > 1 else None
    noites = len({d for d, _ in por_jogo})
    ver = "juntando"
    if n >= EST_N and noites >= EST_NOITES and ep is not None:
        ver = "funciona" if m - EST_Z * ep > 0 else "nao" if m + EST_Z * ep < 0 else "incerto"
    return {"n": n, "noites": noites, "jogos": k, "clv": round(m, 4), "erro": None if ep is None else round(EST_Z * ep, 4), "w": w,
            "fechadas": sum(l["res"] in ("ganhou", "perdeu") for l in ls), "lucro": round(lucro, 2), "esperado": round(esperado, 2),
            "dp": round(math.sqrt(var), 2), "veredito": ver}


def base_estudo(lab, agora):
    """Só fechamento de verdade (medido na última hora antes do jogo), só under, jogo já começado."""
    return [l for l in lab if l["lado"] == "Menos de" and l.get("justa_fech") and l["res"] != "anulada"
            and (ts(l["inicio"]) or agora) < agora and (ts(l["inicio"]) - l.get("fech_t", 0)) < 3600]


def estudo(lab, agora, cortes=None):
    b = base_estudo(lab, agora)
    forte = unicas([l for l in b if l["f"] == 3])
    geral = {"Nossas apostas": medir(nossas(b))}
    gr = {}
    for l in forte:  # bastidor: mede também os sinais fortes que não foram enviados, para aprender mais rápido e poder voltar atrás
        for k in grupos_do_estudo(l):
            gr.setdefault(k, []).append(l)
    return {"geral": geral, "grupos": {k: medir(v) for k, v in sorted(gr.items())}, "cortes": cortes or {},
            "minimo": {"n": EST_N, "noites": EST_NOITES}}


def revisar_cortes(est, cortes, dia):
    """(cortes novos, avisos). No máximo um corte por noite, e o grupo volta sozinho quando deixa de dar prejuízo."""
    novo, avisos = dict(cortes), []
    for k in list(novo):
        g = est["grupos"].get(k)
        if g and g["clv"] is not None and g["clv"] > 0:
            del novo[k]
            avisos.append(f"🔄 Voltou aos alertas: <b>{esc(k)}</b> (a vantagem ficou positiva de novo).")
    ruins = sorted((g["clv"], k) for k, g in est["grupos"].items() if g["veredito"] == "nao" and k not in novo)
    if ruins:
        c, k = ruins[0]
        novo[k] = {"desde": dia, "clv": c, "n": est["grupos"][k]["n"]}
        avisos.append(f"✂️ Saiu dos alertas: <b>{esc(k)}</b>. Em {est['grupos'][k]['n']} sinais medidos a odd foi {br(-c * 100, 1)}% pior que a justa, e já não dá para culpar o azar.")
    return novo, avisos


def texto_estudo(lab, est, avisos):
    """Trecho do relatório: a noite foi sorte ou método, e o que mudou."""
    out = ["<b>🔬 Estudo do método</b>"]
    if lab["fechadas"]:
        dif = lab["lucro"] - lab["esperado"]
        s = lambda v: f"{'+' if v >= 0 else '−'}{br(abs(v), 1)}u"
        nome = "dentro do normal" if abs(dif) <= lab["dp"] else "sorte" if dif > 0 else "azar"
        out.append(f"Na noite: {s(lab['lucro'])}, e pelas odds de fechamento o esperado era {s(lab['esperado'])}. Diferença de {s(dif)}: {nome}.")
    g = est["geral"]["Nossas apostas"]
    if g["veredito"] == "juntando":
        out.append(f"Acumulado: {g['n']} de {EST_N} apostas e {g['noites']} de {EST_NOITES} noites para o primeiro veredito.")
    else:
        out.append(f"Acumulado ({g['n']} apostas): odd {pct(g['clv'])} contra a justa do fechamento. " +
                   {"funciona": "O método tem vantagem.", "nao": "⚠️ O método NÃO está tendo vantagem: hora de rever tudo.", "incerto": "Ainda não dá para separar de sorte."}[g["veredito"]])
    return out + (avisos or ["Nenhuma mudança nos alertas hoje."])


# Meta aprovada pelo usuário em 23/12/2026 para reavaliar a unidade. Só avisa: a unidade nunca muda sozinha.
META = {"n": 100, "noites": 12, "clv": 0.03, "suas": 50}


def texto_meta(g, apostas, agora):
    """Linha do relatório com o progresso até a hora de reavaliar a unidade."""
    suas = [a["odd"] / a["fech"] - 1 for a in apostas if a["lado"] == "Menos de" and (a.get("fech") or 0) > 1
            and a.get("res") != "anulada" and (ts(a.get("inicio")) or agora) < agora]
    media = sum(suas) / len(suas) if suas else None
    piso = g["clv"] - g["erro"] if g["clv"] is not None and g["erro"] is not None else None  # vantagem já descontada a margem de erro
    ok = [g["n"] >= META["n"], g["noites"] >= META["noites"], piso is not None and piso >= META["clv"], len(suas) >= META["suas"] and media > 0]
    partes = [f"{g['n']}/{META['n']} apostas", f"{g['noites']}/{META['noites']} noites",
              f"vantagem de pelo menos {pct(piso) if piso is not None else '—'} (precisa de {pct(META['clv'])})",
              f"suas apostas {len(suas)}/{META['suas']}" + (f", {pct(media)} contra o fechamento" if suas else "")]
    lista = " · ".join(("✔️ " if o else "") + x for o, x in zip(ok, partes))
    if all(ok):
        return f"🎯 <b>META ATINGIDA: hora de reavaliar a unidade.</b> {lista}. Confira se as casas aceitam o valor maior. Nada muda sozinho."
    return f"🎯 Meta para reavaliar a unidade: {lista}."


def relatorio_alertas(cfg, estado, agora, pode_enviar):
    """Depois que todos os jogos de uma noite terminam, manda no Telegram o resultado de cada alerta enviado."""
    info, feitos = estado.get("alertas_info", {}), estado.setdefault("relatorios", {})
    regs = {a["id"] for a in estado.get("apostas_tg", [])}
    por_dia = {}
    for aid, a in info.items():
        t0 = ts(a.get("inicio"))
        if not t0:
            continue
        if a.get("res", "pendente") == "pendente" and agora - t0 > 2.5 * 3600:
            r = resultado_de(estado, a)
            if r:
                a["res"], a["valor"] = r
            elif agora - t0 > 30 * 3600:
                a["res"] = "sem dados"
        dia = noite(t0)
        por_dia.setdefault(dia, []).append((aid, a))
    for l in estado.get("lab", []):  # noite sem nenhum alerta também tem relatório
        if l["lado"] == "Menos de" and ts(l["inicio"]):
            por_dia.setdefault(noite(ts(l["inicio"])), [])
    un = float(cfg.get("banca", 100)) * GESTAO["unidade"]
    for dia, lst in sorted(por_dia.items()):
        da_noite = [x for x in estado.get("lab", []) if noite(ts(x["inicio"]) or 0) == dia]
        todos_ = da_noite + [a for _, a in lst]
        ult = max(ts(x["inicio"]) for x in todos_)
        if dia in feitos or agora - ult > 40 * 3600:
            continue
        falta = any(x.get("res", "pendente") == "pendente" for x in todos_)
        if agora - ult < 2 * 3600 or (falta and agora - ult < 5 * 3600):
            continue  # espera os jogos acabarem, mas um jogador sem dados não segura o relatório
        lst.sort(key=lambda p: p[1].get("t", 0))
        linhas, lucro, apostado, cont = [f"◆ <b>SHARPEDGE</b> · 📊 <b>RELATÓRIO DOS ALERTAS · {dia}</b>", ""], 0.0, 0.0, {}
        for aid, a in lst:
            r, st = a.get("res", "pendente"), float(a.get("stake", 0))
            l_ = st * (a["odd"] - 1) if r == "ganhou" else -st if r == "perdeu" else 0.0
            if r in ("ganhou", "perdeu"):
                lucro, apostado = lucro + l_, apostado + st
            cont[r] = cont.get(r, 0) + 1
            ic = {"ganhou": "✅", "perdeu": "❌"}.get(r, "➖")
            fez = f"fez {a['valor']}" if a.get("valor") is not None else {"anulada": "não jogou", "sem dados": "sem resultado", "pendente": "sem resultado ainda"}.get(r, r)
            linhas.append(f"{ic} <b>{esc(a['jogador'])}</b> {a['lado']} {br(a['linha'], 1)} {a['stat']} @{br(a['odd'])} {esc(a['casa'])}"
                          f" · {fez} · {'+' if l_ > 0 else ''}{br(l_ / un, 2)}u{' 📝' if 'tg' + aid in regs else ''}")
        roi = lucro / apostado if apostado else 0
        est_, cortes, txt_est = None, estado.get("cortes", {}), []
        try:
            est_ = estudo(estado.get("lab", []), agora)
            cortes, av = revisar_cortes(est_, cortes, dia)
            txt_est = texto_estudo(medir(nossas(base_estudo(da_noite, agora))), est_, av)
            txt_est += [texto_meta(est_["geral"]["Nossas apostas"], estado.get("apostas_tg", []), agora), ""]
        except Exception as ex:  # noqa: BLE001 - o estudo nunca pode segurar o relatório
            log("estudo: erro", str(ex)[:150])
        linhas += ["", f"<b>{len(lst)} alerta(s)</b>: {cont.get('ganhou', 0)} ✅ · {cont.get('perdeu', 0)} ❌"
                       + (f" · {len(lst) - cont.get('ganhou', 0) - cont.get('perdeu', 0)} ➖" if len(lst) > cont.get('ganhou', 0) + cont.get('perdeu', 0) else ""),
                   f"Apostando o indicado: <b>{'+' if lucro >= 0 else '−'}R$ {br(abs(lucro))} ({'+' if lucro >= 0 else '−'}{br(abs(lucro) / un, 2)}u)</b> · ROI {pct(roi)}",
                   "📝 = você registrou pelo botão. ➖ = anulada (jogador não jogou) ou devolvida.",
                   ""] + txt_est + ["O acumulado está na aba Análise do site. Um dia sozinho não prova nada."]
        log(f"relatório {dia}: {len(lst)} alertas, lucro {lucro:.2f}")
        if pode_enviar:
            corpo = linhas
            while len("\n".join(corpo)) > 3900 and len(lst) > 0:  # o Telegram aceita até 4096 letras: corta apostas, nunca o resumo
                i = next((k for k in range(len(corpo) - 1, 1, -1) if corpo[k][:1] in "✅❌➖" and "</b> M" in corpo[k]), None)
                if i is None:
                    break
                corpo = corpo[:i] + corpo[i + 1:]
            enviar(cfg, "\n".join(corpo))  # se o Telegram falhar, tenta de novo na próxima rodada
        feitos[dia] = agora
        estado["cortes"] = cortes
    for d in sorted(feitos)[:-15]:
        del feitos[d]


def lab_liquidar(estado, agora):
    for l in estado.get("lab", []):
        t0 = ts(l["inicio"])
        if l["res"] != "pendente" or not t0 or agora - t0 < 2.5 * 3600:
            continue
        r = resultado_de(estado, l)
        if r is None:
            if agora - t0 > 36 * 3600:
                l["res"] = "sem dados"  # nome diferente na ESPN ou jogo adiado
            continue
        l["res"], l["valor"] = r
        l["lucro"] = round(l["odd"] - 1, 3) if l["res"] == "ganhou" else -1 if l["res"] == "perdeu" else 0


# ---------------------------------------------------------------- site no GitHub Pages
def alertas_recentes(dados):
    """Arquivo pequeno que o site aberto consulta a cada 20 s para avisar na hora (o dados.json é grande demais para isso)."""
    agora = time.time()
    odd = {(a["c"], a["j"], a["s"], a["d"], a["l"]): a["o"] for a in dados.get("atuais", [])}
    campos = ("id", "t", "jogador", "stat", "lado", "linha", "casa", "odd", "odd_min", "ev", "justa", "inicio", "jogo", "link", "antes")
    return {"atualizado": dados.get("atualizado"), "alertas": [
        {**{k: v.get(k) for k in campos},
         "agora": odd.get((v["casa"], norm(v["jogador"]), v["stat"], "o" if v["lado"] == "Mais de" else "u", v["linha"]))}
        for v in dados.get("enviados", []) if agora - v["t"] < 3600]}


def publicar_github(cfg, dados):
    """Manda o dados.json para o branch 'dados' do repositório do site (config: github.repo).
    O site no GitHub Pages lê esse arquivo. Sempre um commit só (amend + force), para o repositório não crescer.
    Só os dados das odds vão para lá: token, config e apostas nunca saem do PC."""
    import subprocess
    gh = cfg.get("github") or {}
    repo = gh.get("repo")
    if not repo or (not os.environ.get("GITHUB_ACTIONS") and not gh.get("publicar_pelo_pc", True)):
        return
    pasta = os.path.join(AQUI, ".publicar_dados")
    def git(*a):
        r = subprocess.run(["git", *a], cwd=pasta, capture_output=True, text=True, timeout=90)
        if r.returncode:
            raise RuntimeError(f"git {a[0]}: {(r.stderr or r.stdout).strip()}")
        return r
    if not os.path.isdir(os.path.join(pasta, ".git")):
        os.makedirs(pasta, exist_ok=True)
        git("init", "-q")
        git("checkout", "-q", "-b", "dados")
        tok = os.environ.get("GITHUB_TOKEN")
        git("remote", "add", "origin", f"https://x-access-token:{tok}@github.com/{repo}.git" if tok else f"https://github.com/{repo}.git")
        git("config", "user.name", "odds-bot")
        git("config", "user.email", "odds-bot@users.noreply.github.com")
    # apostas, banca e caderneta só saem criptografadas; no PC (sem a senha) elas não vão
    dados, estado_pub = cofre.preparar(dados, carregar(ESTADO_PATH, {}), cfg.get("telegram_token", ""), bool(os.environ.get("GITHUB_ACTIONS")))
    salvar(os.path.join(pasta, "dados.json"), dados)
    salvar(os.path.join(pasta, "alertas.json"), alertas_recentes(dados))
    git("add", "dados.json", "alertas.json")
    if os.environ.get("GITHUB_ACTIONS"):
        # no GitHub cada execução começa do zero: o estado (alertas já enviados, odds de abertura) viaja junto
        # o arquivo é público: o número do chat do Telegram não vai junto (ele vem dos segredos do GitHub)
        salvar(os.path.join(pasta, "estado.json"), estado_pub)
        git("add", "estado.json")
    tem_commit = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], cwd=pasta, capture_output=True).returncode == 0
    git("commit", "-q", "--allow-empty", "-m", "dados", *(["--amend"] if tem_commit else []))
    git("push", "-q", "--force", "origin", "dados")
    log(f"github: odds publicadas no site")


# ---------------------------------------------------------------- apostas registradas + CLV automático
APOSTAS_PATH = os.path.join(AQUI, "apostas.json")
import threading
TRAVA_APOSTAS = threading.Lock()  # o servidor do site também mexe no apostas.json


def atualizar_clv(pin):
    """Para cada aposta pendente, guarda a odd justa atual da Pinnacle no mesmo lado/linha.
    Quando o jogo começa a Pinnacle tira a prop do ar, e o último valor guardado vira a 'justa no fechamento'."""
    if not pin:
        return
    with TRAVA_APOSTAS:
        _atualizar_clv(pin)


def _atualizar_clv(pin):
    apostas = carregar(APOSTAS_PATH, [])
    if not apostas:
        return
    idx = {(norm(p["jogador"]), p["stat"], p["linha"]): p for p in pin}
    mudou = False
    for a in apostas:
        if a.get("res") != "pendente" or a.get("fech_manual"):
            continue
        p = idx.get((norm(a.get("jogador", "")), a.get("stat"), a.get("linha")))
        if not p:
            continue
        over = a.get("lado") == "Mais de"
        x, y = (p["over"], p["under"]) if over else (p["under"], p["over"])
        justa = round(1 / devig(x, y), 3)
        if a.get("fech") != justa:
            a["fech"], a["fech_em"] = justa, time.time()
            mudou = True
    if mudou:
        salvar(APOSTAS_PATH, apostas)


# ---------------------------------------------------------------- painel (site local)
def painel(status, achados, todos, banca, pode_enviar):
    """Gera painel.html na pasta do bot. Abra no navegador; ele se atualiza sozinho a cada 60 s."""
    agora = datetime.now(BRT).strftime("%d/%m %H:%M:%S")
    def linha_op(x, destaque):
        cls = "f%d" % x["f"]
        return (f'<tr class="{"op" if destaque else ""}"><td>{esc(x["casa"])}</td><td><b>{esc(x["jogador"])}</b>'
                f'<div class=sub>{esc(x["jogo"])} · {hora(x["inicio"])}</div></td>'
                f'<td>{x["lado"]} {br(x["linha"], 1)} {esc(x["stat"])}</td><td class=n><b>{br(x["odd"])}</b></td>'
                f'<td class=n>{br(x["justa"])}</td><td class="n {"pos" if x["ev"] > 0 else "neg"}">{pct(x["ev"])}</td>'
                f'<td><span class="tag {cls}">{FORCA[x["f"]].split(" ", 1)[1]}</span>'
                + (" ⚠️ linha estimada" if x["estim"] else "") + (" 📉 pinnacle mexeu" if x["mov"] > 0 else "")
                + (f' · stake R$ {br(x["stake"])}' if x.get("stake") else "")
                + (f' · <a href="{esc(x["link"])}" target=_blank>abrir</a>' if str(x.get("link", "")).startswith("https://") else "")
                + "</td></tr>")
    cab = "<tr><th>Casa</th><th>Jogador / jogo</th><th>Aposta</th><th>Odd</th><th>Justa</th><th>EV</th><th></th></tr>"
    perto = sorted([t for t in todos if t["ev"] < t["ev_min"]], key=lambda t: t["ev"], reverse=True)[:40]
    st = "".join(f'<div class="card"><div class=k>{esc(k)}</div><div class="v {"neg" if "falhou" in v else ""}">{esc(v)}</div></div>'
                 for k, v in status.items())
    html = f"""<!DOCTYPE html><html lang=pt-BR><head><meta charset=utf-8><meta http-equiv=refresh content=60>
<title>SharpEdge · painel</title><style>
body{{font-family:system-ui,Segoe UI,sans-serif;background:#0f1419;color:#e6e6e6;margin:0;padding:24px;max-width:1200px;margin:auto}}
h1{{font-size:22px;margin:0 0 4px}} h2{{font-size:16px;margin:28px 0 8px;color:#9fb3c8}} .sub{{color:#8a96a3;font-size:12px}}
.cards{{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}} .card{{background:#17202a;border:1px solid #263241;border-radius:8px;padding:10px 14px;min-width:120px}}
.k{{color:#8a96a3;font-size:12px}} .v{{font-size:17px;font-weight:600}} table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{text-align:left;padding:8px;border-bottom:1px solid #222c38;vertical-align:top}} th{{color:#8a96a3;font-weight:500}} td.n{{text-align:right;font-variant-numeric:tabular-nums}}
tr.op{{background:#13261b}} .pos{{color:#4ade80}} .neg{{color:#f87171}} .tag{{padding:2px 8px;border-radius:10px;font-size:12px}}
.f3{{background:#14532d}} .f2{{background:#713f12}} .f1{{background:#7f1d1d}} a{{color:#60a5fa}} .vazio{{color:#8a96a3;padding:12px 0}}
.aviso{{background:#3b2f0b;border:1px solid #6b5412;padding:10px 14px;border-radius:8px;margin-top:14px}}
</style></head><body>
<h1>SharpEdge · NBA</h1><div class=sub>Última checagem: {agora} (a página se atualiza sozinha a cada 60 s)</div>
{'' if pode_enviar else '<div class=aviso>Sem token do Telegram no config.json: as oportunidades aparecem aqui, mas não são enviadas.</div>'}
<div class=cards>{st}</div>
<h2>Oportunidades (EV acima do mínimo) · {len(achados)}</h2>
{"<table>" + cab + "".join(linha_op(x, True) for x in achados) + "</table>" if achados else '<div class=vazio>Nenhuma agora. As props da NBA saem algumas horas antes dos jogos.</div>'}
<h2>Mais perto de dar valor · {len(perto)} de {len(todos)} comparações</h2>
{"<table>" + cab + "".join(linha_op(x, False) for x in perto) + "</table>" if perto else '<div class=vazio>Nenhuma comparação possível agora (Pinnacle e casas precisam ter a mesma prop aberta).</div>'}
</body></html>"""
    with open(os.path.join(AQUI, "painel.html"), "w", encoding="utf-8") as f:
        f.write(html)


def testar_fornecedor(cfg):
    """python bot.py --testar-fornecedor  (com ODDSPAPI_KEY definido): mostra o plano e o que vem da Stake."""
    chave = os.environ.get("ODDSPAPI_KEY")
    if not chave:
        sys.exit("Defina ODDSPAPI_KEY antes (a chave do OddsPapi).")
    est = {}
    of = oddspapi_stake({**cfg["casas"]["stake.jp"], "intervalo_fornecedor_min": 0.001}, est, chave)
    op = est["oddspapi"]
    print("plano:", op["conta"], "| NBA tournamentId:", op["nba_id"], "| mercados de props no catálogo:", len(op["catalogo"]))
    print(f"Stake: {len(of)} props de jogador em {op.get('jogos_lidos')} jogos")
    for o in of[:15]:
        print(" ", o["jogador"], o["stat"], o["lado"], o["linha"], o["odd"], o.get("odd_em"))


def teste(cfg):
    onde = "pela nuvem (GitHub), sem usar o seu computador" if os.environ.get("GITHUB_ACTIONS") else "por este computador"
    enviar(cfg, f"◆ <b>SHARPEDGE</b> · ✅ <b>TESTE DE CONEXÃO</b>\nEsta mensagem foi enviada {onde}.\nOs alertas de odds chegam nesta mesma conversa.")
    log("mensagem de teste aceita pelo Telegram")


def diagnostico(cfg):
    pasta = os.path.join(AQUI, "diag")
    os.makedirs(pasta, exist_ok=True)
    for nome, c in cfg["casas"].items():
        for i, url in enumerate(c.get("diag_urls", [])):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=25) as r:
                    corpo = r.read()
                    st = r.status
            except Exception as ex:  # noqa: BLE001
                corpo, st = str(ex).encode(), "erro"
            with open(os.path.join(pasta, f"{nome}_{i}.txt"), "wb") as f:
                f.write(corpo)
            log(f"{nome} [{i}] {st} {len(corpo)} bytes")


def avisar_senha(cfg, txt, sem_token):
    if not sem_token:
        try:
            enviar(cfg, txt)
        except Exception as ex:  # noqa: BLE001
            log("senha: aviso não enviado", str(ex)[:60])


def preparar_senha(cfg, estado, sem_token):
    """Liga o cofre quando o segredo SITE_SENHA existe. A senha nunca é escrita em arquivo, mensagem ou registro."""
    if cofre.senha_atual():
        estado.pop("senha_aviso", None)
        if not estado.get("trancado"):
            estado["trancado"], estado["cofre_sal"] = True, cofre.b64(os.urandom(16))
            avisar_senha(cfg, "🔒 <b>Site protegido com senha</b>\nSuas apostas, lucro e banca agora só abrem com a sua senha. Entre uma vez em cada aparelho.", sem_token)
    elif estado.get("trancado") and os.environ.get("GITHUB_ACTIONS") and not estado.get("senha_aviso"):
        estado["senha_aviso"] = True
        avisar_senha(cfg, "⚠️ <b>A senha do site sumiu do GitHub.</b> Seus dados continuam guardados e trancados, mas o site não abre até você criar a senha de novo.", sem_token)


def main():
    cfg = carregar(CFG_PATH, None)
    if not cfg:
        sys.exit("Crie o config.json (copie o config.exemplo.json).")
    GESTAO.update({k: float(v) for k, v in (cfg.get("gestao") or {}).items() if k in GESTAO})
    if "--diagnostico" in sys.argv:
        return diagnostico(cfg)
    # no GitHub Actions o token vem do segredo TELEGRAM_TOKEN (nunca fica no repositório)
    if os.environ.get("TELEGRAM_TOKEN"):
        cfg["telegram_token"] = os.environ["TELEGRAM_TOKEN"].strip()
    if os.environ.get("TELEGRAM_CHAT_ID"):
        cfg["telegram_chat_id"] = os.environ["TELEGRAM_CHAT_ID"].strip()
    sem_token = not cfg.get("telegram_token") or "COLE" in cfg["telegram_token"]
    if "--testar-fornecedor" in sys.argv:
        testar_fornecedor(cfg)
        return
    if "--teste" in sys.argv:
        if sem_token:
            sys.exit("Coloque o token do seu bot do Telegram no config.json.")
        teste(cfg)
        if "--uma-vez" not in sys.argv:
            return  # com --uma-vez segue para um ciclo (no GitHub isso guarda o chat do Telegram no estado)
    if sem_token:
        log("AVISO: sem token do Telegram no config.json. O bot roda e atualiza o painel.html, mas não envia alertas.")
    estado = carregar(ESTADO_PATH, {})
    if not cofre.abrir_estado(estado, cfg.get("telegram_token", "")):
        log("cofre: não abriu o estado guardado (o token do Telegram mudou?)")
        avisar_senha(cfg, "⚠️ <b>Não consegui abrir sua caderneta guardada.</b> O token do robô mudou? Os dados estão preservados. Me chame no Claude.", sem_token)
    preparar_senha(cfg, estado, sem_token)
    if estado.get("telegram_chat_id") and not cfg.get("telegram_chat_id"):
        cfg["telegram_chat_id"] = estado["telegram_chat_id"]
    # --minutos N: para sozinho depois de N minutos (usado no GitHub Actions)
    # --janela: no GitHub, só roda das 10h às 01h de Brasília (13h-04h UTC), quando há props da NBA
    fim = time.time() + 60 * float(sys.argv[sys.argv.index("--minutos") + 1]) if "--minutos" in sys.argv else None
    while True:
        if "--janela" in sys.argv and 4 <= time.gmtime().tm_hour < 13:
            log("fora da janela dos jogos da NBA; encerrando")
            break
        if cfg.get("telegram_chat_id"):
            estado["telegram_chat_id"] = cfg["telegram_chat_id"]
        try:
            ler_recados(estado)
        except Exception as ex:  # noqa: BLE001
            log("caderneta: não li os recados do site", str(ex)[:80])
        try:
            ciclo(cfg, estado)
        except Exception as ex:  # noqa: BLE001
            log("erro no ciclo:", ex)
        if "--uma-vez" in sys.argv:
            break
        espera = int(cfg.get("intervalo_seg", 120))
        ph = estado.get("prox_jogo_h")
        if ph is not None and ph <= 2.5:
            espera = min(espera, int(cfg.get("intervalo_reta_final_seg", 60)))  # perto do jogo: olhar mais vezes
        if estado.get("noticia_ate", 0) > time.time():
            espera = min(espera, int(cfg.get("intervalo_noticia_seg", 30)))  # saiu lesão: modo rápido
        if fim and time.time() + espera > fim:
            break
        esperar(cfg, estado, espera, not sem_token)


if __name__ == "__main__":
    main()
