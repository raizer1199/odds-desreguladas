"""BLOWOUT ENGINE - o aviso de TESTE: jogo, jogadores e odds inventados, para a pessoa experimentar os botões do Telegram e a tela Ao vivo.

Usa a mesma mensagem, os mesmos botões, a mesma caixa de recados e o mesmo painel de um aviso real, mas fica FORA da lista de entradas:
não conta no saldo, no resultado, no estudo, na conferência, no fechamento da noite nem no webhook. Tudo nele diz que é teste, não leva para a casa e some sozinho."""
from . import metodo

DURA = 45 * 60                                                # segundos até sair da tela
AVISO = "🧪 <b>TESTE, não aposte</b>\nJogo, jogadores e odds inventados.\n\n"
FIM = "🧪 <b>Teste encerrado</b>\nEra um aviso inventado, só para experimentar os botões. Não contou em nada."
SEL = [("1", "Jogador Um", "pts", "Pontos", 14.5, 1.87, .62, 9, True), ("2", "Jogador Dois", "pts", "Pontos", 11.5, 1.83, .60, 7, False),
       ("2", "Jogador Dois", "reb", "Rebotes", 6.5, 1.90, .61, 4, True), ("3", "Jogador Três", "ast", "Assistências", 4.5, 1.80, .60, 2, False)]


def montar(ag, dia, cfg, casa):
    jid = f"TESTE{round(ag)}"; mid = f"MT-{round(ag)}"
    times = [{"id": "t1", "ab": "VER", "nome": "Teste Verde", "casa": True, "pts": 84, "rec": ""}, {"id": "t2", "ab": "AZU", "nome": "Teste Azul", "casa": False, "pts": 69, "rec": ""}]
    nome, quando = "Teste Azul x Teste Verde", "3º quarto, 2:10"
    base = {"teste": True, "estado": "preparada", "t": round(ag), "dia": dia, "jogos": [jid], "partida": nome, "times": ["AZU"], "casa": casa, "link": "", "quando": quando, "dif": 15, "q": metodo.FIM_3Q - 130}
    lista = [{"id": i, "jogador": n, "stats": s, "mercado": me, "linha": l, "odd": o, "p": p, "feito": f, "var": ["minutagem", ""], "so": so, "jogo": jid} for i, n, s, me, l, o, p, f, so in SEL]
    ind = [{**base, "id": f"{mid}|{s['id']}", "tipo": "individual", "unidades": cfg["unidade_ind"], "ids": [s["id"]], "de": mid, **{k: s[k] for k in ("jogador", "mercado", "stats", "linha", "odd", "p", "var")}} for s in lista if s["so"]] if cfg["unidade_ind"] > 0 else []
    pares = [(s["id"], s["odd"]) for s in lista]
    m = {**base, "id": mid, "tipo": "multipla", "vez": 1, "como": "nova", "subiu": [], "joga": .6, "unidades": cfg["unidade_mult"], "ids": sorted({s["id"] for s in lista}), "junto": [e["id"] for e in ind], "cobrir": [e["ids"][0] for e in ind], "mesma": True,
         "odd": round(metodo.odd_junta(pares, cfg), 2), "p": round(metodo.chance_junta([(s["id"], s["p"]) for s in lista], cfg), 4), "porque": "aviso de teste", "pesos": {"favor": [], "contra": []}, "pausa": "", "lista": lista}
    jogo = {"id": jid, "teste": True, "inicio": "", "situacao": "in", "detalhe": "", "periodo": 3, "relogio": "2:10", "nome": nome, "curto": "AZU x VER", "times": times, "lido": round(ag), "erro": "", "segura": "", "casas": [], "fluxo": [0, 2, 5, 8, 9, 11, 12, 15]}
    return {"t": round(ag), "jogo": jogo, "entradas": [m, *ind]}
