"""BLOWOUT ENGINE - vistoria do site com o Playwright: um navegador de verdade abre a página publicada, no tamanho do computador e do celular,
passa por todas as páginas e abas e avisa no Telegram se alguma coisa quebrou. Roda sozinha no GitHub a cada publicação e a cada 6 horas.

Parte 1, site real: abre sem senha, confere que carrega, que está trancado, que nada estoura a tela e que os dois motores estão atualizando.
Parte 2, dados de exemplo: a MESMA página publicada, mas com as respostas trocadas por uma amostra (senha de teste, nada da pessoa). Serve para
          testar o painel por dentro, inclusive "Fiz tudo" e corrigir uma aposta, sem encostar na conta de ninguém.
O Playwright só abre o site do próprio projeto. Ele não entra em casa de aposta nenhuma.

Uso: python blowout/vistoria.py [--pasta fotos] [--navegador msedge] [--arquivo index.html] [--esperar index.html]    depois: --pasta fotos --avisar"""
import argparse, base64, gzip, hashlib, json, os, re, sys, time, urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))
import cofre  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY") or "raizer1199/odds-desreguladas"
SITE = "https://{}.github.io/{}/".format(*REPO.split("/"))
API = f"https://api.github.com/repos/{REPO}"
ROTAS = ["hoje", "caderneta", "desempenho", "linhas", "blowout", "gestao", "ev"]
ABAS = ["historico", "unidades"]
TELAS = {"computador": {"viewport": {"width": 1280, "height": 860}}, "celular": {"viewport": {"width": 390, "height": 844}, "is_mobile": True, "has_touch": True, "device_scale_factor": 2}}
RUIM = re.compile(r"undefined|\bNaN\b|\[object|\bnull\b|\bInfinity\b")
SENHA_TESTE, SAL_TESTE = "teste123", base64.b64encode(b"sal-de-teste-123").decode()      # só abrem a amostra


def amostra():
    """painel de exemplo com os horários trazidos para agora"""
    with gzip.open(os.path.join(AQUI, "amostra.json.gz"), "rt", encoding="utf-8") as f:
        d = json.load(f)
    dt = time.time() - d["P"]["t"]

    def anda(o):
        if isinstance(o, dict):
            return {k: round(v + dt) if k in ("t", "lido", "mudou", "visto", "caiu", "inicio", "ultimo", "fim") and isinstance(v, (int, float)) and v > 1e9 else anda(v) for k, v in o.items()}
        return [anda(x) for x in o] if isinstance(o, list) else o
    return anda(d["P"]), anda(d["H"])


def ate(pg, expr, seg=20):
    """Espera uma condição da página. A trava de segurança do site proíbe código montado na hora (certo), então a pergunta é feita de fora, repetida."""
    t0 = time.time()
    while time.time() - t0 < seg:
        if pg.evaluate(expr):
            return True
        pg.wait_for_timeout(200)
    return False


class Vistoria:
    def __init__(self, nav, pasta, arquivo=None):
        self.nav, self.pasta, self.arquivo = nav, pasta, arquivo
        self.problemas, self.vistas, self.recados = [], 0, []
        os.makedirs(pasta, exist_ok=True)

    def falha(self, t):
        if t not in self.problemas:
            self.problemas.append(t); print("  PROBLEMA:", t, flush=True)

    def abrir(self, tela, exemplo):
        ctx = self.nav.new_context(locale="pt-BR", timezone_id="America/Sao_Paulo", **TELAS[tela])
        pg = ctx.new_page(); pg.set_default_timeout(15000)
        pg.on("pageerror", lambda e: self.falha(f"{tela}: erro no código da página: {str(e)[:160]}"))
        pg.on("console", lambda m: self.falha(f"{tela}: {m.text[:200]}") if m.type == "error" and ("Content Security Policy" in m.text or exemplo) else None)
        if self.arquivo:                                       # página ainda não publicada: entra no lugar da que está no ar
            pg.route(SITE + "**", lambda r: r.fulfill(status=200, content_type="text/html; charset=utf-8", body=self.arquivo))
        if exemplo:
            P, H = amostra(); k = cofre.chave_senha(SENHA_TESTE, SAL_TESTE); fecha = lambda o: {**cofre.fechar(o, k), "sal": SAL_TESTE, "voltas": cofre.VOLTAS}; ag = time.time()
            R = {"dados.json": {"atualizado": ag, "trancado": True, "oportunidades": [], "status": {}, "cofre": fecha({"apostas_tg": [], "apagadas": [], "canal": {"token": "teste", "repo": "a/cad"}})}, "alertas.json": {"alertas": []},
                 "historico.json": {"atualizado": ag, "trancado": True, "cofre": fecha(H)}, "blowout.json": {"atualizado": ag, "versao": "1.0", "vivos": 3, "partidas": 9, "trancado": True, "cofre": fecha(P)}}

            def responde(r):
                q = r.request
                if q.method == "POST":
                    self.recados.append((q.url, json.loads(json.loads(q.post_data)["body"]))); return r.fulfill(status=201, json={})
                r.fulfill(status=200, headers={"Access-Control-Allow-Origin": "*"}, json=next((v for n, v in R.items() if n in q.url), [] if "/comments" in q.url else {"events": []}))
            for u in ("https://api.github.com/**", "https://raw.githubusercontent.com/**", "https://site.api.espn.com/**"):
                pg.route(u, responde)
        elif os.environ.get("GITHUB_TOKEN"):                   # o limite sem identificação é por endereço, e o da nuvem é dividido com muita gente
            def com_chave(r):
                r.fulfill(response=r.fetch(headers={**r.request.headers, "authorization": "Bearer " + os.environ["GITHUB_TOKEN"]}))
            pg.route(API + "/**", com_chave)
        pg.goto(SITE, wait_until="load"); pg.wait_for_selector("main")
        return ctx, pg

    def olhar(self, pg, nome, minimo=60):
        pg.wait_for_timeout(350); self.vistas += 1
        t = pg.text_content("main"); m = RUIM.search(t)        # texto cru: inclui o que está recolhido e não sofre com título em maiúsculas
        if len(t.strip()) < minimo:
            self.falha(f"{nome}: página vazia")
        if m:
            self.falha(f"{nome}: valor quebrado perto de \"{t[max(0, m.start() - 40):m.end() + 20]}\"".replace("\n", " "))
        sobra = pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if sobra > 1:
            self.falha(f"{nome}: passa {sobra}px da largura da tela")
        pg.screenshot(path=os.path.join(self.pasta, re.sub(r"[^a-z0-9]+", "-", nome.lower()) + ".png"), full_page=True)
        return t

    def real(self):
        for tela in TELAS:
            ctx, pg = self.abrir(tela, False)
            for r in ROTAS:
                pg.evaluate(f"location.hash='#{r}'"); pg.wait_for_timeout(400)
                if r == "blowout":
                    if not ate(pg, "/(Entre com|Digite) a sua senha/i.test(document.querySelector('main').innerText)"):
                        self.falha(f"{tela} · blowout: não leu o painel do motor ou ele não está trancado")
                self.olhar(pg, f"{tela} · {r}")
            ctx.close()

    def exemplo(self):
        for tela in TELAS:
            ctx, pg = self.abrir(tela, True); self.recados.clear()
            pg.evaluate("location.hash='#caderneta'"); pg.wait_for_selector("#iSenha"); pg.fill("#iSenha", SENHA_TESTE); pg.press("#iSenha", "Enter")
            if not ate(pg, "!!localStorage.getItem('od_chave')", 30):
                self.falha(f"{tela} · a senha de teste não abriu a amostra"); ctx.close(); continue
            pg.evaluate("location.hash='#blowout'"); pg.wait_for_selector("[data-bl=aba][data-v=historico]", timeout=30000); self.olhar(pg, f"{tela} · exemplo agora", 200)
            for a in ABAS:
                pg.click(f"[data-bl=aba][data-v={a}]"); pg.wait_for_timeout(700 if a == "historico" else 150); self.olhar(pg, f"{tela} · exemplo {a}", 200); pg.click("[data-bl=aba][data-v=agora]")
            r = lambda: [m for u, m in self.recados if u.endswith("/repos/a/cad/issues/2/comments")]
            bloco = pg.locator(".bl-e:has([data-bl=fiz])").first; bloco.wait_for(); texto = bloco.text_content()
            for c in ("Múltipla de", "1ª entrada", "de chance", "Individuais para cobrir", "Por quê:", "Abrir na", "Fiz tudo", "Não fiz"):
                if c not in texto:
                    self.falha(f"{tela} · entrada: falta \"{c}\"")
            bloco.locator("[data-bl=fiz]").click(); pg.wait_for_timeout(700); n1 = r()      # um toque: a múltipla e as individuais
            if len(n1) != 1 or n1[0].get("acao") != "confirmar" or "odd" in n1[0]:
                self.falha(f"{tela} · fiz tudo: o recado para o motor saiu errado: {json.dumps(n1, ensure_ascii=False)[:160]}")
            um = pg.locator(".bl-iv [data-bl=revisar]").first
            if not um.is_visible():
                pg.locator("details:has(.bl-iv) > summary").first.click()
            um.click(); pg.wait_for_selector("#blOdd"); ficha = pg.inner_text("#mbox")
            for c in ("Partida", "Individual", "Odd", "Unidades", "Linha"):
                if c.lower() not in ficha.lower():
                    self.falha(f"{tela} · corrigir: falta o campo {c}")
            pg.screenshot(path=os.path.join(self.pasta, f"{tela}-corrigir.png")); pg.fill("#blOdd", "1,95"); pg.fill("#blUn", "2"); pg.locator("[data-bl=confirma]").first.click(); pg.wait_for_timeout(900); n2 = r()[1:]
            if len(n2) != 1 or n2[0].get("acao") != "confirmar" or n2[0].get("odd") != 1.95 or n2[0].get("un") != 2:
                self.falha(f"{tela} · corrigir: o recado para o motor saiu errado: {json.dumps(n2, ensure_ascii=False)[:160]}")
            ctx.close()

    def motores(self):
        """batimento dos dois robôs, lido de fora"""
        for nome, u, limite in (("Blowout", f"{API}/contents/blowout.json?ref=blowout", 17), ("EV+", f"{API}/contents/dados.json?ref=dados", 45)):
            try:
                cab = {"Accept": "application/vnd.github.raw", "User-Agent": "blowout-vistoria", **({"Authorization": "Bearer " + os.environ["GITHUB_TOKEN"]} if os.environ.get("GITHUB_TOKEN") else {})}
                with urllib.request.urlopen(urllib.request.Request(u, headers=cab), timeout=40) as r:
                    m = (time.time() - json.loads(r.read().decode("utf-8"))["atualizado"]) / 60
                print(f"  motor {nome}: atualizado há {m:.1f} min")
                if m > limite:
                    self.falha(f"motor {nome}: sem atualizar há {m:.0f} minutos")
            except (OSError, ValueError, KeyError) as x:
                self.falha(f"motor {nome}: não consegui ler ({type(x).__name__})")


def esperar_publicacao(caminho, limite=420):
    """O GitHub leva um ou dois minutos para trocar a página: espera a versão deste commit aparecer."""
    with open(caminho, "rb") as f:
        meu = hashlib.sha256(f.read()).hexdigest()
    t0 = time.time()
    while time.time() - t0 < limite:
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{SITE}?v={int(time.time())}", headers={"User-Agent": "blowout-vistoria", "Cache-Control": "no-cache"}), timeout=30) as r:
                if hashlib.sha256(r.read()).hexdigest() == meu:
                    print(f"versão nova no ar ({time.time() - t0:.0f} s)"); return True
        except OSError:
            pass
        time.sleep(12)
    return False


def avisar(problemas):
    """Um aviso quando quebra e um quando volta; não repete a cada vistoria."""
    tk, chat, gt = (os.environ.get(k, "").strip() for k in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "GITHUB_TOKEN"))
    if not (tk and chat and gt):
        return
    with urllib.request.urlopen(urllib.request.Request(f"{API}/actions/workflows/blowout-vistoria.yml/runs?status=completed&per_page=5", headers={"Authorization": "Bearer " + gt, "User-Agent": "blowout-vistoria"}), timeout=30) as r:
        ant = next((x["conclusion"] for x in json.loads(r.read())["workflow_runs"] if x["conclusion"] in ("success", "failure")), "success")
    if bool(problemas) == (ant == "failure"):
        return
    e = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = "🔎 <b>Vistoria do site</b>\n" + ("Encontrei problema:\n" + "\n".join("• " + e(p) for p in problemas[:5]) + "\n\nOs alertas do Telegram continuam funcionando." if problemas else "O site voltou ao normal.")
    with urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{tk}/sendMessage", data=json.dumps({"chat_id": chat, "text": t, "parse_mode": "HTML", "disable_notification": not problemas}).encode(), headers={"Content-Type": "application/json"}), timeout=20):
        print("aviso enviado")


def principal():
    ap = argparse.ArgumentParser(); ap.add_argument("--pasta", default="vistoria"); ap.add_argument("--navegador"); ap.add_argument("--arquivo"); ap.add_argument("--esperar"); ap.add_argument("--avisar", action="store_true", help="só lê o resultado da vistoria já feita e manda o recado"); a = ap.parse_args()
    if a.avisar:                                               # passo separado de propósito: o navegador nunca roda junto com a chave do Telegram
        try:
            with open(os.path.join(a.pasta, "resultado.json"), encoding="utf-8") as f:
                avisar(json.load(f)["problemas"])
        except (OSError, ValueError, KeyError):
            avisar(["a vistoria não conseguiu rodar até o fim"])
        return 0
    from playwright.sync_api import sync_playwright
    t0 = time.time()
    with sync_playwright() as p:
        nav = p.chromium.launch(channel=a.navegador) if a.navegador else p.chromium.launch()
        pagina = None
        if a.arquivo:
            with open(a.arquivo, encoding="utf-8") as f:
                pagina = f.read()
        v = Vistoria(nav, a.pasta, pagina)
        if a.esperar and not esperar_publicacao(a.esperar):
            v.falha("a versão nova não chegou ao site em 7 minutos")
        for nome, f in (("site real", v.real), ("dados de exemplo", v.exemplo), ("motores", v.motores)):
            print(nome, flush=True)
            try:
                f()
            except Exception as x:  # noqa: BLE001
                v.falha(f"{nome}: {type(x).__name__}: {str(x)[:180]}".replace("\n", " "))
        nav.close()
    print(f"{v.vistas} telas vistas em {time.time() - t0:.0f} s, {len(v.problemas)} problema(s)")
    with open(os.path.join(a.pasta, "resultado.json"), "w", encoding="utf-8") as f:
        json.dump({"t": round(time.time()), "telas": v.vistas, "problemas": v.problemas}, f, ensure_ascii=False)
    return 1 if v.problemas else 0


if __name__ == "__main__":
    sys.exit(principal())
