"""BLOWOUT ENGINE - vigia: roda separado do motor, confere se ele está vivo e religa sozinho se parar.
Só usa a biblioteca padrão e o comando gh do GitHub. Avisa no Telegram quando precisou religar."""
import json, os, subprocess, sys, time, urllib.request

REPO = os.environ.get("GITHUB_REPOSITORY", "")
PARADO_MIN = 17                                               # parado ele publica a cada 10 min; a troca de turno leva até 3


def ler():
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/blowout.json?ref=blowout",
                                 headers={"Accept": "application/vnd.github.raw", "Authorization": "Bearer " + os.environ.get("GITHUB_TOKEN", ""), "User-Agent": "blowout-vigia"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def gh(*a):
    return subprocess.run(["gh", *a, "-R", REPO], capture_output=True, text=True, timeout=60)


def avaliar(d, agora):
    """'' = tudo bem; senão, o motivo para religar"""
    if d is None:
        return "não consegui ler o painel do motor"
    m = (agora - float(d.get("atualizado", 0))) / 60
    return f"sem atualizar há {m:.0f} minutos" if m > PARADO_MIN else ""


def avisar(texto):
    tk, chat = os.environ.get("TELEGRAM_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not tk or not chat:
        return
    req = urllib.request.Request(f"https://api.telegram.org/bot{tk}/sendMessage", data=json.dumps({"chat_id": chat, "text": texto, "parse_mode": "HTML", "disable_notification": True}).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20):
        pass


def main():
    motivo = ""
    for n in range(3):                                        # falha passageira não vira alarme
        try:
            motivo = avaliar(ler(), time.time())
        except Exception as x:  # noqa: BLE001
            motivo = avaliar(None, 0); print("leitura:", type(x).__name__)
        if not motivo:
            print("motor vivo"); return
        if n < 2:
            time.sleep(60)
    print("religando:", motivo)
    ids = json.loads(gh("run", "list", "-w", "blowout.yml", "-L", "10", "--json", "databaseId,status").stdout or "[]")
    for r in ids:
        if r["status"] == "in_progress":
            gh("run", "cancel", str(r["databaseId"]))         # travado: sem isso a próxima ficaria na fila
    ok = gh("workflow", "run", "blowout.yml").returncode == 0
    avisar(f"🧨 <b>BLOWOUT ENGINE</b> · 🛡️ Vigia\nO motor estava {motivo}. " + ("Já religuei; volta em até 3 minutos." if ok else "Não consegui religar. Me chame no Claude."))
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
