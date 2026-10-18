import os
import logging
import requests
import math
from datetime import datetime, timezone
from scipy.stats import poisson

# Configuração de Logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("Tactics28Pro")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
ODDS_API_KEY = os.getenv("ODDS_API_KEY")

class ContextualEngine:
    @staticmethod
    def calcular_fator_calendario(commence_time_str: str) -> float:
        try:
            dt = datetime.fromisoformat(commence_time_str.replace("Z", "+00:00"))
            dia_semana = dt.weekday()
            if dia_semana in [1, 2, 3]:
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
        cantos_est = max(7.5, min(14.5, 9.5 + (xg_c + xg_f - 2.2) * 1.5))
        
        return xg_c, xg_f, cantos_est

    @staticmethod
    def simular_poisson_avancado(xg_casa, xg_fora):
        p_casa, p_empate, p_fora = 0.0, 0.0, 0.0
        prob_over_25 = 0.0
        prob_btts = 0.0
        
        for h in range(8):
            for a in range(8):
                p = poisson.pmf(h, xg_casa) * poisson.pmf(a, xg_fora)
                if h > a:
                    p_casa += p
                elif h == a:
                    p_empate += p
                else:
                    p_fora += p
                
                if (h + a) > 2.5:
                    prob_over_25 += p
                if h > 0 and a > 0:
                    prob_btts += p
                    
        return (
            max(0.01, min(0.99, p_casa)), 
            max(0.01, min(0.99, p_fora)), 
            max(0.05, min(0.95, prob_over_25)), 
            max(0.05, min(0.95, prob_btts))
        )

def executar_pipeline_contextual():
    if not TELEGRAM_TOKEN or not CHAT_ID or not ODDS_API_KEY:
        logger.error("❌ ERRO CRÍTICO: Secrets do GitHub (TELEGRAM_TOKEN, CHAT_ID ou ODDS_API_KEY) não encontradas!")
        return

    hoje_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    logger.info(f"📅 A analisar jogos de hoje ({hoje_str}) no GitHub Actions...")

    ligas = {
        "Premier League 🏴󠁧󠁢󠁥󠁮󠁧󠁿": "soccer_epl",
        "La Liga 🇪🇸": "soccer_spain_la_liga",
        "Serie A 🇮🇹": "soccer_italy_serie_a",
        "Bundesliga 🇩🇪": "soccer_germany_bundesliga",
        "Ligue 1 🇫🇷": "soccer_france_ligue_one",
        "Portugal Primeira 🇵🇹": "soccer_portugal_primeira_liga",
        "Champions League 🇪🇺": "soccer_uefa_champs_league",
        "Europa League 🇪🇺": "soccer_uefa_europa_league"
    }

    singulares = []
    mercado_multipla = []
    url_telegram = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    jogos_analisados = 0

    for nome_liga, sport_key in ligas.items():
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?apiKey={ODDS_API_KEY}&regions=eu&markets=h2h,totals&oddsFormat=decimal"
        try:
            res = requests.get(url, timeout=10)
            if res.status_code != 200:
                logger.warning(f"⚠️ Aviso liga {nome_liga}: Status Code {res.status_code}")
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
                away = jogo.get('away_team')
                bookmakers = jogo.get('bookmakers', [])
                if not bookmakers:
                    continue
                    
                outcomes = bookmakers[0]['markets'][0]['outcomes']
                odd_casa = next((o['price'] for o in outcomes if o['name'] == home), None)
                odd_fora = next((o['price'] for o in outcomes if o['name'] == away), None)
                
                if not odd_casa or not odd_fora:
                    continue
                
                xg_c, xg_f, cantos_est = Tactics28QuantEngine.avaliar_jogo_com_contexto(odd_casa, odd_fora, commence_time)
                p_casa, p_fora, p_over25, p_btts = Tactics28QuantEngine.simular_poisson_avancado(xg_c, xg_f)
                
                ev_casa = (p_casa * odd_casa) - 1.0
                ev_fora = (p_fora * odd_fora) - 1.0

                if ev_casa > 0.01 and odd_casa <= 4.00:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {home}", "odd": odd_casa,
                        "prob": p_casa, "ev": ev_casa, "xg_h": xg_c, "xg_f": xg_f
                    })
                elif ev_fora > 0.01 and odd_fora <= 4.00:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {away}", "odd": odd_fora,
                        "prob": p_fora, "ev": ev_fora, "xg_h": xg_c, "xg_f": xg_f
                    })

                if p_btts >= 0.58:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "mercado": "Ambas as Equipas Marcam (BTTS - Sim)",
                        "odd_est": 1.75, "confianca": p_btts
                    })
                elif p_over25 >= 0.55:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "mercado": "Mais de 2.5 Golos (Over 2.5)",
                        "odd_est": 1.80, "confianca": p_over25
                    })
                else:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "mercado": "Mais de 1.5 Golos (Over 1.5)",
                        "odd_est": 1.30, "confianca": (xg_c + xg_f)
                    })

        except Exception as e:
            logger.error(f"Erro no processamento da liga {nome_liga}: {e}")

    logger.info(f"✅ Processados {jogos_analisados} jogos para hoje.")

    # Enviar Singulares se existirem
    singulares.sort(key=lambda x: x["ev"], reverse=True)
    top_singulares = singulares[:4]
    if top_singulares:
        try:
            requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": f"💎 *TACTICS28 — TOP SINGULARES* 💎\n━━━━━━━━━━━━━━━━━━━━━━", "parse_mode": "Markdown"})
            for i, op in enumerate(top_singulares, 1):
                msg = f"🔥 *SINGULAR #{i}* | {op['liga']}\n\n⚽ *{op['home']} vs {op['away']}*\n🎯 Alvo: *{op['escolha']}* (Odd: `{op['odd']}`)\n📊 xG: Casa `{op['xg_h']:.2f}` | Fora `{op['xg_f']:.2f}`\n📈 EV: `+{op['ev']*100:.2f}%`\n━━━━━━━━━━━━━━━━━━━━━━"
                requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"})
        except Exception as err:
            logger.error(f"Erro ao enviar singulares para o Telegram: {err}")

    # Enviar Múltipla se existir
    mercado_multipla.sort(key=lambda x: x["confianca"], reverse=True)
    top_multipla = mercado_multipla[:4]
    if len(top_multipla) >= 1:
        try:
            odd_acumulada = round(math.prod([item['odd_est'] for item in top_multipla]), 2)
            msg_multipla = f"🎟️ *TACTICS28 — MÚLTIPLA DO DIA* 🎟️\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
            for idx, leg in enumerate(top_multipla, 1):
                msg_multipla += f"{idx}. ⚽ *{leg['jogo']}*\n   └ 📌 Mercado: *{leg['mercado']}*\n\n"
            msg_multipla += f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n📈 *Odd Total Acumulada:* `{odd_acumulada}`"
            requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": msg_multipla, "parse_mode": "Markdown"})
        except Exception as err:
            logger.error(f"Erro ao enviar múltipla para o Telegram: {err}")

if __name__ == "__main__":
    try:
        executar_pipeline_contextual()
    except Exception as e:
        logger.error(f"Ocorreu um erro imprevisto durante a execução: {e}")
