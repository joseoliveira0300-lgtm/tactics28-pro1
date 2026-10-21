import os
import logging
import requests
import math
import json
from datetime import datetime, timezone
from scipy.stats import poisson
from flask import Flask
import telebot
from telebot import types

# Configuração de Logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("Tactics28ProInteractive")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
ODDS_API_KEY = os.getenv("ODDS_API_KEY")

if not TELEGRAM_TOKEN or not ODDS_API_KEY:
    logger.error("❌ ERRO CRÍTICO: TELEGRAM_TOKEN ou ODDS_API_KEY em falta nas variáveis de ambiente!")

bot = telebot.TeleBot(TELEGRAM_TOKEN)
app = Flask(__name__)

# Servidor web simples para manter o Render/Railway acordado 24/7
@app.route('/')
def home():
    return "Tactics28Pro Bot está online e a operar 24/7! 🚀"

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

# Comando /start ou /ajuda
@bot.message_handler(commands=['start', 'ajuda'])
def send_welcome(message):
    texto = (
        "🤖 *Olá! Eu sou o Tactics28Pro* ⚽💎\n\n"
        "Estou a operar 24/7 na nuvem pronto para te dar análises estatísticas em tempo real.\n\n"
        "📌 *Comandos disponíveis:*\n"
        "• /jogos — Analisa os jogos de hoje e envia as Singulares e a Múltipla.\n"
        "• /ajuda — Mostra esta mensagem de ajuda."
    )
    bot.reply_to(message, texto, parse_mode="Markdown")

# Comando /jogos para gerar previsões na hora
@bot.message_handler(commands=['jogos'])
def analisar_jogos_hoje(message):
    bot.reply_to(message, "🔍 *A analisar os mercados de hoje em tempo real... Um momento!* ⏳", parse_mode="Markdown")
    
    hoje_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    singulares = []
    mercado_multipla = []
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
                away = jogo.get('away_team')
                bookmakers = jogo.get('bookmakers', [])
                if not bookmakers:
                    continue
                    
                outcomes = bookmakers[0]['markets'][0]['outcomes']
                odd_casa = next((o['price'] for o in outcomes if o['name'] == home), None)
                odd_fora = next((o['price'] for o in outcomes if o['name'] == away), None)
                
                if not odd_casa or not odd_fora:
                    continue
                
                xg_c, xg_f = Tactics28QuantEngine.avaliar_jogo_com_contexto(odd_casa, odd_fora, commence_time)
                p_casa, p_empate, p_fora = Tactics28QuantEngine.simular_poisson_avancado(xg_c, xg_f)
                
                ev_casa = (p_casa * odd_casa) - 1.0
                ev_fora = (p_fora * odd_fora) - 1.0

                if odd_casa <= 4.20:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {home}", "odd": odd_casa,
                        "prob": p_casa, "ev": ev_casa, "xg_h": xg_c, "xg_f": xg_f
                    })
                if odd_fora <= 4.20:
                    singulares.append({
                        "liga": nome_liga, "home": home, "away": away,
                        "escolha": f"Vitória de {away}", "odd": odd_fora,
                        "prob": p_fora, "ev": ev_fora, "xg_h": xg_c, "xg_f": xg_f
                    })

                p_1x = p_casa + p_empate
                p_x2 = p_fora + p_empate

                if p_casa >= 0.48:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "home": home, "away": away,
                        "mercado": f"Vitória de {home} (1)", "odd_est": round(odd_casa, 2), "confianca": p_casa
                    })
                elif p_fora >= 0.48:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "home": home, "away": away,
                        "mercado": f"Vitória de {away} (2)", "odd_est": round(odd_fora, 2), "confianca": p_fora
                    })
                elif p_1x >= 0.65:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "home": home, "away": away,
                        "mercado": f"1X ({home} ou Empate)", "odd_est": 1.35, "confianca": p_1x
                    })
                elif p_x2 >= 0.65:
                    mercado_multipla.append({
                        "jogo": f"{home} vs {away}", "home": home, "away": away,
                        "mercado": f"X2 ({away} ou Empate)", "odd_est": 1.38, "confianca": p_x2
                    })
        except Exception as e:
            logger.error(f"Erro na liga {nome_liga}: {e}")

    # Enviar Singulares
    singulares.sort(key=lambda x: (x["ev"], x["prob"]), reverse=True)
    
    mercado_multipla.sort(key=lambda x: x["confianca"], reverse=True)
    top_multipla = mercado_multipla[:5]
    jogos_multipla_ids = {f"{item['home']}_{item['away']}" for item in top_multipla}
    
    top_singulares = [s for s in singulares if f"{s['home']}_{s['away']}" not in jogos_multipla_ids][:4]
    if len(top_singulares) < 4:
        for s in singulares:
            if s not in top_singulares and len(top_singulares) < 4:
                top_singulares.append(s)

    if top_singulares:
        bot.send_message(message.chat.id, "💎 *TACTICS28 — TOP SINGULARES* 💎\n━━━━━━━━━━━━━━━━━━━━━━", parse_mode="Markdown")
        for i, op in enumerate(top_singulares, 1):
            msg = f"🔥 *SINGULAR #{i}* | {op['liga']}\n\n⚽ *{op['home']} vs {op['away']}*\n🎯 Alvo: *{op['escolha']}* (Odd: `{op['odd']}`)\n📊 xG: Casa `{op['xg_h']:.2f}` | Fora `{op['xg_f']:.2f}`\n📈 EV: `+{op['ev']*100:.2f}%`\n━━━━━━━━━━━━━━━━━━━━━━"
            bot.send_message(message.chat.id, msg, parse_mode="Markdown")

    if len(top_multipla) >= 1:
        odd_acumulada = round(math.prod([item['odd_est'] for item in top_multipla]), 2)
        msg_multipla = f"🎟️ *TACTICS28 — MÚLTIPLA DE 5 JOGOS* 🎟️\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        for idx, leg in enumerate(top_multipla, 1):
            msg_multipla += f"{idx}. ⚽ *{leg['jogo']}*\n   └ 📌 Escolha: *{leg['mercado']}*\n\n"
        msg_multipla += f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n📈 *Odd Total Acumulada:* `{odd_acumulada}`"
        bot.send_message(message.chat.id, msg_multipla, parse_mode="Markdown")
    else:
        bot.send_message(message.chat.id, "⚠️ Não há jogos suficientes hoje para montar a múltipla.")

# Iniciar o bot em background e o Flask na porta necessária para o Render
if __name__ == "__main__":
    import threading
    # Rodar o Telegram Bot em uma thread separada para não bloquear o servidor web
    threading.Thread(target=lambda: bot.infinity_polling(none_stop=True)).start()
    
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
