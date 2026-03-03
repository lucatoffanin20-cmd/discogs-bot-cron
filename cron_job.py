import os
import json
import requests
import time
import random
from datetime import datetime
import logging

# ================== CONFIG ==================
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TG_CHAT = os.environ.get("CHAT_ID_GRUPPO")
DISCOGS_TOKEN = os.environ.get("DISCOGS_TOKEN")
USERNAME = os.environ.get("DISCOGS_USERNAME")

SEEN_FILE = "/data/notified_ids.json"
STATS_CACHE_FILE = "/data/stats_cache.json"
LOG_FILE = "discogs_stats.log"

# ================== LOGGING ==================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ================== TELEGRAM ==================
def send_telegram(msg):
    if not TG_TOKEN or not TG_CHAT:
        return False
    
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT,
        "text": msg,
        "parse_mode": "HTML",
        "disable_web_page_preview": False
    }
    
    try:
        response = requests.post(url, json=payload, timeout=10)
        return response.status_code == 200
    except:
        return False

# ================== GESTIONE FILE ==================
def load_notified():
    try:
        if os.path.exists(SEEN_FILE):
            with open(SEEN_FILE, "r") as f:
                return set(json.load(f))
    except:
        pass
    return set()

def save_notified(notified):
    try:
        with open(SEEN_FILE, "w") as f:
            json.dump(list(notified), f, indent=2)
    except:
        pass

def load_stats_cache():
    try:
        if os.path.exists(STATS_CACHE_FILE):
            with open(STATS_CACHE_FILE, "r") as f:
                return json.load(f)
    except:
        pass
    return {}

def save_stats_cache(cache):
    try:
        with open(STATS_CACHE_FILE, "w") as f:
            json.dump(cache, f, indent=2)
    except:
        pass

# ================== TRACCIAMENTO RICHIESTE ==================
request_timestamps = []

def get_wantlist():
    all_wants = []
    page = 1
    
    while True:
        url = f"https://api.discogs.com/users/{USERNAME}/wants"
        params = {'page': page, 'per_page': 100}
        headers = {
            "Authorization": f"Discogs token={DISCOGS_TOKEN}", 
            "User-Agent": "DiscogsStatsBot/10.0-FINAL"
        }
        
        try:
            response = requests.get(url, headers=headers, params=params, timeout=30)
            
            if response.status_code != 200:
                break
            
            data = response.json()
            wants = data.get('wants', [])
            if not wants:
                break
            
            all_wants.extend(wants)
            
            pagination = data.get('pagination', {})
            if page >= pagination.get('pages', 1):
                break
            page += 1
            time.sleep(0.5)
                
        except:
            break
    
    return all_wants

def get_release_stats_stable(release_id):
    global request_timestamps
    
    now = time.time()
    request_timestamps = [ts for ts in request_timestamps if now - ts < 60]
    
    if len(request_timestamps) >= 50:
        oldest = min(request_timestamps)
        wait_time = 60 - (now - oldest)
        if wait_time > 0:
            time.sleep(wait_time)
    
    request_timestamps.append(now)
    
    url = f"https://api.discogs.com/marketplace/stats/{release_id}"
    headers = {"User-Agent": "DiscogsStatsBot/10.0-FINAL"}
    
    try:
        response = requests.get(url, headers=headers, timeout=30)
        
        remaining = int(response.headers.get('X-Discogs-Ratelimit-Remaining', 60))
        
        if remaining < 10:
            time.sleep(5)
        elif remaining < 20:
            time.sleep(2)
        else:
            time.sleep(1)
        
        if response.status_code == 200:
            data = response.json()
            if data is None:
                return {'num_for_sale': 0, 'price': 'N/D', 'currency': ''}
            
            stats_count = data.get('num_for_sale', 0) if isinstance(data, dict) else 0
            lowest = data.get('lowest_price', {}) if isinstance(data, dict) else {}
            price = lowest.get('value', 'N/D') if isinstance(lowest, dict) else 'N/D'
            currency = lowest.get('currency', '') if isinstance(lowest, dict) else ''
            
            return {
                'num_for_sale': stats_count,
                'price': price,
                'currency': currency
            }
            
        elif response.status_code == 429:
            retry_after = int(response.headers.get('Retry-After', 60))
            time.sleep(retry_after)
            return get_release_stats_stable(release_id)
            
    except:
        pass
    
    return {'num_for_sale': 0, 'price': 'N/D', 'currency': ''}

# ================== MONITORAGGIO ==================
def run_check():
    """Esegue un singolo ciclo di controllo e poi termina"""
    logger.info("📊 Avvio ciclo di controllo...")
    
    wants = get_wantlist()
    if not wants:
        return
    
    stats_cache = load_stats_cache()
    notified_ids = load_notified()
    notifications_sent = 0
    
    check_count = min(30, len(wants))
    
    try:
        releases_to_check = random.sample(wants, check_count)
    except:
        releases_to_check = wants
    
    for i, item in enumerate(releases_to_check):
        try:
            release_id = str(item.get('id'))
            if not release_id:
                continue
                
            basic_info = item.get('basic_information', {})
            title = basic_info.get('title', 'Sconosciuto')
            artists = basic_info.get('artists', [{}])
            artist = artists[0].get('name', 'Sconosciuto') if artists else 'Sconosciuto'
            
            current = get_release_stats_stable(release_id)
            
            if current is None or current.get('num_for_sale') is None:
                continue
                
            current_count = current['num_for_sale']
            current_price = current['price']
            current_currency = current['currency']
            
            previous = stats_cache.get(release_id, {})
            previous_count = previous.get('num_for_sale', -1)
            
            notification_id = f"{release_id}_{current_count}_{current_price}_{datetime.now().strftime('%Y%m%d')}"
            
            if previous_count == -1:
                logger.info(f"   📝 APPRENDIMENTO: {current_count} copie")
            
            elif current_count > previous_count and notification_id not in notified_ids:
                diff = current_count - previous_count
                action = f"+{diff} NUOVE COPIE"
                
                price_display = f"{current_currency} {current_price}" if current_price != 'N/D' else 'N/D'
                
                msg = (
                    f"🆕 <b>NUOVO ANNUNCIO RILEVATO!</b>\n\n"
                    f"🎸 <b>{artist}</b>\n"
                    f"💿 {title}\n\n"
                    f"📊 <b>{action}</b>\n"
                    f"💰 Prezzo più basso: <b>{price_display}</b>\n"
                    f"📦 Totale ora: <b>{current_count} copie</b>\n\n"
                    f"🔗 <a href='https://www.discogs.com/sell/list?release_id={release_id}'>VEDI COPIE</a>"
                )
                
                if send_telegram(msg):
                    notifications_sent += 1
                    notified_ids.add(notification_id)
            
            if previous_count != current_count:
                stats_cache[release_id] = {
                    'num_for_sale': current_count,
                    'price': current_price,
                    'currency': current_currency,
                    'artist': artist,
                    'title': title,
                    'last_check': time.time(),
                    'first_seen': previous.get('first_seen', datetime.now().isoformat())
                }
            
        except Exception as e:
            logger.error(f"❌ Errore: {e}")
    
    save_stats_cache(stats_cache)
    save_notified(notified_ids)
    logger.info(f"✅ Ciclo completato, {notifications_sent} notifiche")

# ================== ESECUZIONE ==================
if __name__ == "__main__":
    run_check()
    # Termina immediatamente dopo l'esecuzione
    sys.exit(0)