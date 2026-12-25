"""Supervisor: confere, de fora do robô, se tudo está pronto para os jogos (pedido do usuário em 19/12/2026).
- 3h antes do primeiro jogo: checagem completa, sempre manda o resultado no Telegram.
- 1h antes: checagem completa, só avisa se houver problema.
- reserva (agendamento do GitHub): só vê se o robô parou.
Se o robô parou, religa sozinho. Não mexe em odds, filtro nem apostas."""
import json, os, subprocess, sys, time, urllib.request

import bot

REPO = os.environ.get("GITHUB_REPOSITORY", "raizer1199/odds-desreguladas")
SITE = "https://raizer1199.github.io/odds-desreguladas/"
PARADO_MIN = 15  # a troca de turno do robô leva 1 a 3 minutos; acima disso é problema


def arquivo(nome):
    """Lê direto da API (o endereço público tem até 5 min de atraso)."""
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/contents/{nome}?ref=dados",
                                 headers={"Accept": "application/vnd.github.raw", "Authorization": "Bearer " + os.environ.get("GITHUB_TOKEN", ""), "User-Agent": "supervisor"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def site_no_ar():
    with urllib.request.urlopen(urllib.request.Request(SITE, headers={"User-Agent": bot.UA}), timeout=30) as r:
        return r.status == 200 and b"function pgHoje" in r.read()


def religar():
    gh = lambda *a: subprocess.run(["gh", *a, "-R", REPO], capture_output=True, text=True, timeout=60)
    ids = json.loads(gh("run", "list", "-w", "robo.yml", "-L", "10", "--json", "databaseId,status").stdout or "[]")
    for r in ids:
        if r["status"] == "in_progress":
            gh("run", "cancel", str(r["databaseId"]))  # travado: sem isso a próxima ficaria na fila
    return gh("workflow", "run", "robo.yml").returncode == 0


def conferir(dados, estado, agora, completo, site_ok=True):
    """(problemas, robô parado?)"""
    idade = (agora - float(dados.get("atualizado", 0))) / 60
    if idade > PARADO_MIN:
        return [f"O robô está sem atualizar há {idade:.0f} minutos."], True
    if not completo:
        return [], False
    p, st = [], dados.get("status", {})
    ruim = lambda s: not s or "falhou" in s or s.startswith("0 ")
    for k, nome in (("pinnacle", "Pinnacle"), ("fanduel", "FanDuel")):
        if ruim(st.get(k, "")):
            p.append(f"A {nome} (referência) está sem odds.")
    for casa, v in st.items():
        if casa == "stake.jp":  # lida a cada ~20 a 80 min: 0 odds entre leituras é normal, só erro do fornecedor é problema
            if "erro" in v or "formato" in v:
                p.append("A stake.jp está sem leitura (fornecedor com erro).")
        elif casa not in ("pinnacle", "fanduel") and ruim(v):
            p.append(f"A {casa} está sem odds.")
    if not site_ok:
        p.append("O site não abriu.")
    if not dados.get("tg"):
        p.append("O robô está sem acesso ao Telegram.")
    avisados = estado.get("alertados", {})
    falta = [x for x in dados.get("oportunidades", []) if x.get("top") and agora - x.get("desde", agora) > 12 * 60
             and f"{x['casa']}|{bot.norm(x['jogador'])}|{x['stat']}|{x['lado']}|{x['linha']}" not in avisados]
    if falta:
        p.append(f"{len(falta)} odd(s) no site sem alerta no Telegram: " + ", ".join(bot.esc(x["jogador"]) for x in falta[:5]) + ".")
    return p, False


def texto(momento, problemas, parado, religou, dados, estado, agora):
    cab = "◆ <b>SHARPEDGE</b> · 🛡️ <b>SUPERVISOR</b>\n"
    if problemas:
        fim = ("Já religuei o robô. Ele deve voltar em até 3 minutos." if religou else "Não consegui religar. Me chame no Claude.") if parado else \
              "O robô continua tentando sozinho a cada 1 ou 2 minutos."
        return cab + "⚠️ <b>Achei problema:</b>\n" + "\n".join("• " + x for x in problemas) + "\n" + fim
    st, hoje = dados["status"], [a for a in dados.get("enviados", []) if bot.noite(a["t"]) == bot.noite(agora)]
    casas = " · ".join(f"{c} {v.split()[0]}" for c, v in st.items() if c not in ("pinnacle", "fanduel"))
    return (cab + f"✅ <b>Tudo certo para os jogos.</b> O primeiro é em cerca de {momento}.\n"
            f"Referências: Pinnacle {st['pinnacle'].split()[0]} · FanDuel {st['fanduel'].split()[0]} odds\nCasas: {casas} odds\n"
            f"Site no ar e igual ao Telegram\nAlertas enviados hoje: {len(hoje)}")


def main():
    momento = os.environ.get("MOMENTO", "").strip()  # "3h", "1h" ou vazio (reserva)
    cfg = {"telegram_token": os.environ["TELEGRAM_TOKEN"].strip(), "telegram_chat_id": os.environ["TELEGRAM_CHAT_ID"].strip()}
    for n in range(4):  # uma falha passageira não vira alarme: confere de novo antes de avisar
        agora = time.time()
        try:
            dados, estado = arquivo("dados.json"), arquivo("estado.json")
        except Exception as ex:  # noqa: BLE001
            dados, estado = None, {}
            prob, parado = ["Não consegui ler os dados do robô."], False
            bot.log("leitura:", str(ex)[:100])
        else:
            try:
                ok = not momento or site_no_ar()
            except Exception:  # noqa: BLE001
                ok = False
            prob, parado = conferir(dados, estado, agora, bool(momento), ok)
        bot.log("checagem", momento or "reserva", prob or "ok")
        if not prob:
            break
        if n < 3:
            time.sleep(75)
    religou = religar() if parado else False
    if prob or momento == "3h":
        bot.enviar(cfg, texto(momento, prob, parado, religou, dados, estado, time.time()))


if __name__ == "__main__":
    main()
