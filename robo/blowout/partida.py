"""BLOWOUT ENGINE - reconstrução da partida.

Lê as jogadas da ESPN (formato enxuto de fontes.enxugar) e responde, para qualquer instante: placar, quem está em quadra,
minutos, estatísticas e faltas de cada jogador e tempos pedidos. O MESMO código roda no treino (jogos antigos) e ao vivo,
para o modelo nunca ver um dado calculado de dois jeitos.

Jogada enxuta: [seq, periodo, relogio, tipo, texto, time, [jogadores], casa, fora, valor, fez_ponto, foi_arremesso, horario, tentou]
"""
import bisect

QUARTO, PRORROGACAO, REGULAR = 720.0, 300.0, 2880.0
SUBSTITUICAO, TEMPO, FIM_PERIODO = 584, 16, 412
DESAFIO = {213, 214, 215, 216, 277}
REVISAO = {278, 279, 280, 281}
REB_DEF, REB_OF = 155, 156
FALTAS = {22, 24, 32, 31, 36, 37, 40, 42, 43, 44, 45, 257}   # contam como falta pessoal
FORA_DE_QUADRA = {35, 28, 30, 33, 47, 517, SUBSTITUICAO, TEMPO, FIM_PERIODO, 402} | DESAFIO | REVISAO  # o jogador citado pode estar no banco


def segundos(relogio):
    """'11:46' -> 706.0 · '35.2' -> 35.2"""
    p = str(relogio or "0").split(":")
    try:
        return float(p[0]) * 60 + float(p[1]) if len(p) == 2 else float(p[0])
    except ValueError:
        return 0.0


def instante(periodo, relogio):
    """Segundos de jogo já disputados (0 a 2880; prorrogações vêm depois)."""
    s = relogio if isinstance(relogio, (int, float)) else segundos(relogio)
    if periodo <= 4:
        return (periodo - 1) * QUARTO + max(0.0, QUARTO - s)
    return REGULAR + (periodo - 5) * PRORROGACAO + max(0.0, PRORROGACAO - s)


def limite(periodo):
    """Instante em que o período termina."""
    return periodo * QUARTO if periodo <= 4 else REGULAR + (periodo - 4) * PRORROGACAO


class Partida:
    """box: [{"t": id_time, "j": [[id, nome, posição, titular, ...]]}] · casa: id do time da casa."""

    def __init__(self, jogadas, box, casa):
        self.casa = str(casa)
        self.times = [str(b["t"]) for b in box]
        self.fora = next((t for t in self.times if t != self.casa), None)
        self.time_de, self.nome, self.posicao, self.titular = {}, {}, {}, set()
        for b in box:
            for j in b["j"]:
                i = str(j[0])
                self.time_de[i], self.nome[i], self.posicao[i] = str(b["t"]), j[1], j[2] or ""
                if j[3]:
                    self.titular.add(i)
        self.erros = 0
        self._ler(jogadas)

    # ------------------------------------------------------------------ leitura
    def _ler(self, jogadas):
        self.pl, ult = [], 0.0
        for p in jogadas:
            t = max(ult, instante(p[1], p[2]))   # a ESPN às vezes insere jogada atrasada: o tempo nunca volta
            if t > limite(p[1]):
                t = limite(p[1])
            ult = t
            self.pl.append((t, p))
        quadra = {t: {i for i in self.titular if self.time_de[i] == t} for t in self.times}
        self.trechos = {i: [] for i in self.time_de}      # jogador -> [[entrou, saiu]]
        aberto = {i: 0.0 for t in self.times for i in quadra[t]}
        self.trocas = []                                  # (t, período, time, entra, sai)
        self.paradas = []                                 # (t, período, tipo, time)
        self.pontos, self.rebotes, self.assist, self.triplos, self.faltas = {}, {}, {}, {}, {}   # jogador -> [(t, valor)]
        self.placar = [(0.0, 0, 0)]
        self.fim = 0.0
        periodo = 1
        for n, (t, p) in enumerate(self.pl):
            tipo, time, js, casa, fora = p[3], str(p[5]) if p[5] else None, [str(x) for x in p[6]], p[7], p[8]
            if p[1] != periodo:
                periodo = p[1]
                self._virada(n, periodo, quadra, aberto)
            self.fim = max(self.fim, t)
            if casa is not None and fora is not None and (casa, fora) != self.placar[-1][1:]:
                self.placar.append((t, casa, fora))
            if tipo == SUBSTITUICAO and len(js) == 2:
                entra, sai = js
                tm = self.time_de.get(entra) or self.time_de.get(sai)
                if tm is None:
                    continue
                self._troca(t, periodo, tm, entra, sai, quadra, aberto)
                continue
            if tipo == TEMPO or tipo in DESAFIO or tipo in REVISAO:
                self.paradas.append((t, periodo, tipo, time))
            if not js:
                continue
            a = js[0]
            if p[10] and p[9]:
                self.pontos.setdefault(a, []).append((t, p[9]))
                if p[9] == 3:
                    self.triplos.setdefault(a, []).append((t, 1))
                if len(js) > 1 and "assists" in (p[4] or ""):
                    self.assist.setdefault(js[1], []).append((t, 1))
            if tipo in (REB_DEF, REB_OF):
                self.rebotes.setdefault(a, []).append((t, 1))
            if tipo in FALTAS:
                self.faltas.setdefault(a, []).append((t, 1))
            if tipo not in FORA_DE_QUADRA:
                tm = self.time_de.get(a)
                if tm and a not in quadra[tm] and len(quadra[tm]) < 5:
                    quadra[tm].add(a); aberto[a] = t
        self.quadra = {t: set(q) for t, q in quadra.items()}
        self.aberto = dict(aberto)
        for i, ini in aberto.items():
            self.trechos.setdefault(i, []).append([ini, None])   # ainda em quadra na última jogada lida

    def _troca(self, t, periodo, tm, entra, sai, quadra, aberto):
        q = quadra.setdefault(tm, set())
        if entra in q and sai not in q:
            return                                        # troca repetida na lista
        if sai in q:
            q.discard(sai)
            self.trechos.setdefault(sai, []).append([aberto.pop(sai, t), t])
        else:
            self.erros += 1
        if entra not in q:
            q.add(entra); aberto[entra] = t
        self.trocas.append((t, periodo, tm, entra, sai))
        while len(q) > 5:                                 # sobrou alguém: sai quem está há mais tempo sem agir
            extra = min((i for i in q if i != entra), key=lambda i: aberto.get(i, 0))
            q.discard(extra); self.trechos.setdefault(extra, []).append([aberto.pop(extra, t), t]); self.erros += 1

    def _virada(self, n, periodo, quadra, aberto):
        """Começo de período: confere quem está em quadra. Quem age (ou é trocado) antes de entrar já estava lá."""
        ini = limite(periodo) - (QUARTO if periodo <= 4 else PRORROGACAO)
        comeco, entrou, saiu = {t: [] for t in self.times}, set(), set()
        previsto = {t: set(quadra.get(t, ())) for t in self.times}
        for t, p in self.pl[n:]:
            if p[1] != periodo:
                break
            js = [str(x) for x in p[6]]
            if p[3] == SUBSTITUICAO and len(js) == 2:
                if t <= ini + 0.5:                        # troca feita no intervalo: já vem na lista
                    tm = self.time_de.get(js[0])
                    if tm and js[1] in previsto[tm]:
                        previsto[tm].discard(js[1]); previsto[tm].add(js[0]); entrou.add(js[0]); saiu.add(js[1])
                        continue
                if js[1] not in entrou and js[1] not in saiu and js[1] in self.time_de:
                    c = comeco[self.time_de[js[1]]]
                    if js[1] not in c:
                        c.append(js[1])
                entrou.add(js[0]); saiu.add(js[1])
            elif p[3] not in FORA_DE_QUADRA:
                for i in js:
                    if i in self.time_de and i not in entrou and i not in saiu:
                        c = comeco[self.time_de[i]]
                        if i not in c:
                            c.append(i)
        for tm in self.times:
            faltando = [i for i in comeco[tm][:5] if i not in previsto[tm]]
            if not faltando:
                continue
            self.erros += len(faltando)
            sobra = [i for i in previsto[tm] if i not in comeco[tm]]
            for i in faltando:
                if len(quadra[tm]) >= 5 and sobra:
                    s = sobra.pop()
                    if s in quadra[tm]:
                        quadra[tm].discard(s); self.trechos.setdefault(s, []).append([aberto.pop(s, ini), ini])
                        self.trocas.append((ini, periodo, tm, i, s))
                if len(quadra[tm]) < 5:
                    quadra[tm].add(i); aberto[i] = ini

    # ------------------------------------------------------------------ consultas
    def corrigir_quadra(self, ativos, t):
        """Ao vivo a ESPN diz quem está em quadra agora: se a lista vier completa (5 e 5), ela manda."""
        por = {tm: {i for i in ativos if self.time_de.get(i) == tm} for tm in self.times}
        if any(len(v) != 5 for v in por.values()):
            return False
        for tm, q in por.items():
            for i in list(self.quadra.get(tm, ())):
                if i not in q:
                    for tr in self.trechos.get(i, []):
                        if tr[1] is None:
                            tr[1] = t
            for i in q:
                if i not in self.quadra.get(tm, ()):
                    self.trechos.setdefault(i, []).append([t, None])
            self.quadra[tm] = set(q)
        return True

    def em_quadra(self, i, t):
        """O jogador estava em quadra logo DEPOIS do instante t?"""
        return any(a <= t and (b is None or b > t) for a, b in self.trechos.get(i, ()))

    def jogado(self, i, t0, t1):
        """Segundos em quadra entre dois instantes."""
        s = 0.0
        for a, b in self.trechos.get(i, ()):
            b = self.fim if b is None else b
            s += max(0.0, min(b, t1) - max(a, t0))
        return s

    def depois(self, i, t):
        """O que o jogador fez depois do instante t: estava em quadra? quando saiu (None: ficou até o fim)? voltou? quantos minutos jogou?"""
        tr = []
        for a, b in sorted((a, self.fim if b is None else b) for a, b in self.trechos.get(i, ())):
            if tr and a - tr[-1][1] < 1:                      # saiu e entrou na mesma bola morta: não conta como saída
                tr[-1][1] = max(b, tr[-1][1])
            else:
                tr.append([a, b])
        tr = [x for x in tr if x[1] > t]
        dentro = bool(tr) and tr[0][0] <= t
        return {"estava": dentro, "saiu": round(tr[0][1]) if dentro and tr[0][1] < self.fim - 1 else None, "voltou": len(tr) > int(dentro), "jogou": round(self.jogado(i, t, self.fim) / 60, 1)}

    @staticmethod
    def _soma(lst, t):
        return sum(v for q, v in lst if q <= t)

    def stat(self, i, t):
        """(pontos, rebotes, assistências, cestas de 3, faltas) até o instante t."""
        return tuple(self._soma(d.get(i, ()), t) for d in (self.pontos, self.rebotes, self.assist, self.triplos, self.faltas))

    def ultimos(self, i, t, n=3):
        """Os últimos lances do jogador até t, do mais novo para o mais velho: [segundos de jogo atrás, estatística, quanto]. Lances livres seguidos contam juntos."""
        ev = {}
        for s, d in (("pts", self.pontos), ("reb", self.rebotes), ("ast", self.assist)):
            for q, v in d.get(i, ()):
                if q <= t:
                    ev[(q, s)] = ev.get((q, s), 0) + v
        return [[round(t - q), s, v] for (q, s), v in sorted(ev.items(), key=lambda z: -z[0][0])[:n]]

    def margem(self, t):
        """Placar (casa, fora) no instante t."""
        k = bisect.bisect_right(self.placar, (t, 10 ** 6, 10 ** 6)) - 1
        return self.placar[k][1], self.placar[k][2]

    def tempos_usados(self, tm, t):
        """Tempos já gastos pelo time até t. Desafio perdido já aparece como tempo; desafio ganho devolve o que foi pedido junto."""
        ped = [q for q, _, tipo, x in self.paradas if q <= t and x == tm and tipo == TEMPO]
        volta = sum(1 for q, _, tipo, x in self.paradas if q <= t and x == tm and tipo == 215 and any(abs(q - z) < 1 for z in ped))
        return len(ped) - volta
