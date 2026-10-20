import os
import logging
import requests
import math
import json
from datetime import datetime, timezone
from scipy.stats import poisson

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("Tactics28Pro")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
ODDS_API_KEY = os.getenv("ODDS_API_KEY")

HISTORICO_FILE = "historico_apostas.json"

LIGAS = {
    "Premier League 🏴󠁧󠁢󠁥󠁮󠁧󠁿": "soccer_epl",
    "La Liga 🇪🇸": "soccer_spain_la_liga",
    "Serie A 🇮🇹": "soccer_italy_serie_a",
    "Bundesliga 🇩🇪": "soccer_germany_bundesliga",
    "Ligue 1 🇫🇷": "soccer_france_ligue_one",
    "Portugal Primeira 🇵🇹": "soccer_portugal_primeira_liga",
    "Champions League 🇪🇺": "soccer_uefa_champs_league",
    "Europa League 🇪🇺": "soccer_uefa_europa_league"
}

def carregar_historico():
    if os.path.exists(HISTORICO_FILE):
        try:
            with open(HISTORICO_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []

def guardar_historico(historico):
    with open(HISTORICO_FILE, "w", encoding="utf-8") as f:
        json.dump(historico, f, indent=4, ensure_ascii=False)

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
    @staticmethod
    def avaliar_jogo_com_contexto(odd_casa: float, odd_fora: float, commence_time: str):
        p_raw_casa = 1.0 / odd_casa
        p_raw_fora = 1.0 / odd_fora
        total = p_raw_casa + p_raw_fora + 0.12
        p_c = p_raw_casa / total
        p_f = p_raw_fora / total
        fator_fatiga = ContextualEngine.calcular_fator_calendario(commence_time)
        xg_c = max(0.6, min(3.2, (1.2 + (p_c - 0.4) * 2.5) * fator_fatiga))
        xg_f = max(0.5, min(2.8, (1.0 + (p_f - 0.3) * 2.0) * fator_fatiga))
        return xg_c, xg_f

    @staticmethod
    def simular_poisson_avancado(xg_casa, xg_fora):
        p_casa, p_empate, p_fora = 0.0, 0.0, 0.0
        for h in range(8):
            for a in range(8):
                p = poisson.pmf(h, xg_casa) * poisson.pmf(a, xg_fora)
                if h > a:
                    p_casa += p
                elif h == a:
                    p_empate += p
                else:
                    p_fora += p
        return max(0.01, min(0.99, p_casa)), max(0.01, min(0.99, p_empate)), max(0.01, min(0.99, p_fora))

def verificar_e_atualizar_base_dados(url_telegram):
    historico = carregar_historico()
    if not historico:
        return

    pendentes = [a for a in historico if a.get("status") == "PENDING"]
    if not pendentes:
        logger.info("Nenhuma aposta pendente para verificar.")
        return

    logger.info(f"🔍 A verificar resultados de {len(pendentes)} aposta(s) pendente(s) na The Odds API...")
    
    resultados_map = {}
    
    for nome_liga, sport_key in LIGAS.items():
        url_scores = f"https://api.the-odds-api.com/v4/sports/{sport_key}/scores/?apiKey={ODDS_API_KEY}&daysFrom=3"
        try:
            res = requests.get(url_scores, timeout=10)
            if res.status_code != 200:
                continue
            matches = res.json()
            if not isinstance(matches, list):
                continue
                
            for m in matches:
                if m.get("completed"):
                    home_team = m.get("home_team", "")
                    away_team = m.get("away_team", "")
                    scores = m.get("scores")
                    if scores and len(scores) >= 2:
                        s_home = next((s["score"] for s in scores if s["name"] == home_team), None)
                        s_away = next((s["score"] for s in scores if s["name"] == away_team), None)
                        if s_home is not None and s_away is not None:
                            try:
                                resultados_map[(home_team.lower(), away_team.lower())] = (int(s_home), int(s_away))
                            except ValueError:
                                pass
        except Exception as e:
            logger.error(f"Erro ao obter scores da liga {nome_liga}: {e}")

    if not resultados_map:
        return

    novos_resolvidos = []
    total_greens = 0
    total_reds = 0

    for item in historico:
        if item.get("status") != "PENDING":
            continue

        home_key = item["home"].lower()
        away_key = item["away"].lower()
        placar = resultados_map.get((home_key, away_key))

        if not placar:
            for (h_db, a_db), score in resultados_map.items():
                if (home_key in h_db or h_db in home_key) and (away_key in a_db or a_db in away_key):
                    placar = score
                    break

        if placar:
            gh, ga = placar
            escolha = item["escolha"]
            
            acertou = False
            if "Vitória de " + item["home"] in escolha or f"({item['home']} ou Empate)" in escolha or "(1)" in escolha:
                if "(1)" in escolha or "Vitória de " + item["home"] in escolha:
                    acertou = (gh > ga)
                elif "1X" in escolha:
                    acertou = (gh >= ga)
            elif "Vitória de " + item["away"] in escolha or f"({item['away']} ou Empate)" in escolha or "(2)" in escolha:
                if "(2)" in escolha or "Vitória de " + item["away"] in escolha:
                    acertou = (ga > gh)
                elif "X2" in escolha:
                    acertou = (ga >= gh)
            elif "Empate" in escolha:
                acertou = (gh == ga)

            item["status"] = "GREEN" if acertou else "RED"
            item["placar"] = f"{gh}-{ga}"
            item["data_resolucao"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            novos_resolvidos.append(item)
            if acertou: total_greens += 1
            else: total_reds += 1

    guardar_historico(historico)

    if novos_resolvidos:
        relatorio = f"📊 *TACTICS28 — BALANÇO DE RESULTADOS* 📊\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        for r in novos_resolvidos:
            emoji = "🟢 **GREEN**" if r["status"] == "GREEN" else "🔴 **RED**"
            relatorio += f"⚽ *{r['home']} vs {r['away']}*\n   └ Palpite: {r['escolha']}\n   └ Placar: `{r['placar']}` ➔ {emoji}\n\n"
        
        relatorio += f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n📈 *Resultado:* `{total_greens} Green(s) | {total_reds} Red(s)`"
        try:
            requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": relatorio, "parse_mode": "Markdown"})
        except Exception as err:
            logger.error(f"Erro ao enviar relatório para o Telegram: {err}")

def executar_pipeline_contextual():
    if not TELEGRAM_TOKEN or not CHAT_ID or not ODDS_API_KEY:
        logger.error("❌ ERRO CRÍTICO: Secrets em falta!")
        return

    url_telegram = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    
    # 1. Atualizar apostas pendentes
    verificar_e_atualizar_base_dados(url_telegram)

    # 2. Analisar os jogos de hoje
    hoje_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    logger.info(f"📅 A analisar jogos de hoje ({hoje_str})...")

    singulares = []
    mercado_multipla = []
    novas_apostas_para_registar = []
    jogos_analisados = 0

    for nome_liga, sport_key in LIGAS.items():
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?apiKey={ODDS_API_KEY}&regions=eu&markets=h2h&oddsFormat=decimal"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code != 200:
                continue
            jogos = res.json()
            if not isinstance(jogos, list):
                continue
                
            for jogo in jogos:
                commence_time = jogo.get('commence_time', '')
                if not commence_time.startswith(hoje_str):
                    continue
                
                jogos_analisados += 1
                home = jogo.get('home_team')
                away = jogo.get('
