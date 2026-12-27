"""BLOWOUT ENGINE - memória: guarda e recupera o estado, publica o painel e lê a caixa de recados privada.

- Tudo o que vai para o repositório público sai FECHADO: o painel abre com a senha do site e o estado só abre com a chave do próprio robô.
- Um commit só por branch (amend + force), como o EV+: o repositório não cresce.
- registros/: um arquivo por noite, com as linhas lidas e as previsões, para estudar o método depois. Só dados públicos do jogo, nada pessoal."""
import base64, gzip, json, os, subprocess, tempfile, time, urllib.error, urllib.request

import cofre

ISSUE = 2                                                      # a 1 é da caderneta do EV+
API = "https://api.github.com"


def http(url, token="", dados=None, metodo=None, cru=False, limite=25):
    cab = {"User-Agent": "blowout-engine", "Accept": "application/vnd.github.raw" if cru else "application/vnd.github+json"}
    if token:
        cab["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=cab, method=metodo, data=json.dumps(dados).encode() if dados is not None else None)
    with urllib.request.urlopen(req, timeout=limite) as r:
        b = r.read()
    return b if cru else json.loads(b.decode("utf-8")) if b else {}


class Guarda:
    def __init__(self, pasta, repo="", tok_git="", senha="", tok_tg="", tok_caderneta="", branch="blowout"):
        self.pasta, self.repo, self.tok, self.senha, self.tok_tg, self.tok_cad, self.branch = pasta, repo, tok_git, senha, tok_tg, tok_caderneta, branch
        self.no_github = bool(tok_git and repo)
        self.sal = None
        self.lido = 0.0                                        # último recado privado aplicado
        os.makedirs(pasta, exist_ok=True)

    # -------------------------------------------------------------- chaves
    def preparar_sal(self):
        """O sal é o mesmo do site (público): assim quem já entrou com a senha abre este painel sem digitar de novo."""
        if not (self.no_github and self.senha):
            return False
        for k in range(3):
            try:
                c = json.loads(http(f"{API}/repos/{self.repo}/contents/dados.json?ref=dados", self.tok, cru=True, limite=40).decode("utf-8")).get("cofre") or {}
                self.sal = c.get("sal")
                return bool(self.sal)
            except (OSError, ValueError):
                time.sleep(2 + 3 * k)
        return False

    def fechar_painel(self, obj):
        if self.no_github:
            if not (self.senha and self.sal):
                return None                                    # sem a chave não publica nada aberto
            return {**cofre.fechar(obj, cofre.chave_senha(self.senha, self.sal)), "sal": self.sal, "voltas": cofre.VOLTAS}
        return obj

    # -------------------------------------------------------------- git
    def _git(self, *a, limite=90):
        r = subprocess.run(["git", *a], cwd=self.pasta, capture_output=True, text=True, timeout=limite)
        if r.returncode:
            raise RuntimeError(f"git {a[0]}: {(r.stderr or r.stdout).strip()[:200].replace(self.tok or '~', '***')}")
        return r.stdout

    def ligar(self):
        """Traz o que a execução anterior deixou no branch (estado, perfis atualizados)."""
        if not self.no_github or os.path.isdir(os.path.join(self.pasta, ".git")):
            return
        self._git("init", "-q")
        self._git("remote", "add", "origin", f"https://x-access-token:{self.tok}@github.com/{self.repo}.git")
        self._git("config", "user.name", "odds-bot"); self._git("config", "user.email", "odds-bot@users.noreply.github.com")
        for k in range(4):
            existe = self._git("ls-remote", "--heads", "origin", self.branch).strip()
            if not existe:
                break
            try:
                self._git("fetch", "-q", "--depth", "1", "origin", self.branch)
                self._git("checkout", "-q", "-B", self.branch, "FETCH_HEAD")
                return
            except RuntimeError:
                if k == 3:
                    raise
                time.sleep(5 * (k + 1))
        self._git("checkout", "-q", "--orphan", self.branch)

    def ler(self, nome, padrao=None):
        try:
            c = os.path.join(self.pasta, nome)
            with (gzip.open(c, "rt", encoding="utf-8") if nome.endswith(".gz") else open(c, encoding="utf-8")) as f:
                return json.load(f)
        except (OSError, ValueError, EOFError):
            return padrao

    def gravar(self, nome, obj):
        """Grava em arquivo temporário e troca no fim: uma queda no meio não estraga o que já existia."""
        c = os.path.join(self.pasta, nome)
        t = c + ".tmp"
        with (gzip.open(t, "wt", encoding="utf-8") if nome.endswith(".gz") else open(t, "w", encoding="utf-8")) as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(t, c)

    def ler_estado(self):
        e = self.ler("estado.json", {}) or {}
        if "cofre" in e:
            try:
                return cofre.abrir(e["cofre"], cofre.chave_robo(self.tok_tg))
            except (ValueError, RuntimeError, KeyError):
                self.gravar(f"estado_antigo_{int(time.time())}.json", e)       # não abre mais (token trocado?): guarda para não perder
                return {}
        return e

    def gravar_estado(self, estado):
        self.gravar("estado.json", {"cofre": cofre.fechar(estado, cofre.chave_robo(self.tok_tg))} if self.no_github else estado)

    def publicar(self, publico, painel, historico=None):
        """publico: batimento sem nada pessoal (lido pelo vigia). painel/historico: só abrem com a senha."""
        f = self.fechar_painel(painel)
        self.gravar("blowout.json", {**publico, "trancado": self.no_github, **({"cofre": f} if self.no_github and f else {} if self.no_github else {"painel": f})})
        if historico is not None:
            h = self.fechar_painel(historico)
            if h is not None or not self.no_github:
                self.gravar("historico.json", {"trancado": self.no_github, **({"cofre": h} if self.no_github else {"painel": h})})
        if not self.no_github:
            return
        self._git("add", "-A")
        tem = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], cwd=self.pasta, capture_output=True).returncode == 0
        self._git("commit", "-q", "--allow-empty", "-m", "blowout", *(["--amend"] if tem else []))
        self._git("push", "-q", "--force", "origin", self.branch)

    def registro(self, nome, linhas):
        """Guarda o arquivo da noite num branch separado, pela API (sem baixar os anteriores)."""
        b = gzip.compress("\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in linhas).encode("utf-8"), 9)
        if not self.no_github:
            os.makedirs(os.path.join(self.pasta, "registros"), exist_ok=True)
            with open(os.path.join(self.pasta, "registros", nome), "wb") as f:
                f.write(b)
            return True
        ramo = self.branch + "-registros"
        try:
            http(f"{API}/repos/{self.repo}/git/ref/heads/{ramo}", self.tok)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            # branch novo e vazio de história: começa com um arquivo de explicação
            arv = http(f"{API}/repos/{self.repo}/git/trees", self.tok, {"tree": [{"path": "LEIA.md", "mode": "100644", "type": "blob", "content": "Registros do BLOWOUT ENGINE: um arquivo por noite.\n"}]})
            c = http(f"{API}/repos/{self.repo}/git/commits", self.tok, {"message": "registros", "tree": arv["sha"], "parents": []})
            http(f"{API}/repos/{self.repo}/git/refs", self.tok, {"ref": f"refs/heads/{ramo}", "sha": c["sha"]})
        url = f"{API}/repos/{self.repo}/contents/registros/{nome}"
        sha = None
        try:
            sha = http(f"{url}?ref={ramo}", self.tok).get("sha")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        http(url, self.tok, {"message": nome, "content": base64.b64encode(b).decode(), "branch": ramo, **({"sha": sha} if sha else {})}, "PUT", limite=60)
        return True

    # -------------------------------------------------------------- estudo noturno (outro trabalhador)
    def ler_estudo(self):
        """o que o estudo noturno concluiu com as odds reais (só números das partidas)"""
        if not self.no_github:
            return self.ler("estudo.json")
        try:
            return json.loads(http(f"{API}/repos/{self.repo}/contents/estudo.json?ref={self.branch}-registros", self.tok, cru=True).decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:                                  # ainda não houve nenhuma noite estudada
                return None
            raise

    def baixar_modelo(self):
        """O modelo do último treino automático que passou na prova, ou None. Fica fora da pasta publicada."""
        if not self.no_github:
            c = os.path.join(self.pasta, "modelo", "modelos.json.gz")
            return c if os.path.exists(c) else None
        try:
            b = http(f"{API}/repos/{self.repo}/contents/modelo/modelos.json.gz?ref={self.branch}-registros", self.tok, cru=True, limite=60)
            c = os.path.join(tempfile.mkdtemp(), "modelos.json.gz")
            with open(c, "wb") as f:
                f.write(b)
            return c
        except OSError:                                        # sem treino novo ainda (404) ou sem rede: vale o do pacote
            return None

    def disparar(self, fluxo):
        """liga outro trabalhador do GitHub Actions"""
        if not self.no_github:
            return False
        try:
            http(f"{API}/repos/{self.repo}/actions/workflows/{fluxo}/dispatches", self.tok, {"ref": "main"}, "POST")
            return True
        except OSError:
            return False

    def trabalhadores(self):
        """Como está cada trabalhador da nuvem. Robô das odds: última gravação e se há execução ligada; os outros: a última vez que terminaram.
        None: não deu para saber."""
        if not self.no_github:
            return None
        ler = lambda fluxo: http(f"{API}/repos/{self.repo}/actions/workflows/{fluxo}/runs?per_page=10", self.tok)["workflow_runs"]
        try:
            c = http(f"{API}/repos/{self.repo}/commits/dados", self.tok)["commit"]["committer"]["date"]
            out = {"robo": {"t": round(_epoca(c)), "rodando": any(x["status"] == "in_progress" for x in ler("robo.yml"))}}
            for nome in ("estudo", "treino", "vistoria", "vigia"):
                x = next((x for x in ler(f"blowout-{nome}.yml") if x["status"] == "completed" and x["conclusion"] != "cancelled"), None)
                out[nome] = {"t": round(_epoca(x["updated_at"])), "ok": x["conclusion"] == "success"} if x else None
            return out
        except (OSError, ValueError, KeyError, TypeError):
            return None

    # -------------------------------------------------------------- caixa de recados (painel -> motor)
    def recados(self, api=API):
        """Mudanças feitas no painel (configuração, entradas confirmadas ou descartadas), em ordem. Só lê; quem escreve é o site."""
        if not self.tok_cad:
            return []
        desde = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(0, self.lido - 120)))
        out = []
        for pag in range(1, 6):
            l = http(f"{api}/repos/{cofre.REPO_CADERNETA}/issues/{ISSUE}/comments?per_page=100&page={pag}&since={desde}", self.tok_cad)
            for c in l:
                try:
                    j = json.loads(c["body"])
                    if isinstance(j, dict):
                        out.append(j)
                    self.lido = max(self.lido, _epoca(c["updated_at"]))
                except (ValueError, KeyError, TypeError):
                    continue
            if len(l) < 100:
                break
        return out


def _epoca(iso):
    import calendar
    return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))
