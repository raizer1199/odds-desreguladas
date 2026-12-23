"""Cofre: apostas, banca e caderneta vão para os arquivos públicos só criptografadas.
- dados.json (lido pelo site): abre com a SENHA do site (segredo SITE_SENHA no GitHub).
- estado.json (memória do robô): abre com uma chave tirada do token do Telegram. Trocar a senha do site não perde nada.
Padrões usados: PBKDF2-SHA512 (senha -> chave), AES-256-CTR (OpenSSL) e HMAC-SHA256 (confere se é a senha certa e se ninguém mexeu)."""
import base64, functools, hashlib, hmac, json, os, subprocess

VOLTAS = 1_500_000  # deixa lento testar senhas em massa (mais voltas porque a senha pode ser curta)
PRIV_ESTADO = ("apostas_tg", "apostas_apagadas", "alertas_info", "prefs", "usado_dia", "usado_jogo", "usado_jogador", "stake_manual", "contas")
PRIV_DADOS = ("apostas_tg", "apagadas", "prefs", "banca_robo", "contas")
REPO_CADERNETA = "raizer1199/sharpedge-caderneta"  # repositório privado: caixa de recados entre os aparelhos e o robô
b64 = lambda b: base64.b64encode(b).decode()


def _aes(dados, chave, iv, abrir=False):
    r = subprocess.run(["openssl", "enc", "-aes-256-ctr", *(["-d"] if abrir else []), "-K", chave.hex(), "-iv", iv.hex()], input=dados, capture_output=True, timeout=30)
    if r.returncode:
        raise RuntimeError("openssl falhou")  # sem detalhes: o registro do robô é público
    return r.stdout


def fechar(obj, chave):
    iv = os.urandom(16)
    ct = _aes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), chave[:32], iv)
    return {"iv": b64(iv), "ct": b64(ct), "mac": b64(hmac.new(chave[32:], iv + ct, hashlib.sha256).digest())}


def abrir(c, chave):
    iv, ct = base64.b64decode(c["iv"]), base64.b64decode(c["ct"])
    if not hmac.compare_digest(hmac.new(chave[32:], iv + ct, hashlib.sha256).digest(), base64.b64decode(c["mac"])):
        raise ValueError("chave errada")
    return json.loads(_aes(ct, chave[:32], iv, True).decode("utf-8"))


@functools.lru_cache(maxsize=4)
def chave_senha(senha, sal):
    return hashlib.pbkdf2_hmac("sha512", senha.encode("utf-8"), base64.b64decode(sal), VOLTAS, 64)


def chave_robo(token):
    return hmac.new(token.encode("utf-8"), b"sharpedge-estado", hashlib.sha512).digest()


def senha_atual():
    return os.environ.get("SITE_SENHA", "").strip()  # qualquer tamanho, por decisão do usuário (22/12/2026)


def abrir_estado(estado, token):
    """Ao ligar: devolve o estado com a parte pessoal aberta. Se não abrir (token trocado), guarda o bloco para não perder nada."""
    c = estado.pop("cofre", None)
    if c:
        try:
            estado.update(abrir(c, chave_robo(token)))
        except Exception:  # noqa: BLE001
            estado.setdefault("cofre_antigo", c)
            return False
    return True


def preparar(dados, estado, token, no_github=True):
    """Versões públicas de dados.json e estado.json. Depois de trancado uma vez, nunca mais publica aberto, mesmo se a senha sumir."""
    d, e = dict(dados), {k: v for k, v in estado.items() if k != "telegram_chat_id"}
    d["enviados"] = [{k: v for k, v in x.items() if k != "stake"} for x in d.get("enviados", [])]
    senha = senha_atual()
    if no_github and not e.get("trancado"):
        return d, e
    d["trancado"] = True
    priv = {k: d.pop(k) for k in PRIV_DADOS if k in d}
    if no_github and senha and e.get("cofre_sal"):
        tk = os.environ.get("CADERNETA_TOKEN", "").strip()
        if tk:  # só abre com a senha; esse token só escreve recados no repositório privado
            priv["canal"] = {"repo": REPO_CADERNETA, "token": tk}
        d["cofre"] = {**fechar(priv, chave_senha(senha, e["cofre_sal"])), "sal": e["cofre_sal"], "voltas": VOLTAS}
    e["cofre"] = fechar({k: e.pop(k) for k in PRIV_ESTADO if k in e}, chave_robo(token))
    return d, e
