"""BLOWOUT ENGINE - mensagens do Telegram (Telegram Bot API oficial) e webhook opcional.

O motor só ENVIA. O Telegram deixa um único programa ler os botões do bot, e esse programa é o EV+: ele repassa o toque para a caixa de recados
privada, e o motor registra a entrada e atualiza a mensagem. Botão registra, não aposta: a aposta é sempre a pessoa quem faz no site da casa.

A fila guarda o que ainda não foi entregue: se o Telegram falhar ou o motor cair, a mensagem sai depois e nunca sai duas vezes."""
import hashlib, hmac, json, time, urllib.error, urllib.request

from . import conferencia as conf, unidades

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


def uni(u, sinal=False):
    """1 -> 1u · 0.5 -> 0,5u · com sinal: +3,2u"""
    s = f"{abs(u):.2f}".replace(".", ",").rstrip("0").rstrip(",")
    return ("−" if u < -.004 else "+" if sinal and u > .004 else "") + s + "u"


CAB = "🧨 <b>BLOWOUT</b>"


TITULO = {"nova": "🧨 <b>{n}ª múltipla</b>", "refeita": "🔁 <b>Refaça: {n}ª múltipla</b>", "igual": "🔁 <b>Repita igual: {n}ª múltipla</b>", "outra": "🔁 <b>Mais uma: {n}ª múltipla</b>"}


def quanto(u, cfg):
    """R$ quando a pessoa disse quanto vale a unidade; senão, unidades"""
    v = cfg.get("valor_unidade") or 0
    return reais(u * v) if v else uni(u)


def entrada(m, jogo, perde, cfg):
    """A ÚNICA mensagem de uma entrada, só com o que se usa para montar a aposta: odd, valor e as seleções por mercado (pontos, assistências, rebotes,
    cestas de 3). O alvo marca quem vai também como individual. O motivo, as chances e o resto ficam no site."""
    por = {}
    for s in m["lista"]:
        por.setdefault(s["stats"], []).append(s)
    L = [TITULO.get(m.get("como"), TITULO["nova"]).format(n=m["vez"]), f"{esc(jogo)}, {esc(m['quando'].replace(', ', ' '))}", "", f"Odd <b>{num(m['odd'], 2)}</b>, aposte <b>{quanto(m['unidades'], cfg)}</b>"]
    for k in [*(k for k in ("pts", "ast", "reb", "tri") if k in por), *(k for k in por if k not in MERCADO)]:
        n = MERCADO.get(k, esc(por[k][0]["mercado"]))
        L += ["", f"<b>{n[:1].upper() + n[1:]}</b>"] + [f"{esc(s['jogador'])} menos <b>{num(s['linha'])}</b>" + (f" 🎯 {num(s['odd'], 2)}" if s.get("so") and m["junto"] else "") for s in por[k]]
    return "\n".join(L + (["", f"🎯 faça também individual, <b>{quanto(cfg['unidade_ind'], cfg)}</b>" + (" cada" if len(m["junto"]) > 1 else "")] if m["junto"] else []))


def desisti(jogo, time, x, n, volta=0):
    """O jogo apertou depois da 1ª múltipla. x: (maior vantagem, para quanto caiu, quando)."""
    return f"🛑 <b>Não refaça mais</b>\n{esc(jogo)}\n" + (f"A vantagem caiu de {x[0]} para {x[1]}." if x[1] > 0 else f"{esc(time)} perdia por {x[0]} e já encostou.") + ("\nSe reabrir, eu aviso." if volta else "")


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
    return f"⛔ <b>Já passou, não entre</b>\n{esc(motivo[:1].upper() + motivo[1:])}.\n\n" + texto


def depois(d, previsto, quando=""):
    """Em uma frase, o que aconteceu com o jogador depois do aviso. d: Partida.depois(); quando: relógio da saída."""
    if d["estava"]:
        t = f"saiu ({quando}) e {'voltou' if d['voltou'] else 'não voltou'}" if d["saiu"] is not None else "ficou em quadra até o fim"
    else:
        t = "voltou do banco" if d["voltou"] else "não saiu mais do banco"
    return f"{t}; jogou mais {num(d['jogou'])} min (previsto {num(previsto)})"


ICONE = {"ganhou": "✅", "perdeu": "❌"}


def resultado(placar, ind, mul, jogo, suas=None, cfg=None):
    """Fim de uma partida em que houve entrada. jogo: resultado em unidades de tudo o que foi avisado; suas: só o que a pessoa registrou."""
    v = (cfg or {}).get("valor_unidade") or 0
    din = lambda u: ("+" if u > .004 else "−" if u < -.004 else "") + reais(abs(u) * v) if v else uni(u, True)
    L = [f"🏁 <b>{esc(placar)}</b>", ""] + [f"{ICONE.get(e['res'], '➖')} {e['vez']}ª múltipla" + (f", odd {num(e['odd'], 2)}" if e["res"] == "ganhou" else f", {sum(q.get('res') == 'ganhou' for q in e['lista'])} de {len(e['lista'])}") for e in mul]
    if ind:
        L += [f"🎯 Individuais: {sum(e['res'] == 'ganhou' for e in ind)} de {sum(e['res'] in ('ganhou', 'perdeu') for e in ind)}"]
    return "\n".join(L + ["", f"Suas apostas: <b>{din(suas)}</b>" if suas is not None else f"Se fizesse tudo: <b>{din(jogo)}</b>"])


def fechamento(dia, suas, todas, sem, desde=None, cfg=None):
    """O fechamento da noite. suas: entradas confirmadas pela pessoa (odd e valor dela) que já têm resultado; todas: tudo o que foi avisado; sem: avisos sem resposta.
    desde: (data, confirmadas de sempre). Sem nada confirmado, mostra quanto daria fazendo tudo e diz isso no título: nunca mistura aviso com aposta feita."""
    v = (cfg or {}).get("valor_unidade") or 0
    din = lambda u: ("+" if u > .004 else "−" if u < -.004 else "") + reais(abs(u) * v) if v else uni(u, True)
    fim = lambda l: [e for e in l if e.get("res") in ("ganhou", "perdeu")]; soma = lambda l: sum(unidades.lucro(e) for e in l); so = lambda l, k: [e for e in l if e["tipo"] == k]
    placar = lambda l: f"{sum(e['res'] == 'ganhou' for e in fim(l))} green, {sum(e['res'] == 'perdeu' for e in fim(l))} red"
    l = suas or todas; L = [f"📊 <b>Blowout, {dia}</b>", "Suas apostas confirmadas" if suas else "Você não confirmou nenhuma. Fazendo tudo o que avisei, daria:", "", f"<b>{din(soma(l))}</b>, {placar(l)}", f"Apostado: {quanto(sum(e['unidades'] for e in fim(l)), cfg or {})}", ""]
    for e in sorted(l, key=lambda e: e["t"])[:30]:
        n = f"{e['vez']}ª múltipla{' ' + esc(e['times'][0]) if e.get('times') else ''}, {len(e['lista'])} seleções" if e["tipo"] == "multipla" else f"{esc(e['jogador'])} menos de {num(e.get('minha_linha', e['linha']))} {MERCADO.get(e['stats'], esc(e['mercado']))}"
        L.append(f"{ICONE.get(e['res'], '➖')} {n} @{num(e['odd'], 2)}: {din(unidades.lucro(e))}")
    if len(l) > 30:
        L.append(f"e mais {len(l) - 30}")
    L += ["", f"Individuais: {din(soma(so(l, 'individual')))} ({placar(so(l, 'individual'))})", f"Múltiplas: {din(soma(so(l, 'multipla')))} ({placar(so(l, 'multipla'))})"]
    if suas:
        L += ["", f"Se fizesse tudo o que avisei: {din(soma(todas))}"]
        if sem:
            L.append(f"⚠️ {sem} {'aviso sem resposta, fora' if sem == 1 else 'avisos sem resposta, fora'} da conta. Fez? Toque em ✅ na mensagem dele")
        if desde and len(desde[1]) > len(suas):
            L.append(f"Desde {desde[0]}: <b>{din(soma(desde[1]))}</b>, {placar(desde[1])}")
    elif todas:
        L += ["", "Toque em ✅ Fiz nas mensagens das entradas que você fizer: aí a conta passa a ser a sua"]
    return "\n".join(L)


def conferencia(dia, C, todas=()):
    """A conferência da noite: cada jogo com o veredito, por que entrou ou não, e o que não bateu. C: as da noite; todas: as já guardadas, para o total."""
    ordem = {"poupou": 0, "segurou": 1, "apertou": 2, "nao": 3}; ic = {"poupou": "🟢", "segurou": "🟡", "apertou": "🟠"}
    C = sorted(C, key=lambda x: (ordem[x["tipo"]], -x["maior"])); b = [x for x in C if x["tipo"] == "poupou"]; nao = [x for x in C if x["tipo"] == "nao"]
    L = [f"🔎 <b>Conferência dos jogos, {dia}</b>", f"Blowout com titulares poupados: <b>{len(b)} de {len(C)}</b> " + ("jogo" if len(C) == 1 else "jogos"), ""]
    for x in C[:len(C) - len(nao)]:
        bl = [f"{ic[x['tipo']]} <b>{esc(x['placar'])}</b>", esc(x["titulo"]), *("• " + esc(z) for z in x["frases"]), ""]
        if sum(map(len, L + bl)) > 3300:                       # o Telegram corta em 4096: o resto fica no site
            L += ["Os outros jogos estão no site, em Resultados", ""]; break
        L += bl
    if nao:
        L += [("⚪ Sem blowout: " if len(C) > len(nao) else "⚪ Noite sem blowout, nada para forçar: ") + "; ".join(esc(x["placar"]) for x in nao), ""]
    t = conf.balanco(todas)
    if t["jogos"] > len(C) and t["blowouts"]:
        L += [f"Desde o começo: {t['blowouts']} {'blowout' if t['blowouts'] == 1 else 'blowouts'} em {t['jogos']} jogos, entrada em {t['com']}, acertou em {t['acertou']}"]
    return "\n".join(L).strip()


def teclado(eid, link, casa, estado="", texto="", tudo=False, vou=False):
    """Botões de cada aviso, conforme a situação da entrada. O toque volta como bl|c (apostei), bl|d (não vou), bl|v (vou fazer: fica pendente) ou bl|r (desfazer).
    tudo: o toque vale para a múltipla e para as individuais da mesma mensagem."""
    L = [[(f"👉 Abrir na {casa}", link)]] if link.startswith("https://") else []
    if estado == "confirmada":
        L.append([(f"✅ Registrada: {texto}", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    elif estado == "descartada":
        L.append([("✖️ Fora", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
    else:
        L.append([("✅ Fiz tudo" if tudo else "✅ Fiz", f"bl|c|{eid}"), ("✖️ Não fiz", f"bl|d|{eid}")])
        if vou:
            L.append([("👀 Pendente", "ok"), ("↩️ Desfazer", f"bl|r|{eid}")])
        elif estado != "expirada":                             # a que já passou não tem mais o que fazer depois
            L.append([("👀 Vou fazer", f"bl|v|{eid}")])
    return [[b for b in l if len(b[1].encode()) <= 64 or b[1].startswith("https://")] for l in L]      # limite do Telegram


def pendente(texto):
    """o aviso marcado com 👀 Vou fazer: só anotação da pessoa, não conta como aposta"""
    return f"👀 <b>Pendente: você marcou que vai fazer</b>\n\n{texto}"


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

    def reescrever(self, editar, texto, linhas):
        """Muda o texto e os botões de um aviso já enviado (👀 Vou fazer, e a volta). Vale o último pedido."""
        self.fila = [f for f in self.fila if f["id"] not in (f"{editar}|texto", f"{editar}|botoes")]
        self.por(f"{editar}|texto", texto, linhas, editar=editar)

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
                if e.code == 400 and f["editar"] and "not modified" in str(corpo.get("description")):      # toque repetido: a mensagem já está como deveria
                    self.fila.remove(f); self.erro = ""; continue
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
