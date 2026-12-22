import os
import logging
import requests
import math
import json
import html
import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from scipy.stats import poisson
from flask import Flask
import telebot

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("Tactics28ProInteractive")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ODDS_API_KEY = os.getenv("ODDS_API_KEY")
API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY")
API_BASKETBALL_KEY = os.getenv("API_BASKETBALL_KEY") or API_FOOTBALL_KEY

if not TELEGRAM_TOKEN or not ODDS_API_KEY:
    logger.error("❌ ERRO CRÍTICO: TELEGRAM_TOKEN ou ODDS_API_KEY em falta nas variáveis de ambiente!")

bot = telebot.TeleBot(TELEGRAM_TOKEN)
app = Flask(__name__)

HISTORICO_FILE = "historico_apostas.json"

def carregar_historico():
    if os.path.exists(HISTORICO_FILE):
        try:
            with open(HISTORICO_FILE, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    return []
                return json.loads(content)
        except Exception as e:
            logger.warning(f"⚠️ Aviso ao carregar histórico: {e}")
            return []
    return []

def _guardar_historico_github(conteudo):
    """Grava o histórico no repo via API (sobrevive a cancelamentos do job)."""
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPOSITORY")
    if not token or not repo:
        return
    try:
        import base64 as _b64
        url = f"https://api.github.com/repos/{repo}/contents/historico_apostas.json"
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        atual = requests.get(url, headers=headers, timeout=10)
        sha = atual.json().get("sha") if atual.status_code == 200 else None
        corpo = {"message": "Atualizar histórico de apostas [skip ci]",
                 "content": _b64.b64encode(conteudo.encode("utf-8")).decode()}
        if sha:
            corpo["sha"] = sha
        res = requests.put(url, headers=headers, json=corpo, timeout=10)
        if res.status_code not in (200, 201):
            logger.warning(f"⚠️ Guardar histórico no GitHub: HTTP {res.status_code}")
    except Exception as e:
        logger.warning(f"⚠️ Guardar histórico no GitHub: {e}")

def guardar_historico(historico):
    try:
        unicos = {}
        for item in historico:
            unicos[item["id"]] = item
        conteudo = json.dumps(list(unicos.values()), indent=4, ensure_ascii=False)
        with open(HISTORICO_FILE, "w", encoding="utf-8") as f:
            f.write(conteudo)
        _guardar_historico_github(conteudo)
    except Exception as e:
        logger.error(f"❌ Erro ao guardar histórico: {e}")

@app.route('/')
def home():
    return "Tactics28Pro Bot está online a 24/7 com comandos interativos! 🚀"

LIGAS_API_FOOTBALL = {
    "soccer_epl": 39,
    "soccer_spain_la_liga": 140,
    "soccer_italy_serie_a": 135,
    "soccer_germany_bundesliga": 78,
    "soccer_france_ligue_one": 61,
    "soccer_portugal_primeira_liga": 94,
    "soccer_uefa_champs_league": 2,
    "soccer_uefa_europa_league": 3,
    "soccer_saudi_arabia_pro_league": 307,
    "soccer_italy_coppa_italia": 137,
    "soccer_spain_copa_del_rey": 143,
    "soccer_england_efl_cup": 48,
    "soccer_fa_cup": 45,
    "soccer_netherlands_eredivisie": 88,
    "soccer_belgium_first_div": 144,
    "soccer_turkey_super_league": 203,
    "soccer_spl": 179,
    "soccer_uefa_europa_conference_league": 848,
}

LIGAS_BASKET = {
    "basketball_nba": "NBA",
    "basketball_euroleague": "Euroliga",
}

LIGAS_API_BASKETBALL = {
    "basketball_nba": 12,
    "basketball_euroleague": 120,
}

LIGAS = {
    "Premier League 🏴󠁧󠁢󠁥󠁮󠁧󠁿": "soccer_epl",
    "La Liga 🇪🇸": "soccer_spain_la_liga",
    "Serie A 🇮🇹": "soccer_italy_serie_a",
    "Bundesliga 🇩🇪": "soccer_germany_bundesliga",
    "Ligue 1 🇫🇷": "soccer_france_ligue_one",
    "Portugal Primeira 🇵🇹": "soccer_portugal_primeira_liga",
    "Champions League 🇪🇺": "soccer_uefa_champs_league",
    "Europa League 🇪🇺": "soccer_uefa_europa_league",
    "Saudi Pro League 🇸🇦": "soccer_saudi_arabia_pro_league",
    "Coppa Italia 🇮🇹": "soccer_italy_coppa_italia",
    "Copa del Rey 🇪🇸": "soccer_spain_copa_del_rey",
    "EFL Cup 🏴󠁧󠁢󠁥󠁮󠁧󠁿": "soccer_england_efl_cup",
    "FA Cup 🏴󠁧󠁢󠁥󠁮󠁧󠁿": "soccer_fa_cup",
    "Eredivisie 🇳🇱": "soccer_netherlands_eredivisie",
    "Bélgica Pro League 🇧🇪": "soccer_belgium_first_div",
    "Turquia Süper Lig 🇹🇷": "soccer_turkey_super_league",
    "Escócia Premiership 🏴󠁧󠁢󠁳󠁣󠁴󠁿": "soccer_spl",
    "Conference League 🇪🇺": "soccer_uefa_europa_conference_league"
}

# Ligas só via API-Football (não existem na The Odds API): nome -> (pesquisa, país)
LIGAS_EXTRA_API = {
    "Portugal Segunda 🇵🇹": ("Segunda Liga", "Portugal"),
    "Marrocos Botola Pro 🇲🇦": ("Botola Pro", "Morocco"),
    "Taça da Grécia 🇬🇷": ("Greek Cup", "Greece"),
}
_ids_extra_cache = {}
def _ids_ligas_extra():
    if _ids_extra_cache:
        return _ids_extra_cache
    for nome, (pesquisa, pais) in LIGAS_EXTRA_API.items():
        resp = _api_football("leagues", {"search": pesquisa}) or []
        for item in resp:
            liga = item.get("league", {})
            if (item.get("country", {}).get("name") == pais
                    and pesquisa.lower() in liga.get("name", "").lower()):
                _ids_extra_cache[liga["id"]] = nome
                logger.info(f"➕ Liga extra {nome}: id API-Football {liga['id']} ({liga.get('name')})")
                break
        else:
            logger.warning(f"⚠️ Liga extra não encontrada na API-Football: {nome} ({pesquisa}/{pais})")
    return _ids_extra_cache

class ContextualEngine:
    @staticmethod
    def calcular_fator_calendario(commence_time_str: str) -> float:
        try:
            dt = datetime.fromisoformat(commence_time_str.replace("Z", "+00:00"))
            if dt.weekday() in [1, 2, 3]:
                return 0.93
            return 1.00
        except Exception:
            return 1.00


class Tactics28QuantEngine:
    """Motor v2: probabilidades sem margem do mercado + xG ajustado por Poisson.

    Em vez de inventar xG a partir de uma fórmula fixa, o motor:
    1. Remove a margem da casa de apostas (de-vig) das odds 1X2 de
       vários bookmakers, usando a mediana do mercado.
    2. Ajusta os golos esperados (lambda casa/fora) para que o modelo
       de Poisson reproduza essas probabilidades e a linha de
       mais/menos 2.5 golos, quando disponível.
    3. Calcula EV comparando a probabilidade do modelo com a MELHOR
       odd disponível entre os bookmakers.
    """

    @staticmethod
    def _poisson_probs(xg_casa, xg_fora):
        p_casa = p_empate = p_fora = p_over25 = 0.0
        for h in range(10):
            for a in range(10):
                p = poisson.pmf(h, xg_casa) * poisson.pmf(a, xg_fora)
                if h > a:
                    p_casa += p
                elif h == a:
                    p_empate += p
                else:
                    p_fora += p
                if h + a >= 3:
                    p_over25 += p
        return p_casa, p_empate, p_fora, p_over25

    @staticmethod
    def simular_poisson_avancado(xg_casa, xg_fora):
        p_casa, p_empate, p_fora, _ = Tactics28QuantEngine._poisson_probs(xg_casa, xg_fora)
        return (max(0.01, min(0.99, p_casa)),
                max(0.01, min(0.99, p_empate)),
                max(0.01, min(0.99, p_fora)))

    @staticmethod
    def remover_margem(odds):
        """Converte odds decimais em probabilidades justas (sem margem)."""
        inversos = [1.0 / o for o in odds if o and o > 1.0]
        total = sum(inversos)
        if total <= 0:
            return None
        return [i / total for i in inversos]

    @staticmethod
    def ajustar_xg(p_casa_alvo, p_empate_alvo, p_fora_alvo, p_over25_alvo=None):
        """Procura os lambdas que melhor reproduzem as probabilidades do mercado."""
        melhor = None
        lam_c = 1.35
        lam_f = 1.10
        # Descida de coordenadas com passos decrescentes (sem dependências extra)
        for passo in (0.4, 0.2, 0.1, 0.05, 0.025, 0.01):
            melhorou = True
            while melhorou:
                melhorou = False
                for dc, df in ((passo, 0), (-passo, 0), (0, passo), (0, -passo),
                               (passo, passo), (-passo, -passo), (passo, -passo), (-passo, passo)):
                    cand_c = min(4.0, max(0.15, lam_c + dc))
                    cand_f = min(4.0, max(0.15, lam_f + df))
                    p_c, p_e, p_f, p_o = Tactics28QuantEngine._poisson_probs(cand_c, cand_f)
                    erro = (p_c - p_casa_alvo) ** 2 + (p_e - p_empate_alvo) ** 2 + (p_f - p_fora_alvo) ** 2
                    if p_over25_alvo is not None:
                        erro += 0.7 * (p_o - p_over25_alvo) ** 2
                    if melhor is None or erro < melhor[0]:
                        melhor = (erro, cand_c, cand_f)
                        lam_c, lam_f = cand_c, cand_f
                        melhorou = True
        return lam_c, lam_f

    @staticmethod
    def stake_kelly(prob, odd, fracao=0.25, maximo=0.03):
        """Kelly fracionado: fração da banca sugerida, com teto de segurança."""
        if odd <= 1.0:
            return 0.0
        b = odd - 1.0
        kelly = (prob * b - (1.0 - prob)) / b
        return max(0.0, min(maximo, kelly * fracao))



# --- CACHE DIÁRIA EM FICHEIRO (sobrevive aos reinícios) ---
CACHE_FILE = "cache_api.json"

def _carregar_cache():
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as f:
            dados = json.load(f)
        if dados.get("data") == datetime.now(ZoneInfo("Europe/Brussels")).strftime("%Y-%m-%d"):
            return dados
    except Exception:
        pass
    return {"data": datetime.now(ZoneInfo("Europe/Brussels")).strftime("%Y-%m-%d"),
            "equipas": {}, "stats": {}, "basket": {}, "emblemas": {}}

_cache_disco = _carregar_cache()

def _guardar_cache():
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(_cache_disco, f, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"⚠️ Não foi possível guardar cache: {e}")

# --- API-FOOTBALL: forma e força das equipas (opcional, plano gratuito) ---

_cache_equipas = _cache_disco.setdefault('equipas', {})
_cache_stats = {tuple(k.split('|')): v for k, v in _cache_disco.setdefault('stats', {}).items()}

_ultima_chamada = {}

def _respeitar_limite(chave):
    """Plano gratuito: máx. 10 pedidos/minuto por API. Espaça as chamadas."""
    agora = time.time()
    espera = 6.5 - (agora - _ultima_chamada.get(chave, 0))
    if espera > 0:
        time.sleep(espera)
    _ultima_chamada[chave] = time.time()

def _api_football(endpoint, params):
    if not API_FOOTBALL_KEY:
        return None
    _respeitar_limite("football")
    try:
        res = requests.get(
            f"https://v3.football.api-sports.io/{endpoint}",
            headers={"x-apisports-key": API_FOOTBALL_KEY},
            params=params,
            timeout=10,
        )
        if res.status_code != 200:
            logger.warning(f"⚠️ API-Football {endpoint}: HTTP {res.status_code}")
            return None
        dados = res.json()
        if dados.get("errors"):
            logger.warning(f"⚠️ API-Football {endpoint}: {dados.get('errors')}")
        return dados.get("response")
    except Exception as e:
        logger.warning(f"⚠️ API-Football {endpoint}: {e}")
        return None

def _id_equipa(nome):
    if nome in _cache_equipas:
        return _cache_equipas[nome]
    resposta = _api_football("teams", {"search": nome})
    equipa_id = None
    if resposta:
        for item in resposta:
            if item.get("team", {}).get("name", "").lower() == nome.lower():
                equipa_id = item["team"]["id"]
                break
        if equipa_id is None:
            equipa_id = resposta[0]["team"]["id"]
    _cache_equipas[nome] = equipa_id
    _guardar_cache()
    return equipa_id

def forca_equipa(nome, sport_key):
    """Fator de força 0.85–1.15 a partir da forma e média de golos da época."""
    if not API_FOOTBALL_KEY:
        return 1.0
    chave = (nome, sport_key)
    if chave in _cache_stats:
        return _cache_stats[chave]
    fator = 1.0
    liga_id = LIGAS_API_FOOTBALL.get(sport_key)
    equipa_id = _id_equipa(nome) if liga_id else None
    if liga_id and equipa_id:
        epoca = datetime.now(timezone.utc).year
        if datetime.now(timezone.utc).month < 7:
            epoca -= 1
        stats = _api_football("teams/statistics",
                              {"league": liga_id, "season": epoca, "team": equipa_id})
        if stats:
            forma = stats.get("form") or ""
            pontos = sum(3 if c == "W" else 1 if c == "D" else 0 for c in forma[-5:])
            forma_norm = pontos / 15.0 if forma else 0.5
            golos = stats.get("goals", {})
            media_marcados = float(golos.get("for", {}).get("average", {}).get("total") or 1.3)
            media_sofridos = float(golos.get("against", {}).get("average", {}).get("total") or 1.3)
            ataque = media_marcados / 1.35
            defesa = 1.35 / max(0.4, media_sofridos)
            bruto = 0.45 * ataque + 0.35 * defesa + 0.20 * (0.7 + 0.6 * forma_norm)
            fator = max(0.85, min(1.15, bruto))
    _cache_stats[chave] = fator
    _cache_disco['stats']['|'.join(chave)] = fator
    _guardar_cache()
    return fator

# --- DESIGN DAS MENSAGENS ---

def _esc(texto):
    return html.escape(str(texto))

def barra_confianca(prob, tamanho=10):
    cheios = max(0, min(tamanho, round(prob * tamanho)))
    return "🟩" * cheios + "⬜" * (tamanho - cheios)

def nivel_ev(ev):
    if ev >= 0.15:
        return "🔥🔥🔥", "VALOR ALTO"
    if ev >= 0.08:
        return "🔥🔥", "VALOR BOM"
    if ev >= 0.03:
        return "🔥", "VALOR MODERADO"
    return "⚖️", "VALOR BAIXO"

def formatar_singular(i, op):
    chamas, nivel = nivel_ev(op['ev'])
    retorno = 10 * op['odd']
    lucro = retorno - 10
    return (
        f"┏━━━━━━━━━━━━━━━━━━━━┓\n"
        f"┃  💎 <b>SINGULAR #{i}</b>  {chamas}\n"
        f"┗━━━━━━━━━━━━━━━━━━━━┛\n"
        f"🏆 {_esc(op['liga'])}\n\n"
        f"⚽ <b>{_esc(op['home'])}</b>\n"
        f"🆚 <b>{_esc(op['away'])}</b>\n\n"
        f"🎯 <b>APOSTA:</b> {_esc(op['escolha'])}\n"
        f"💰 <b>Odd:</b> <code>{op['odd']:.2f}</code>   📈 <b>EV:</b> <code>{op['ev']*100:+.1f}%</code> ({nivel})\n\n"
        f"🧠 <b>Probabilidade do modelo:</b> {op['prob']*100:.0f}%\n"
        f"{barra_confianca(op['prob'])}\n\n"
        f"📊 <b>xG esperado:</b> {op['xg_h']:.2f} — {op['xg_f']:.2f}\n"
        f"💶 <b>Exemplo:</b> 10 € → <b>{retorno:.2f} €</b> (lucro {lucro:.2f} €)\n"
        f"🏦 <b>Stake sugerida:</b> {op.get('stake', 0)*100:.1f}% da banca (Kelly ¼)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━"
    )

def formatar_multipla(top_multipla, titulo="MÚLTIPLA DO DIA"):
    odd_acumulada = round(math.prod([item['odd_est'] for item in top_multipla]), 2)
    prob_total = math.prod([item['confianca'] for item in top_multipla])
    retorno = 10 * odd_acumulada
    msg = (
        f"┏━━━━━━━━━━━━━━━━━━━━┓\n"
        f"┃  🎟️ <b>{titulo}</b>\n"
        f"┃  {len(top_multipla)} jogos combinados\n"
        f"┗━━━━━━━━━━━━━━━━━━━━┛\n\n"
    )
    for idx, leg in enumerate(top_multipla, 1):
        msg += (
            f"<b>{idx}.</b> {leg.get('emoji', '⚽')} <b>{_esc(leg['jogo'])}</b>\n"
            f"    🎯 {_esc(leg['mercado'])}  ·  Odd <code>{leg['odd_est']:.2f}</code>\n"
            f"    {barra_confianca(leg['confianca'])} {leg['confianca']*100:.0f}%\n\n"
        )
    msg += (
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🚀 <b>ODD TOTAL:</b> <code>{odd_acumulada:.2f}</code>\n"
        f"🧠 <b>Probabilidade combinada:</b> {prob_total*100:.1f}%\n"
        f"💶 <b>Exemplo:</b> 10 € → <b>{retorno:.2f} €</b> (lucro {retorno-10:.2f} €)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🍀 <i>Boa sorte! Aposta com responsabilidade.</i>"
    )
    return msg


_cache_emblemas = _cache_disco.setdefault('emblemas', {})

def buscar_emblema(nome_equipa, desporto="Soccer"):
    """Procura o emblema da equipa no TheSportsDB (com cache)."""
    if nome_equipa in _cache_emblemas:
        return _cache_emblemas[nome_equipa]
    url_emblema = None
    try:
        res = requests.get(
            "https://www.thesportsdb.com/api/v1/json/123/searchteams.php",
            params={"t": nome_equipa},
            timeout=8,
        )
        if res.status_code == 200:
            equipas = res.json().get("teams") or []
            for equipa in equipas:
                if equipa.get("strSport") == desporto and equipa.get("strBadge"):
                    url_emblema = equipa["strBadge"]
                    break
    except Exception as e:
        logger.warning(f"⚠️ Não foi possível obter o emblema de {nome_equipa}: {e}")
    _cache_emblemas[nome_equipa] = url_emblema
    _guardar_cache()
    return url_emblema

def enviar_singular(chat_id, i, op):
    """Envia os emblemas das duas equipas e depois o cartão da aposta."""
    emblema_casa = buscar_emblema(op['home'])
    emblema_fora = buscar_emblema(op['away'])
    emblemas = [e for e in [emblema_casa, emblema_fora] if e]
    try:
        if len(emblemas) == 2:
            media = [
                telebot.types.InputMediaPhoto(emblema_casa, caption=f"⚽ {op['home']} 🆚 {op['away']}"),
                telebot.types.InputMediaPhoto(emblema_fora),
            ]
            bot.send_media_group(chat_id, media)
        elif len(emblemas) == 1:
            bot.send_photo(chat_id, emblemas[0], caption=f"⚽ {op['home']} 🆚 {op['away']}")
    except Exception as e:
        logger.warning(f"⚠️ Não foi possível enviar emblemas: {e}")
    bot.send_message(chat_id, formatar_singular(i, op), parse_mode="HTML")


def enviar_multipla(chat_id, top_multipla, titulo="MÚLTIPLA DO DIA", reply_to=None):
    """Envia os emblemas de todas as equipas da múltipla e depois o cartão."""
    emblemas = []
    for leg in top_multipla:
        for equipa in (leg['home'], leg['away']):
            emblema = buscar_emblema(equipa, leg.get('desporto', 'Soccer'))
            if emblema and emblema not in emblemas:
                emblemas.append(emblema)
    try:
        if len(emblemas) >= 2:
            media = [telebot.types.InputMediaPhoto(emblemas[0], caption="🎟️ Equipas da múltipla")]
            media += [telebot.types.InputMediaPhoto(e) for e in emblemas[1:10]]
            bot.send_media_group(chat_id, media)
        elif len(emblemas) == 1:
            bot.send_photo(chat_id, emblemas[0], caption="🎟️ Equipas da múltipla")
    except Exception as e:
        logger.warning(f"⚠️ Não foi possível enviar emblemas da múltipla: {e}")
    if reply_to is not None:
        bot.reply_to(reply_to, formatar_multipla(top_multipla, titulo), parse_mode="HTML")
    else:
        bot.send_message(chat_id, formatar_multipla(top_multipla, titulo), parse_mode="HTML")

# --- COMANDOS DO TELEGRAM ---

@bot.message_handler(commands=['start', 'ajuda'])
def send_welcome(message):
    texto = (
        "┏━━━━━━━━━━━━━━━━━━━━┓\n"
        "┃  🤖 <b>TACTICS28 PRO</b> ⚽\n"
        "┃  <i>Análise preditiva +EV</i>\n"
        "┗━━━━━━━━━━━━━━━━━━━━┛\n\n"
        "🟢 <b>Estado:</b> online 24/7\n\n"
        "📌 <b>Comandos disponíveis:</b>\n\n"
        "⚽ /jogos — Múltipla de hoje\n"
        "🎟️ /multipla — Combinada do dia\n"
        "📂 /historico — Apostas guardadas\n"
        "📈 /stats — Taxa de acerto (win rate)\n"
        "💰 /bankroll — Gestão de banca\n"
        "❓ /ajuda — Esta lista\n\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "🍀 <i>Boa sorte! Aposta com responsabilidade.</i>"
    )
    bot.reply_to(message, texto, parse_mode="HTML")


def dentro_do_dia(inicio, dias_offset=0):
    """Jogos do dia (hora da Bélgica), incluindo a madrugada NBA até às 08:00.
    dias_offset=1 -> jogos de amanhã."""
    agora = datetime.now(timezone.utc)
    if dias_offset == 0 and inicio < agora - timedelta(hours=2):
        return False
    local = inicio.astimezone(ZoneInfo("Europe/Brussels"))
    dia_alvo = agora.astimezone(ZoneInfo("Europe/Brussels")).date() + timedelta(days=dias_offset)
    if local.date() == dia_alvo:
        return True
    return local.date() == dia_alvo + timedelta(days=1) and local.hour < 8

_cache_odds = {}
def obter_odds(url, ttl=3600):
    import time as _t
    agora = _t.time()
    entrada = _cache_odds.get(url)
    if entrada and agora - entrada[0] < ttl:
        return entrada[1]
    res = requests.get(url, timeout=10)
    restantes = res.headers.get("x-requests-remaining")
    if restantes is not None:
        logger.info(f"💳 Créditos Odds API restantes: {restantes}")
    if res.status_code != 200:
        logger.warning(f"⚠️ Odds API HTTP {res.status_code}: {url.split('/sports/')[-1].split('/')[0]}")
        return None
    dados = res.json()
    _cache_odds[url] = (agora, dados)
    return dados

_cache_jogos_dia = {}
def obter_jogos_dia(dia_str, apenas_extra=False):
    """Jogos+odds do dia via API-Football (cache 60 min). Devolve lista normalizada."""
    import time as _t
    chave_cache = dia_str + ("_extra" if apenas_extra else "")
    entrada = _cache_jogos_dia.get(chave_cache)
    if entrada and _t.time() - entrada[0] < 3600:
        return entrada[1]
    fixtures = _api_football("fixtures", {"date": dia_str}) or []
    if apenas_extra:
        ligas_por_id = {lid: nome for lid, nome in _ids_ligas_extra().items()}
        nomes_por_key = {nome: nome for nome in ligas_por_id.values()}
    else:
        ligas_por_id = {v: k for k, v in LIGAS_API_FOOTBALL.items()}
        nomes_por_key = {v: k for k, v in LIGAS.items()}
    info = {}
    ligas_presentes = {}
    for f in fixtures:
        liga_id = f.get("league", {}).get("id")
        if liga_id not in ligas_por_id:
            continue
        sport_key = ligas_por_id[liga_id]
        info[f["fixture"]["id"]] = {
            "home": f["teams"]["home"]["name"], "away": f["teams"]["away"]["name"],
            "commence_time": f["fixture"]["date"], "sport_key": sport_key,
            "nome_liga": nomes_por_key.get(sport_key, sport_key),
            "epoca": f["league"].get("season"),
        }
        ligas_presentes[liga_id] = f["league"].get("season")
    jogos = []
    for liga_id, epoca in ligas_presentes.items():
        odds_resp = _api_football("odds", {"league": liga_id, "season": epoca, "date": dia_str}) or []
        logger.info(f"🔎 odds liga {liga_id} época {epoca} {dia_str}: {len(odds_resp)} registos")
        if not odds_resp:
            odds_resp = _api_football("odds", {"league": liga_id, "season": epoca}) or []
            logger.info(f"🔎 odds liga {liga_id} sem data: {len(odds_resp)} registos")
        for item in odds_resp:
            fid = item.get("fixture", {}).get("id")
            base = info.get(fid)
            if not base:
                continue
            bookmakers = []
            for casa in item.get("bookmakers", []):
                markets = []
                for aposta in casa.get("bets", []):
                    if aposta.get("name") == "Match Winner":
                        outcomes = []
                        for v in aposta.get("values", []):
                            nome = {"Home": base["home"], "Away": base["away"], "Draw": "Draw"}.get(v.get("value"))
                            if nome:
                                try: outcomes.append({"name": nome, "price": float(v["odd"])})
                                except Exception: pass
                        if outcomes: markets.append({"key": "h2h", "outcomes": outcomes})
                    elif aposta.get("name") == "Goals Over/Under":
                        outcomes = []
                        for v in aposta.get("values", []):
                            val = str(v.get("value", ""))
                            if val in ("Over 2.5", "Under 2.5"):
                                try: outcomes.append({"name": val.split()[0], "price": float(v["odd"]), "point": 2.5})
                                except Exception: pass
                        if outcomes: markets.append({"key": "totals", "outcomes": outcomes})
                if markets: bookmakers.append({"markets": markets})
            if bookmakers:
                jogo = dict(base); jogo["bookmakers"] = bookmakers
                jogos.append(jogo)
    logger.info(f"⚽ API-Football {dia_str}: {len(jogos)} jogos com odds em {len(ligas_presentes)} ligas")
    _cache_jogos_dia[chave_cache] = (_t.time(), jogos)
    return jogos

def processar_dados_dia(dias_offset=0):
    dia_alvo = datetime.now(ZoneInfo("Europe/Brussels")).date() + timedelta(days=dias_offset)
    hoje_str = dia_alvo.strftime("%Y-%m-%d")
    singulares = []
    mercado_multipla = []
    
    jogos_todos = []
    for nome_liga_oa, sport_key_oa in LIGAS.items():
        eventos_oa = obter_odds(f"https://api.the-odds-api.com/v4/sports/{sport_key_oa}/odds/?apiKey={ODDS_API_KEY}&regions=eu&markets=h2h,totals&oddsFormat=decimal")
        if not eventos_oa:
            continue
        for ev in eventos_oa:
            jogos_todos.append({"home": ev.get("home_team"), "away": ev.get("away_team"),
                                "commence_time": ev.get("commence_time", ""),
                                "sport_key": sport_key_oa, "nome_liga": nome_liga_oa,
                                "bookmakers": ev.get("bookmakers", [])})
    # Ligas extra (Segunda PT, Botola, Taça Grécia): jogos+odds via API-Football
    try:
        dia_seg_extra = (dia_alvo + timedelta(days=1)).strftime("%Y-%m-%d")
        extra = obter_jogos_dia(hoje_str, apenas_extra=True) + obter_jogos_dia(dia_seg_extra, apenas_extra=True)
        logger.info(f"➕ Ligas extra API-Football: {len(extra)} jogos com odds")
        jogos_todos = jogos_todos + extra
    except Exception as e:
        logger.warning(f"⚠️ Ligas extra API-Football falharam: {e}")
    if not jogos_todos:
        logger.warning("⚠️ The Odds API sem jogos — a tentar API-Football")
        jogos_todos = obter_jogos_dia(hoje_str)
        try:
            dia_seg = (dia_alvo + timedelta(days=1)).strftime("%Y-%m-%d")
            jogos_todos = jogos_todos + obter_jogos_dia(dia_seg)
        except Exception:
            pass
    for jogo in jogos_todos:
        nome_liga = jogo.get("nome_liga", "")
        sport_key = jogo.get("sport_key", "")
        try:
            if True:
                commence_time = jogo.get('commence_time', '')
                try:
                    inicio = datetime.fromisoformat(commence_time.replace("Z", "+00:00"))
                except Exception:
                    continue
                if not dentro_do_dia(inicio, dias_offset):
                    continue
                
                home = jogo.get('home')
                away = jogo.get('away')
                bookmakers = jogo.get('bookmakers', [])
                if not bookmakers:
                    continue

                # Consenso do mercado (mediana) + melhor odd disponível
                odds_casa, odds_empate, odds_fora = [], [], []
                odds_over, odds_under = [], []
                for casa_apostas in bookmakers:
                    for mercado in casa_apostas.get('markets', []):
                        outcomes = mercado.get('outcomes', [])
                        if mercado.get('key') == 'h2h':
                            for o in outcomes:
                                if o['name'] == home:
                                    odds_casa.append(o['price'])
                                elif o['name'] == away:
                                    odds_fora.append(o['price'])
                                elif o['name'] == 'Draw':
                                    odds_empate.append(o['price'])
                        elif mercado.get('key') == 'totals':
                            for o in outcomes:
                                if o.get('point') == 2.5 and o['name'] == 'Over':
                                    odds_over.append(o['price'])
                                elif o.get('point') == 2.5 and o['name'] == 'Under':
                                    odds_under.append(o['price'])

                if not odds_casa or not odds_fora or not odds_empate:
                    continue

                def mediana(valores):
                    ordenados = sorted(valores)
                    meio = len(ordenados) // 2
                    if len(ordenados) % 2:
                        return ordenados[meio]
                    return (ordenados[meio - 1] + ordenados[meio]) / 2

                # Probabilidades justas a partir do consenso, sem margem
                justas = Tactics28QuantEngine.remover_margem(
                    [mediana(odds_casa), mediana(odds_empate), mediana(odds_fora)])
                if not justas or len(justas) != 3:
                    continue
                p_mercado_casa, p_mercado_empate, p_mercado_fora = justas

                p_over25 = None
                if odds_over and odds_under:
                    justas_totais = Tactics28QuantEngine.remover_margem(
                        [mediana(odds_over), mediana(odds_under)])
                    if justas_totais:
                        p_over25 = justas_totais[0]

                # xG ajustado para reproduzir o mercado (1X2 + linha de golos)
                xg_c, xg_f = Tactics28QuantEngine.ajustar_xg(
                    p_mercado_casa, p_mercado_empate, p_mercado_fora, p_over25)
                fator_fatiga = ContextualEngine.calcular_fator_calendario(commence_time)
                forca_casa = forca_equipa(home, sport_key)
                forca_fora = forca_equipa(away, sport_key)
                xg_c *= fator_fatiga * (0.7 + 0.3 * forca_casa / max(0.5, forca_fora))
                xg_f *= fator_fatiga * (0.7 + 0.3 * forca_fora / max(0.5, forca_casa))
                p_casa, p_empate, p_fora = Tactics28QuantEngine.simular_poisson_avancado(xg_c, xg_f)

                # EV contra a melhor odd do mercado, não contra a mediana
                odd_casa = max(odds_casa)
                odd_fora = max(odds_fora)
                ev_casa = (p_casa * odd_casa) - 1.0
                ev_fora = (p_fora * odd_fora) - 1.0

                if odd_casa <= 4.20:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {home}", "odd": odd_casa,
                        "prob": p_casa, "ev": ev_casa, "xg_h": xg_c, "xg_f": xg_f,
                        "stake": Tactics28QuantEngine.stake_kelly(p_casa, odd_casa)
                    })
                if odd_fora <= 4.20:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {away}", "odd": odd_fora,
                        "prob": p_fora, "ev": ev_fora, "xg_h": xg_c, "xg_f": xg_f,
                        "stake": Tactics28QuantEngine.stake_kelly(p_fora, odd_fora)
                    })

                p_1x = p_casa + p_empate
                p_x2 = p_fora + p_empate

                if p_casa >= 0.48:
                    mercado_multipla.append({"jogo": f"{home} vs {away}", "home": home, "away": away, "mercado": f"Vitória de {home} (1)", "odd_est": round(odd_casa, 2), "confianca": p_casa})
                elif p_fora >= 0.48:
                    mercado_multipla.append({"jogo": f"{home} vs {away}", "home": home, "away": away, "mercado": f"Vitória de {away} (2)", "odd_est": round(odd_fora, 2), "confianca": p_fora})
                elif p_1x >= 0.65:
                    mercado_multipla.append({"jogo": f"{home} vs {away}", "home": home, "away": away, "mercado": f"1X ({home} ou Empate)", "odd_est": 1.35, "confianca": p_1x})
                elif p_x2 >= 0.65:
                    mercado_multipla.append({"jogo": f"{home} vs {away}", "home": home, "away": away, "mercado": f"X2 ({away} ou Empate)", "odd_est": 1.38, "confianca": p_x2})
        except Exception as e:
            logger.error(f"Erro no jogo {nome_liga}: {e}")

    singulares.sort(key=lambda x: (x["ev"], x["prob"]), reverse=True)
    mercado_multipla.sort(key=lambda x: x["confianca"], reverse=True)
    
    top_multipla = mercado_multipla[:7]
    if len(top_multipla) < 7:
        # Completar com as melhores singulares para chegar aos 7 jogos
        usados = {f"{i['home']}_{i['away']}" for i in top_multipla}
        for cand in sorted(singulares, key=lambda x: x["prob"], reverse=True):
            if len(top_multipla) >= 7:
                break
            chave = f"{cand['home']}_{cand['away']}"
            if chave in usados:
                continue
            usados.add(chave)
            top_multipla.append({"jogo": f"{cand['home']} vs {cand['away']}", "home": cand["home"],
                                 "away": cand["away"], "mercado": cand["escolha"],
                                 "odd_est": round(cand["odd"], 2), "confianca": cand["prob"]})
    jogos_multipla_ids = {f"{item['home']}_{item['away']}" for item in top_multipla}
    # Top 8 singulares, um por jogo, ordenadas por EV (melhor valor primeiro)
    top_singulares = []
    jogos_vistos = set()
    for s in singulares:
        jogo_id = f"{s['home']}_{s['away']}"
        if jogo_id in jogos_vistos:
            continue
        jogos_vistos.add(jogo_id)
        top_singulares.append(s)
        if len(top_singulares) >= 8:
            break

    # Registar novas apostas no histórico com IDs únicos
    historico_atual = carregar_historico()
    novas = []  # Só múltiplas contam: singulares já não são registadas.
    if top_multipla:
        odd_total = round(math.prod([leg["odd_est"] for leg in top_multipla]), 2)
        prob_total = math.prod([leg["confianca"] for leg in top_multipla])
        novas.append({
            "id": f"{hoje_str}_multipla",
            "data": hoje_str, "tipo": "Múltipla",
            "home": f"Múltipla {len(top_multipla)} jogos", "away": "",
            "escolha": " + ".join(leg["mercado"] for leg in top_multipla),
            "odd": odd_total, "prob": prob_total, "status": "PENDING", "placar": None,
            "legs": [{"home": leg["home"], "away": leg["away"], "escolha": leg["mercado"]}
                     for leg in top_multipla],
        })
    
    ids_existentes = {i.get("id") for i in historico_atual}
    novas = [n for n in novas if n["id"] not in ids_existentes]
    if novas:
        historico_atual.extend(novas)
        guardar_historico(historico_atual)

    return top_singulares, top_multipla



_cache_basket = {tuple(k.split('|')): v for k, v in _cache_disco.setdefault('basket', {}).items()}

def _api_basketball(endpoint, params):
    if not API_BASKETBALL_KEY:
        return None
    _respeitar_limite("basketball")
    try:
        res = requests.get(f"https://v1.basketball.api-sports.io/{endpoint}",
                           headers={"x-apisports-key": API_BASKETBALL_KEY},
                           params=params, timeout=10)
        if res.status_code != 200:
            logger.warning(f"⚠️ API-Basketball {endpoint}: HTTP {res.status_code}")
            return None
        return res.json().get("response")
    except Exception as e:
        logger.warning(f"⚠️ API-Basketball {endpoint}: {e}")
        return None

def forca_equipa_basket(nome, sport_key):
    """Fator 0.90–1.10 a partir de pontos marcados/sofridos e forma (API-Basketball)."""
    if not API_BASKETBALL_KEY or sport_key not in LIGAS_API_BASKETBALL:
        return 1.0
    chave = (nome, sport_key)
    if chave in _cache_basket:
        return _cache_basket[chave]
    fator = 1.0
    equipas = _api_basketball("teams", {"search": nome})
    equipa_id = None
    if equipas:
        for item in equipas:
            if item.get("name", "").lower() == nome.lower():
                equipa_id = item["id"]; break
        if equipa_id is None:
            equipa_id = equipas[0]["id"]
    if equipa_id:
        epoca = datetime.now(timezone.utc).year
        if datetime.now(timezone.utc).month < 10:
            epoca -= 1
        stats = _api_basketball("statistics", {"league": LIGAS_API_BASKETBALL[sport_key],
                                              "season": epoca, "team": equipa_id})
        if stats:
            pontos = stats.get("points", {})
            marcados = float(pontos.get("for", {}).get("average", {}).get("all") or 0)
            sofridos = float(pontos.get("against", {}).get("average", {}).get("all") or 0)
            if marcados and sofridos:
                bruto = 0.5 * (marcados / 110.0) + 0.5 * (110.0 / sofridos)
                fator = max(0.90, min(1.10, bruto))
    _cache_basket[chave] = fator
    _cache_disco['basket']['|'.join(chave)] = fator
    _guardar_cache()
    return fator

_cache_basket_dia = {}
def obter_eventos_basket(sport_key):
    """Eventos+odds basket via API-Basketball (cache 60 min), formato normalizado."""
    import time as _t
    entrada = _cache_basket_dia.get(sport_key)
    if entrada and _t.time() - entrada[0] < 3600:
        return entrada[1]
    liga_id = LIGAS_API_BASKETBALL[sport_key]
    epoca = datetime.now(timezone.utc).year
    if datetime.now(timezone.utc).month < 10:
        epoca -= 1
    eventos = []
    hoje_bx = datetime.now(ZoneInfo("Europe/Brussels")).date()
    for delta in (0, 1):
        dia = (hoje_bx + timedelta(days=delta)).strftime("%Y-%m-%d")
        jogos_resp = _api_basketball("games", {"league": liga_id, "season": epoca, "date": dia}) or []
        info = {g["id"]: g for g in jogos_resp}
        if not info:
            continue
        odds_resp = _api_basketball("odds", {"league": liga_id, "season": epoca, "date": dia}) or []
        for item in odds_resp:
            gid = item.get("game", {}).get("id")
            g = info.get(gid)
            if not g:
                continue
            home = g["teams"]["home"]["name"]; away = g["teams"]["away"]["name"]
            bookmakers = []
            for casa in item.get("bookmakers", []):
                outcomes = []
                for aposta in casa.get("bets", []):
                    if aposta.get("name") in ("Home/Away", "Match Winner", "Money Line"):
                        for v in aposta.get("values", []):
                            nome = {"Home": home, "Away": away}.get(v.get("value"))
                            if nome:
                                try: outcomes.append({"name": nome, "price": float(v["odd"])})
                                except Exception: pass
                if outcomes:
                    bookmakers.append({"markets": [{"key": "h2h", "outcomes": outcomes}]})
            if bookmakers:
                eventos.append({"commence_time": g["date"], "home_team": home,
                                "away_team": away, "bookmakers": bookmakers})
    logger.info(f"🏀 API-Basketball {sport_key}: {len(eventos)} jogos com odds")
    _cache_basket_dia[sport_key] = (_t.time(), eventos)
    return eventos

def processar_basket():
    """Jogos de basket de hoje: probabilidades justas (de-vig) e melhor odd."""
    hoje = datetime.now(timezone.utc).date()
    jogos = []
    for sport_key, nome_liga in LIGAS_BASKET.items():
        try:
            eventos = obter_odds(f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?apiKey={ODDS_API_KEY}&regions=eu,us&markets=h2h&oddsFormat=decimal") or obter_eventos_basket(sport_key)
        except Exception as e:
            logger.warning(f"⚠️ Odds API basket {sport_key}: {e}")
            continue
        for evento in eventos:
            try:
                inicio = datetime.fromisoformat(evento["commence_time"].replace("Z", "+00:00"))
            except Exception:
                continue
            if not dentro_do_dia(inicio):
                continue
            home, away = evento["home_team"], evento["away_team"]
            odds_casa, odds_fora = [], []
            for bookmaker in evento.get("bookmakers", []):
                for mercado in bookmaker.get("markets", []):
                    if mercado.get("key") != "h2h":
                        continue
                    for outcome in mercado.get("outcomes", []):
                        if outcome["name"] == home:
                            odds_casa.append(outcome["price"])
                        elif outcome["name"] == away:
                            odds_fora.append(outcome["price"])
            if not odds_casa or not odds_fora:
                continue
            mediana_casa = sorted(odds_casa)[len(odds_casa) // 2]
            mediana_fora = sorted(odds_fora)[len(odds_fora) // 2]
            justas_basket = Tactics28QuantEngine.remover_margem([mediana_casa, mediana_fora])
            if not justas_basket or len(justas_basket) != 2:
                continue
            prob_casa, prob_fora = justas_basket
            forca_casa = forca_equipa_basket(home, sport_key)
            forca_fora = forca_equipa_basket(away, sport_key)
            ajuste = 0.85 + 0.15 * forca_casa / max(0.5, forca_fora)
            prob_casa = max(0.02, min(0.98, prob_casa * ajuste))
            prob_fora = 1.0 - prob_casa
            if prob_casa >= prob_fora:
                escolha, prob, melhor_odd = home, prob_casa, max(odds_casa)
            else:
                escolha, prob, melhor_odd = away, prob_fora, max(odds_fora)
            jogos.append({
                "jogo": f"{home} vs {away}", "home": home, "away": away,
                "liga": nome_liga, "mercado": f"Vitória {escolha}",
                "odd_est": melhor_odd, "confianca": prob,
                "ev": prob * melhor_odd - 1, "emoji": "🏀", "desporto": "Basketball",
            })
    jogos.sort(key=lambda j: (j["liga"] == "NBA", j["confianca"]), reverse=True)
    return jogos

@bot.message_handler(commands=['jogos'])
def cmd_jogos(message):
    bot.reply_to(message, "🔍 <b>A analisar mercados e a calcular xG...</b> ⏳", parse_mode="HTML")
    _, top_multipla = processar_dados_dia()
    if not top_multipla:
        bot.reply_to(message, "⚠️ Sem jogos suficientes para a múltipla de hoje.")
        return
    enviar_multipla(message.chat.id, top_multipla, "MÚLTIPLA DO DIA")

@bot.message_handler(commands=['multipla'])
def cmd_multipla(message):
    bot.reply_to(message, "🎟️ <b>A analisar e montar a múltipla...</b> ⏳", parse_mode="HTML")
    texto_cmd = (message.text or "").lower()
    amanha = "amanha" in texto_cmd or "amanhã" in texto_cmd
    _, top_multipla = processar_dados_dia(dias_offset=1 if amanha else 0)
    if not top_multipla:
        bot.reply_to(message, "⚠️ Sem jogos suficientes para múltipla " + ("amanhã." if amanha else "hoje."))
        return
    titulo = "MÚLTIPLA DE AMANHÃ" if amanha else "MÚLTIPLA DO DIA"
    enviar_multipla(message.chat.id, top_multipla, titulo=titulo, reply_to=message)


# --- Fase 2: resolução automática e medição ---
def _so_multiplas(hist):
    """Cada múltipla completa conta como 1 GREEN ou 1 RED.
    Singulares e registos antigos por perna (sem 'legs') ficam fora das stats."""
    return [i for i in hist if i.get("tipo") == "Múltipla" and i.get("legs")]

import unicodedata as _ud

def _norm_nome(nome):
    nome = _ud.normalize("NFKD", str(nome or ""))
    nome = "".join(c for c in nome if not _ud.combining(c)).lower()
    for lixo in [" fc", " cf", " sc", " ac", " club", " de ", "the "]:
        nome = nome.replace(lixo, " ")
    return " ".join(nome.replace("-", " ").replace(".", " ").split())

def _mesma_equipa(a, b):
    na, nb = _norm_nome(a), _norm_nome(b)
    if not na or not nb:
        return False
    if na in nb or nb in na:
        return True
    ta, tb = set(na.split()), set(nb.split())
    return len(ta & tb) >= max(1, min(len(ta), len(tb)) - 0) and len(ta & tb) >= 1 and (ta <= tb or tb <= ta or len(ta & tb) >= 2)

def _avaliar_escolha(item, golos_casa, golos_fora):
    escolha = item.get("escolha", "")
    if escolha.startswith("1X"):
        return golos_casa >= golos_fora
    if escolha.startswith("X2"):
        return golos_fora >= golos_casa
    if "(1)" in escolha or _mesma_equipa(escolha.replace("Vitória de ", ""), item.get("home", "")):
        return golos_casa > golos_fora
    if "(2)" in escolha or _mesma_equipa(escolha.replace("Vitória de ", ""), item.get("away", "")):
        return golos_fora > golos_casa
    return None

def resolver_historico():
    """Marca GREEN/RED nas apostas pendentes com jogo terminado. Devolve nº resolvidas agora."""
    hist = carregar_historico()
    pendentes = [i for i in hist if i.get("status") == "PENDING" and i.get("data")]
    if not pendentes:
        return 0
    hoje = datetime.now(ZoneInfo("Europe/Brussels")).strftime("%Y-%m-%d")
    resolvidas = 0
    por_data = {}
    for i in pendentes:
        if i["data"] <= hoje:
            por_data.setdefault(i["data"], []).append(i)
    for data, itens in por_data.items():
        jogos = []
        resp = _api_football("fixtures", {"date": data})
        if resp:
            for j in resp:
                estado = (j.get("fixture", {}).get("status", {}) or {}).get("short")
                if estado in ("FT", "AET", "PEN"):
                    jogos.append((j["teams"]["home"]["name"], j["teams"]["away"]["name"],
                                  j["goals"]["home"], j["goals"]["away"]))
        logger.info(f"🔎 Resolver {data}: {len(jogos)} jogos terminados via API-Football")
        # Plano B: resultados da The Odds API (nomes iguais aos das odds, últimos 3 dias)
        if ODDS_API_KEY:
            for sport_key in LIGAS.values():
                try:
                    scores = obter_odds(f"https://api.the-odds-api.com/v4/sports/{sport_key}/scores/?apiKey={ODDS_API_KEY}&daysFrom=3") or []
                except Exception as e:
                    logger.warning(f"⚠️ Odds API scores {sport_key}: {e}")
                    scores = []
                for j in scores:
                    if not j.get("completed") or not j.get("scores"):
                        continue
                    placar = {x.get("name"): x.get("score") for x in j["scores"]}
                    gc, gf = placar.get(j.get("home_team")), placar.get(j.get("away_team"))
                    if gc is not None and gf is not None:
                        jogos.append((j.get("home_team"), j.get("away_team"), int(gc), int(gf)))
            logger.info(f"🔎 Resolver {data}: {len(jogos)} jogos terminados com plano B Odds API")
        resp_b = _api_basketball("games", {"date": data})
        if resp_b:
            for j in resp_b:
                estado = (j.get("status", {}) or {}).get("short")
                if estado in ("FT", "AOT"):
                    jogos.append((j["teams"]["home"]["name"], j["teams"]["away"]["name"],
                                  (j["scores"]["home"] or {}).get("total"),
                                  (j["scores"]["away"] or {}).get("total")))
        for item in itens:
            pernas = item.get("legs") or [item]
            resultados = []
            for perna in pernas:
                resultado_perna = None
                for casa, fora, gc, gf in jogos:
                    if gc is None or gf is None:
                        continue
                    if _mesma_equipa(perna["home"], casa) and _mesma_equipa(perna["away"], fora):
                        resultado_perna = _avaliar_escolha(perna, gc, gf)
                        break
                resultados.append(resultado_perna)
            if any(r is False for r in resultados):
                item["status"] = "RED"
                resolvidas += 1
            elif resultados and all(r is True for r in resultados):
                item["status"] = "GREEN"
                resolvidas += 1
    if resolvidas:
        guardar_historico(hist)
    return resolvidas

@bot.message_handler(commands=['historico'])
def cmd_historico(message):
    resolver_historico()
    hist = _so_multiplas(carregar_historico())
    if not hist:
        bot.reply_to(message, "📂 Ainda não há múltiplas registadas.")
        return
    
    texto = "📊 *TACTICS28 — HISTÓRICO RECENTE* 📊\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
    for item in hist[-10:]: # Mostra as últimas 10
        status_emoji = "🟢 GREEN" if item["status"] == "GREEN" else ("🔴 RED" if item["status"] == "RED" else "⏳ PENDING")
        texto += f"⚽ *{item['home']} vs {item['away']}*\n   └ Escolha: {item['escolha']}\n   └ Estado: `{status_emoji}`\n\n"
    bot.reply_to(message, texto, parse_mode="Markdown")

@bot.message_handler(commands=['stats'])
def cmd_stats(message):
    resolver_historico()
    hist = _so_multiplas(carregar_historico())
    resolvidas = [i for i in hist if i["status"] in ["GREEN", "RED"]]
    if not resolvidas:
        bot.reply_to(message, "📈 Ainda não há múltiplas resolvidas. As pendentes fecham em GREEN/RED quando os jogos terminarem.")
        return
    greens = len([i for i in resolvidas if i["status"] == "GREEN"])
    reds = len(resolvidas) - greens
    total = len(resolvidas)
    win_rate = greens / total if total else 0
    lucro = sum((10 * (i.get("odd", 1) - 1)) if i["status"] == "GREEN" else -10 for i in resolvidas)
    roi = (lucro / (10 * total)) * 100 if total else 0
    pendentes = len([i for i in hist if i.get("status") == "PENDING"])
    seta = "📈" if lucro >= 0 else "📉"
    texto = (
        "┏━━━━━━━━━━━━━━━━━━━━┓\n"
        "┃  📊 <b>TACTICS28 — STATS</b>\n"
        "┗━━━━━━━━━━━━━━━━━━━━┛\n\n"
        f"✅ <b>Greens:</b> {greens}    ❌ <b>Reds:</b> {reds}    ⏳ <b>Pendentes:</b> {pendentes}\n\n"
        f"🎯 <b>Taxa de acerto:</b> {win_rate*100:.1f}%\n"
        f"{barra_confianca(win_rate)}\n\n"
        f"💶 <b>Com 10 € por aposta:</b>\n"
        f"    {seta} Lucro: <b>{lucro:+.2f} €</b>   ROI: <b>{roi:+.1f}%</b>\n"
    )
    com_prob = [i for i in resolvidas if i.get("prob")]
    if len(com_prob) >= 10:
        prob_media = sum(i["prob"] for i in com_prob) / len(com_prob) * 100
        acerto = len([i for i in com_prob if i["status"] == "GREEN"]) / len(com_prob) * 100
        texto += (f"\n\n🎲 <b>Calibração do modelo</b> ({len(com_prob)} apostas)\n"
                  f"    Diz {prob_media:.0f}% · Acerta {acerto:.0f}%")
    ultimas = resolvidas[-8:]
    if ultimas:
        texto += "\n\n🔥 <b>Forma recente:</b> " + "".join(
            "🟢" if i["status"] == "GREEN" else "🔴" for i in ultimas)
    texto += "\n━━━━━━━━━━━━━━━━━━━━━━"
    bot.reply_to(message, texto, parse_mode="HTML")

@bot.message_handler(commands=['bankroll'])
def cmd_bankroll(message):
    texto = (
        "💰 *TACTICS28 — GESTÃO DE BANCA (BANKROLL)* 💰\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "Recomendações profissionais de stake:\n\n"
        "• *Múltiplas (Combinadas):* 0.5% a 1% da banca (devido à volatilidade superior).\n\n"
        "💡 *Regra de Ouro:* Nunca tentes recuperar perdas aumentos abruptos de stake (*tilt*)."
    )
    bot.reply_to(message, texto, parse_mode="Markdown")

if __name__ == "__main__":
    import threading
    threading.Thread(target=lambda: bot.infinity_polling(none_stop=True)).start()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
