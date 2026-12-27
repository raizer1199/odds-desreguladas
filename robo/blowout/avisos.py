"""BLOWOUT ENGINE - mensagens do Telegram (Telegram Bot API oficial) e webhook opcional.

O motor só ENVIA. O Telegram deixa um único programa ler os botões do bot, e esse programa é o EV+: ele repassa o toque para a caixa de recados
privada, e o motor registra a entrada e atualiza a mensagem. Botão registra, não aposta: a aposta é sempre a pessoa quem faz no site da casa.

A fila guarda o que ainda não foi entregue: se o Telegram falhar ou o motor cair, a mensagem sai depois e nunca sai duas vezes."""
import hashlib, hmac, json, time, urllib.error, urllib.request

ABAS = {"pts": "Pontos", "tri": "3 Pontos", "reb": "Rebotes", "ast": "Assistências"}


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def num(v, c=1):
    s = f"{v:.{c}f}".replace(".", ",")
    return s[:-2] if c == 1 and s.endswith(",0") else s


def pct(v):
    return f"{v * 100:.0f}%"


def reais(v):
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def onde(s):
    return f"Especiais de Jogadores → {ABAS.get(s['stats'], 'Combos')} → {esc(s['nome'])} → coluna Menos"


def exposto(u, cfg):
    v = cfg.get("valor_unidade") or 0
    return f"{num(u, 2).rstrip('0').rstrip(',')} unidade{'s' if u > 1 else ''}" + (f" = {reais(u * v)}" if v else "")


CAB = "🧨 <b>BLOWOUT ENGINE</b>"


def modo(cfg):
    return "\n🔬 <i>Modo observação: método ainda em prova com odds reais.</i>" if cfg.get("modo") == "observacao" else ""


def sinal(s, jogo, link, cfg):
    q, r = s["quando"].split(", ") if ", " in s["quando"] else (s["quando"], "")
    L = [f"{CAB} · Under {s['classe'].lower()}", "",
         f"<b>{esc(s['nome'])}</b> ({esc(jogo['ab'].get(s['time'], ''))}, {s['lado']})",
         f"<b>Menos de {num(s['linha'])} {esc(s['mercado'])}</b> @ <b>{num(s['odd'], 2)}</b> · {esc(s['casa'])}", "",
         f"Jogo: {esc(jogo['nome'])}", f"Placar: {jogo['placar_txt']} (diferença {s['dif']})", f"Quarto: {q}" + (f" · Relógio: {r}" if r else ""),
         f"Estatística atual: {num(s['feito'])} · Minutos jogados: {num(s['min'])}",
         f"Minutos restantes projetados: <b>{num(s['resta'])}</b> (jogo parelho: {num(s['resta_normal'])})"]
    if s["em_quadra"] and s.get("sai"):
        L.append(f"Chance de ser substituído: {pct(s['sai']['3'])} em 3 min · {pct(s['sai']['5'])} em 5 min · não voltar mais: {pct(s['fica_fora'])}")
    else:
        L.append(f"Está no banco · chance de voltar: {pct(s.get('volta') or 0)}")
    L += [f"Chance estimada de Under: <b>{pct(s['p'])}</b>" + (f" (modelo {pct(s['p_modelo'])}, casa {pct(s['p_casa'])})" if s.get("p_modelo", s["p"]) != s["p"] else f" (a casa paga como se fosse {pct(s['p_casa'])})"), f"Vale até a odd <b>{num(s['odd_min'], 2)}</b>", "", "<b>Motivos</b>"]
    L += ["• " + esc(m) for m in s["motivos"][:4]] + ["<b>Riscos</b>"] + ["• " + esc(m) for m in s["riscos"][:3]]
    L += ["", f"Tipo: individual · {exposto(cfg['unidade_ind'], cfg)}", "Mercado: 🟢 Disponível", f'👉 <a href="{esc(link)}">Abrir a partida na {esc(s["casa"])}</a>', "↳ " + onde(s)]
    return "\n".join(L) + modo(cfg)


def multipla(m, jogos, link, cfg):
    L = [f"{CAB} · Múltipla complementar", ""]
    for s in m["sel"]:
        L.append(f"• <b>{esc(s['jogador'])}</b> menos de {num(s['linha'])} {esc(s['mercado'])} @ {num(s['odd'], 2)} <i>({esc(jogos[s['jogo']]['nome'])})</i>")
    L += ["", f"Chance conjunta estimada: <b>{pct(m['p'])}</b> (já conta que dependem do mesmo blowout)" if m["mesma"] else f"Chance conjunta estimada: <b>{pct(m['p'])}</b>"]
    if m["mesma"]:
        L += [f"Mesma partida: monte em <b>Criar Aposta</b>. A casa calcula a odd (o produto simples daria {num(m['odd_produto'], 2)}).", f"Só vale com odd <b>{num(m['odd_min'], 2)} ou mais</b>"]
    else:
        L.append(f"Odd combinada: <b>{num(m['odd'], 2)}</b> · só vale com <b>{num(m['odd_min'], 2)} ou mais</b>")
    L += [f"Tipo: múltipla · {exposto(cfg['unidade_mult'], cfg)}", f'👉 <a href="{esc(link)}">Abrir na {esc(m["casa"])}</a>']
    return "\n".join(L) + modo(cfg)


def voltou(minutos):
    t = f"{minutos:.0f} minutos" if minutos < 120 else f"{minutos / 60:.0f} horas"
    return f"{CAB} · 🛡️ De volta\nO motor ficou {t} fora do ar e já voltou sozinho, do ponto em que parou."


def robo_parado(minutos, rodando):
    """O motor também olha o robô das odds (EV+), que é outro trabalhador."""
    t = f"🛡️ <b>Vigia</b> · Robô das odds\nEle estava há {minutos:.0f} minutos sem gravar nada. "
    return t + ("A execução dele ainda aparece ligada, então deixei outra na fila. Se ele não voltar em 1 hora, me chame no Claude." if rodando else "Já religuei; volta em até 3 minutos.")


def ligado(cfg):
    return "\n".join([f"{CAB} · Ligado", "", "O motor está na nuvem e acompanha todas as partidas da NBA sozinho, mesmo com o PC desligado.",
                      "Ele só manda mensagem quando um under passa em todos os critérios. Em muitas noites não vai aparecer nenhum.",
                      "As entradas prontas ficam na aba Blowout do site. A aposta é sempre você quem faz."]) + modo(cfg)


def caiu(texto, s):
    """o alerta original ganha um aviso no topo (sem mandar mensagem nova)"""
    h = time.strftime("%H:%M", time.gmtime(s["caiu"] - 3 * 3600))
    ic = "🔴 Encerrado" if "encerrado" in s["motivo_queda"] or "batida" in s["motivo_queda"] else "🟡 Suspenso" if "suspenso" in s["motivo_queda"] else "⚪ Perdeu a validade"
    return f"⛔ <b>NÃO VALE MAIS</b> (às {h}: {esc(s['motivo_queda'])})\n" + texto.replace("Mercado: 🟢 Disponível", f"Mercado: {ic}")


def depois(d, previsto, quando=""):
    """Em uma frase, o que aconteceu com o jogador depois do aviso. d: Partida.depois(); quando: relógio da saída."""
    if d["estava"]:
        t = f"saiu ({quando}) e {'voltou' if d['voltou'] else 'não voltou'}" if d["saiu"] is not None else "ficou em quadra até o fim"
    else:
        t = "voltou do banco" if d["voltou"] else "não saiu mais do banco"
    return f"{t}; jogou mais {num(d['jogou'])} min (previsto {num(previsto)})"


def resultado(linhas, exp, cfg):
    L = [f"{CAB} · Resultado da partida", ""] + linhas + ["", f"Dia: individuais {num(exp['individuais']['lucro'], 2)}u ({exp['individuais']['ganhou']}✅ {exp['individuais']['perdeu']}❌) · múltiplas {num(exp['multiplas']['lucro'], 2)}u ({exp['multiplas']['ganhou']}✅ {exp['multiplas']['perdeu']}❌)"]
    return "\n".join(L) + modo(cfg)


def teclado(eid, link, casa, estado="", texto=""):
    """Botões de cada aviso, conforme a situação da entrada. O toque volta como bl|c (apostei), bl|d (não vou) ou bl|r (desfazer)."""
    L = [[(f"👉 Abrir na {casa}", link)]] if link.startswith("https://") else []
    if estado == "confirmada":
        L.append([(f"✅ Registrada: {texto}", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    elif estado == "descartada":
        L.append([("✖️ Fora", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    else:
        L.append([("✅ Já apostei", f"bl|c|{eid}"), ("✖️ Não vou", f"bl|d|{eid}")])
    return [[b for b in l if len(b[1].encode()) <= 64 or b[1].startswith("https://")] for l in L]      # limite do Telegram


def _botoes(linhas):
    return {"inline_keyboard": [[{"text": t, "url" if u.startswith("https://") else "callback_data": u} for t, u in l] for l in linhas if l]}


class Telegram:
    def __init__(self, token, chat, fila=None, api="https://api.telegram.org"):
        self.token, self.chat, self.api = token, chat, api
        self.fila = fila if fila is not None else []          # [{id, metodo, dados, tent, depois}]
        self.ids = {}                                          # id do aviso -> message_id
        self.erro, self.n = "", 0                              # n: entregues desde que ligou

    def por(self, aid, texto, botao=None, editar=None, silencio=False):
        """Coloca na fila. editar: id de um aviso já enviado, para alterar o texto em vez de mandar outro."""
        if any(f["id"] == aid for f in self.fila) or (not editar and aid in self.ids):
            return
        d = {"chat_id": self.chat, "text": texto[:4090], "parse_mode": "HTML", "disable_web_page_preview": True}
        if silencio:
            d["disable_notification"] = True
        if botao:
            d["reply_markup"] = _botoes(botao)
        self.fila.append({"id": aid, "editar": editar, "dados": d, "tent": 0, "depois": 0, "t": time.time()})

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
            if agora - f["t"] > 900:                           # aviso ao vivo com mais de 15 min não serve mais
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
