"""BLOWOUT ENGINE - mensagens do Telegram (Telegram Bot API oficial) e webhook opcional.

O motor só ENVIA. O Telegram deixa um único programa ler os botões do bot, e esse programa é o EV+: ele repassa o toque para a caixa de recados
privada, e o motor registra a entrada e atualiza a mensagem. Botão registra, não aposta: a aposta é sempre a pessoa quem faz no site da casa.

A fila guarda o que ainda não foi entregue: se o Telegram falhar ou o motor cair, a mensagem sai depois e nunca sai duas vezes."""
import hashlib, hmac, json, time, urllib.error, urllib.request

MERCADO = {"pts": "pontos", "reb": "rebotes", "ast": "assistências", "tri": "cestas de 3"}


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def num(v, c=1):
    s = f"{v:.{c}f}".replace(".", ",")
    return s[:-2] if c == 1 and s.endswith(",0") else s


def pct(v):
    return f"{int(v * 100 + .5 + 1e-9)}%"                    # meio para cima, igual ao painel


def reais(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def exposto(u, cfg):
    v = cfg.get("valor_unidade") or 0
    return f"{uni(u)}" + (f" ({reais(u * v)})" if v else "")


def uni(u, sinal=False):
    """1 -> 1u · 0.5 -> 0,5u · com sinal: +3,2u"""
    s = f"{abs(u):.2f}".replace(".", ",").rstrip("0").rstrip(",")
    return ("−" if u < -.004 else "+" if sinal and u > .004 else "") + s + "u"


CAB = "🧨 <b>BLOWOUT</b>"


TITULO = {"nova": "🧨 <b>BLOWOUT · {n}ª múltipla</b>", "refeita": "🔁 <b>BLOWOUT · Refaça: {n}ª múltipla</b>", "igual": "🔁 <b>BLOWOUT · Repita igual: {n}ª múltipla</b>", "outra": "🔁 <b>BLOWOUT · Mais uma: {n}ª múltipla</b>"}


def entrada(m, jogo, perde, cfg):
    """A ÚNICA mensagem de uma entrada: as seleções agrupadas por jogador, na ordem de montar; quais também valem sozinhas; as chances e a razão principal. m: a múltipla."""
    por = {}
    for s in m["lista"]:
        por.setdefault(s["id"], []).append(s)
    L = [TITULO.get(m.get("como"), TITULO["nova"]).format(n=m["vez"]), esc(jogo), f"<b>{esc(perde)} perdendo por {m['dif']}</b> · {esc(m['quando'].replace(', ', ', faltam '))}", "",
         f"<b>MÚLTIPLA</b> · {exposto(m['unidades'], cfg)} · odd perto de <b>{num(m['odd'], 2)}</b> · chance <b>{pct(m['p'])}</b>"]
    for l in por.values():
        L += [f"\n<b>{esc(l[0]['jogador'])}</b> · {esc(l[0]['var'][1])}"]
        for s in l:
            era = f"era {num(s['era'])}, " if s.get("era") is not None and s["linha"] > s["era"] else ""
            L += [f"• menos de <b>{num(s['linha'])} {MERCADO.get(s['stats'], esc(s['mercado']))}</b> ({era}tem {num(s['feito'])}) @ {num(s['odd'], 2)}" + (" 🎯" if s.get("so") and m["junto"] else "")]
    if m["junto"]:
        L += ["", f"🎯 <b>INDIVIDUAL</b> · aposte também sozinha, {exposto(cfg['unidade_ind'], cfg)}" + (" em cada uma" if len(m["junto"]) > 1 else "")]
    elif m["vez"] > 1 and cfg["unidade_ind"] > 0:
        L += ["", "Só a múltipla: as individuais são as que você já fez."]
    x = m.get("pesos") or {}
    return "\n".join(L + ["", f"<b>Por quê:</b> {esc(m['porque'])}.", *([f"⚠️ Contra: {esc('; '.join(x['contra']))}."] if x.get("contra") else []), *([f"⏱ {esc(m['pausa'])}."] if m.get("pausa") else []), "", "Monte em Criar Aposta, em até 2 minutos. Se alguma linha já caiu, tire só ela."])


def desisti(jogo, time, x, n):
    """O jogo apertou depois da 1ª múltipla. x: (maior vantagem, para quanto caiu, quando)."""
    como = f"A vantagem caiu de {x[0]} para {x[1]}" if x[1] > 0 else f"{esc(time)} perdia por {x[0]} e já encostou"
    return f"🛑 <b>BLOWOUT · Desisti deste jogo</b>\n{esc(jogo)}\n\n{como}: os titulares devem continuar em quadra. Não refaça mais" + (", " + ("a múltipla feita segue" if n == 1 else f"as {n} múltiplas feitas seguem") + " valendo." if n else ".")


def voltou(minutos):
    t = f"{minutos:.0f} minutos" if minutos < 120 else f"{minutos / 60:.0f} horas"
    return f"{CAB} · 🛡️ De volta\nFiquei {t} fora do ar e já voltei sozinho, do ponto em que parei."


def robo_parado(minutos, rodando):
    """O motor também olha o robô das odds (EV+), que é outro trabalhador."""
    t = f"🛡️ <b>Vigia</b> · Robô das odds\nEle estava há {minutos:.0f} minutos sem gravar nada. "
    return t + ("A execução dele ainda aparece ligada, então deixei outra na fila. Se ele não voltar em 1 hora, me chame no Claude." if rodando else "Já religuei; volta em até 3 minutos.")


def ligado(cfg):
    return "\n".join([f"{CAB} · Ligado", "", "Acompanho todas as partidas da NBA na nuvem, mesmo com o PC desligado.",
                      f"Quando um time abre {cfg['dif_entrada']} ou mais no 3º quarto, mando a múltipla com todos os titulares de quem está perdendo, em todos os mercados abertos, e digo quais valem também sozinhas.",
                      f"Se alguém dela fizer estatística e a linha subir, mando refazer, enquanto a vantagem seguir de pé e a casa estiver aberta (até {cfg['max_multiplas']} por jogo). Se o jogo apertar, aviso que desisti.",
                      "A aposta é sempre você quem faz. O método ainda está em teste com odds reais."])


def passou(texto, motivo, t):
    """o alerta original ganha um aviso no topo (sem mandar mensagem nova)"""
    return f"⛔ <b>JÁ PASSOU, não entre mais</b> ({time.strftime('%H:%M', time.gmtime(t - 3 * 3600))}: {esc(motivo)})\n\n" + texto


def depois(d, previsto, quando=""):
    """Em uma frase, o que aconteceu com o jogador depois do aviso. d: Partida.depois(); quando: relógio da saída."""
    if d["estava"]:
        t = f"saiu ({quando}) e {'voltou' if d['voltou'] else 'não voltou'}" if d["saiu"] is not None else "ficou em quadra até o fim"
    else:
        t = "voltou do banco" if d["voltou"] else "não saiu mais do banco"
    return f"{t}; jogou mais {num(d['jogou'])} min (previsto {num(previsto)})"


ICONE = {"ganhou": "✅", "perdeu": "❌"}


def resultado(placar, ind, mul, jogo, noite, suas=None):
    """Fim de uma partida em que houve entrada. jogo e noite: resultado em unidades; suas: só o que a pessoa registrou."""
    L = [f"{CAB} · Resultado", f"<b>{esc(placar)}</b>"]
    if mul:
        L += ["", "<b>Múltiplas</b>"] + [f"{e['vez']}ª {ICONE.get(e['res'], '➖')} " + (f"@ {num(e['odd'], 2)}" if e["res"] == "ganhou" else f"acertou {sum(q.get('res') == 'ganhou' for q in e['lista'])} de {len(e['lista'])}") for e in mul]
    if ind:
        L += ["", "<b>Individuais</b>"] + [f"{ICONE.get(e['res'], '➖')} {esc(e['jogador'])}: {'fez ' + num(e['final']) if e.get('final') is not None else 'não valeu'} (menos de {num(e['linha'])} {MERCADO.get(e['stats'], esc(e['mercado']))})" for e in ind]
    L += ["", f"Jogo: <b>{uni(jogo, True)}</b> · Noite: <b>{uni(noite, True)}</b>"]
    return "\n".join(L + ([f"Suas apostas neste jogo: <b>{uni(suas, True)}</b>"] if suas is not None else []))


def teclado(eid, link, casa, estado="", texto="", tudo=False):
    """Botões de cada aviso, conforme a situação da entrada. O toque volta como bl|c (apostei), bl|d (não vou) ou bl|r (desfazer).
    tudo: o toque vale para a múltipla e para as individuais da mesma mensagem."""
    L = [[(f"👉 Abrir na {casa}", link)]] if link.startswith("https://") else []
    if estado == "confirmada":
        L.append([(f"✅ Registrada: {texto}", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    elif estado == "descartada":
        L.append([("✖️ Fora", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    else:
        L.append([("✅ Fiz tudo" if tudo else "✅ Fiz", f"bl|c|{eid}"), ("✖️ Não fiz", f"bl|d|{eid}")])
    return [[b for b in l if len(b[1].encode()) <= 64 or b[1].startswith("https://")] for l in L]      # limite do Telegram


def _botoes(linhas):
    return {"inline_keyboard": [[{"text": t, "url" if u.startswith("https://") else "callback_data": u} for t, u in l] for l in linhas if l]}


class Telegram:
    def __init__(self, token, chat, fila=None, api="https://api.telegram.org"):
        self.token, self.chat, self.api = token, chat, api
        self.fila = fila if fila is not None else []          # [{id, metodo, dados, tent, depois}]
        self.ids = {}                                          # id do aviso -> message_id
        self.erro, self.n = "", 0                              # n: entregues desde que ligou

    def por(self, aid, texto, botao=None, editar=None, silencio=False, vale=900):
        """Coloca na fila. editar: id de um aviso já enviado, para alterar o texto em vez de mandar outro. vale: por quantos segundos ainda serve."""
        if any(f["id"] == aid for f in self.fila) or (not editar and aid in self.ids):
            return
        d = {"chat_id": self.chat, "text": texto[:4090], "parse_mode": "HTML", "disable_web_page_preview": True}
        if silencio:
            d["disable_notification"] = True
        if botao:
            d["reply_markup"] = _botoes(botao)
        self.fila.append({"id": aid, "editar": editar, "dados": d, "tent": 0, "depois": 0, "t": time.time(), "vale": vale})

    def trocar_botoes(self, editar, linhas):
        """Muda só os botões de um aviso já enviado (registrada, descartada, desfeita). Vale o último pedido."""
        self.fila = [f for f in self.fila if f["id"] != f"{editar}|botoes"]
        self.fila.append({"id": f"{editar}|botoes", "editar": editar, "metodo": "editMessageReplyMarkup", "dados": {"chat_id": self.chat, "reply_markup": _botoes(linhas)}, "tent": 0, "depois": 0, "t": time.time()})

    def _chamar(self, metodo, dados):
        req = urllib.request.Request(f"{self.api}/bot{self.token}/{metodo}", data=json.dumps(dados).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))

    def entregar(self, agora=None):
        """Tenta mandar o que está na fila. Devolve quantas saíram."""
        agora, n = agora or time.time(), 0
        for f in list(self.fila):
            if f["depois"] > agora:
                continue
            if not self.token or not self.chat:
                self.erro = "sem acesso ao Telegram"; return n
            if f["editar"]:
                mid = self.ids.get(f["editar"])
                if not mid:                                    # o original ainda não saiu (ou se perdeu): não há o que editar
                    if f["tent"] or not any(x["id"] == f["editar"] for x in self.fila):
                        self.fila.remove(f)
                    continue
                f["dados"]["message_id"] = mid
            if agora - f["t"] > f.get("vale", 900):            # aviso ao vivo velho não serve mais
                self.fila.remove(f); continue
            try:
                r = self._chamar(f.get("metodo") or ("editMessageText" if f["editar"] else "sendMessage"), f["dados"])
                if not f["editar"]:
                    self.ids[f["id"]] = r["result"]["message_id"]
                self.fila.remove(f); n += 1; self.n += 1; self.erro = ""
            except urllib.error.HTTPError as e:
                corpo = {}
                try:
                    corpo = json.loads(e.read().decode("utf-8"))
                except ValueError:
                    pass
                f["tent"] += 1
                self.erro = f"HTTP {e.code}"
                if e.code == 429:
                    f["depois"] = agora + float((corpo.get("parameters") or {}).get("retry_after", 5)) + 1
                elif e.code == 400:                            # texto recusado: tenta uma vez sem formatação; editar igual ao que já está não é erro
                    if f["editar"] or f["tent"] > 1:
                        self.fila.remove(f)
                    else:
                        f["dados"].pop("parse_mode", None)
                        f["dados"]["text"] = _sem_marcas(f["dados"]["text"])
                else:
                    f["depois"] = agora + min(120, 5 * 2 ** f["tent"])
            except (OSError, ValueError, KeyError) as e:
                f["tent"] += 1; self.erro = type(e).__name__
                f["depois"] = agora + min(120, 5 * 2 ** f["tent"])
        if len(self.ids) > 400:
            self.ids = dict(list(self.ids.items())[-300:])
        return n


class Webhook:
    """Canal opcional: manda cada acontecimento em JSON para um endereço da pessoa (planilha, n8n, Discord...). Desligado enquanto o segredo
    BLOWOUT_WEBHOOK não existir. Leva as mesmas informações do aviso do Telegram e uma assinatura para quem recebe conferir a origem."""

    def __init__(self, url="", chave="", fila=None):
        self.url, self.chave = url if url.startswith(("https://", "http://127.0.0.1")) else "", chave
        self.fila, self.erro, self.n = fila if fila is not None else [], "", 0

    def por(self, evento, dados):
        if self.url:
            self.fila = (self.fila + [{"corpo": {"evento": evento, "t": round(time.time()), **dados}, "tent": 0, "depois": 0, "t": time.time()}])[-200:]

    def entregar(self, agora=None):
        agora = agora or time.time()
        for f in list(self.fila):
            if agora - f["t"] > 900 or f["tent"] >= 6:         # informação ao vivo velha não serve mais
                self.fila.remove(f); continue
            if f["depois"] > agora:
                break                                          # mantém a ordem dos acontecimentos
            b = json.dumps(f["corpo"], ensure_ascii=False).encode("utf-8")
            cab = {"Content-Type": "application/json", "User-Agent": "blowout-engine", **({"X-Blowout-Assinatura": "sha256=" + hmac.new(self.chave.encode(), b, hashlib.sha256).hexdigest()} if self.chave else {})}
            try:
                with urllib.request.urlopen(urllib.request.Request(self.url, data=b, headers=cab), timeout=8):
                    self.fila.remove(f); self.n += 1; self.erro = ""
            except (OSError, ValueError) as e:
                f["tent"] += 1; self.erro = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else type(e).__name__
                f["depois"] = agora + min(120, 5 * 2 ** f["tent"]); break


def _sem_marcas(t):
    import re
    return re.sub(r"<[^>]+>", "", t).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
