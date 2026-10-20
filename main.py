import os
import logging
import requests
import math
import json
import traceback
from datetime import datetime, timezone, timedelta
from scipy.stats import poisson

# Configuração de Logging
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
                content = f.read().strip()
                if not content:
                    return []
                return json.loads(content)
        except Exception as e:
            logger.warning(f"⚠️ Aviso ao carregar histórico (será reiniciado se corrompido): {e}")
            return []
    return []

def guardar_historico(historico):
    try:
        with open(HISTORICO_FILE, "w", encoding="utf-8") as f:
            json.dump(historico, f, indent=4, ensure_ascii=False)
    except Exception as e:
        logger.error(f"❌ Erro ao guardar histórico: {e}")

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
            requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": relatorio, "parse_mode": "Markdown"}, timeout=10)
        except Exception as err:
            logger.error(f"Erro ao enviar relatório para o Telegram: {err}")

def executar_pipeline_contextual():
    if not TELEGRAM_TOKEN or not CHAT_ID or not ODDS_API_KEY:
        logger.error("❌ ERRO CRÍTICO: Secrets em falta no GitHub!")
        return

    url_telegram = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    
    # 1. Verificar resultados pendentes
    verificar_e_atualizar_base_dados(url_telegram)

    # 2. Analisar jogos de hoje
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
                away = jogo.get('away_team')
                bookmakers = jogo.get('bookmakers', [])
                if not bookmakers:
                    continue
                    
                outcomes = bookmakers[0]['markets'][0]['outcomes']
                odd_casa = next((o['price'] for o in outcomes if o['name'] == home), None)
                odd_fora = next((o['price'] for o in outcomes if o['name'] == away), None)
                odd_empate = next((o['price'] for o in outcomes if o['name'] == 'Draw'], 3.20)
                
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

    logger.info(f"✅ Processados {jogos_analisados} jogos para hoje.")

    # Enviar Singulares (Top 4)
    singulares.sort(key=lambda x: (x["ev"], x["prob"]), reverse=True)
    top_singulares = singulares[:4]
    if top_singulares:
        requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": f"💎 *TACTICS28 — TOP SINGULARES* 💎\n━━━━━━━━━━━━━━━━━━━━━━", "parse_mode": "Markdown"}, timeout=10)
        for i, op in enumerate(top_singulares, 1):
            msg = f"🔥 *SINGULAR #{i}* | {op['liga']}\n\n⚽ *{op['home']} vs {op['away']}*\n🎯 Alvo: *{op['escolha']}* (Odd: `{op['odd']}`)\n📊 xG: Casa `{op['xg_h']:.2f}` | Fora `{op['xg_f']:.2f}`\n📈 EV: `+{op['ev']*100:.2f}%`\n━━━━━━━━━━━━━━━━━━━━━━"
            requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": msg, "parse_mode": "Markdown"}, timeout=10)
            
            novas_apostas_para_registar.append({
                "id": f"{hoje_str}_{op['home']}_{op['away']}_sing",
                "data": hoje_str,
                "tipo": "Singular",
                "liga": op["liga"],
                "home": op["home"],
                "away": op["away"],
                "escolha": op["escolha"],
                "odd": op["odd"],
                "ev": round(op["ev"], 4),
                "status": "PENDING",
                "placar": None
            })

    # Enviar Múltipla de 5 Apostas
    mercado_multipla.sort(key=lambda x: x["confianca"], reverse=True)
    top_multipla = mercado_multipla[:5]
    if len(top_multipla) >= 1:
        odd_acumulada = round(math.prod([item['odd_est'] for item in top_multipla]), 2)
        msg_multipla = f"🎟️ *TACTICS28 — MÚLTIPLA DE 5 JOGOS* 🎟️\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        for idx, leg in enumerate(top_multipla, 1):
            msg_multipla += f"{idx}. ⚽ *{leg['jogo']}*\n   └ 📌 Escolha: *{leg['mercado']}*\n\n"
            
            novas_apostas_para_registar.append({
                "id": f"{hoje_str}_{leg['home']}_{leg['away']}_mult",
                "data": hoje_str,
                "tipo": "Múltipla",
                "liga": "Geral",
                "home": leg["home"],
                "away": leg["away"],
                "escolha": leg["mercado"],
                "odd": leg["odd_est"],
                "ev": None,
                "status": "PENDING",
                "placar": None
            })
            
        msg_multipla += f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n📈 *Odd Total Acumulada:* `{odd_acumulada}`"
        requests.post(url_telegram, json={"chat_id": CHAT_ID, "text": msg_multipla, "parse_mode": "Markdown"}, timeout=10)

    # Registar na base de dados historico_apostas.json
    if novas_apostas_para_registar:
        historico_atual = carregar_historico()
        ids_existentes = {x.get("id") for x in historico_atual}
        for n in novas_apostas_para_registar:
            if n["id"] not in ids_existentes:
                historico_atual.append(n)
        guardar_historico(historico_atual)

if __name__ == "__main__":
    try:
        executar_pipeline_contextual()
    except Exception as e:
        logger.error(f"❌ ERRO FATAL NO SCRIPT: {e}")
        traceback.print_exc()
        raise e
