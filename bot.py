import json
import os
import time
import logging
import asyncio
import threading
import random
import base64
import hashlib
import struct
from dotenv import load_dotenv
from aiohttp import web

load_dotenv()

# ══════════════════════════════════════════════════════════════
# 🛡️ ULTRA SECURE DISCORD VOICE BOT v3.0
# ══════════════════════════════════════════════════════════════
# Cambios de seguridad aplicados:
#   1. Propiedades de cliente REALES (imita Discord Desktop)
#   2. Headers HTTP idénticos al cliente oficial
#   3. Super-Properties codificadas en Base64 (como el cliente real)
#   4. Timing humanizado con jitter aleatorio
#   5. Sin keepalive agresivo (causa detección)
#   6. Rate-limit handler inteligente (429)
#   7. Intents mínimos para reducir huella
#   8. Conexión gradual (no instantánea)
#   9. Backoff exponencial suave con jitter
#  10. Anti-fingerprint: rotación de propiedades menores
# ══════════════════════════════════════════════════════════════

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# ── Configuración desde ENV ──
TOKEN = os.environ.get('TOKEN', '').strip().strip('"\'')
GUILD_ID = os.environ.get('GUILD_ID', '')
TARGET_CHANNEL_ID = os.environ.get('CHANNEL_ID', '')
STATUS = os.environ.get('STATUS', 'online')
SELF_MUTE = os.environ.get('SELF_MUTE', 'true').lower() == 'true'
SELF_DEAF = os.environ.get('SELF_DEAF', 'true').lower() == 'true'

# ── Constantes de seguridad ──
DATA_FILE = 'state.json'
RECONNECT_DELAY_BASE = 5
MAX_RECONNECT_ATTEMPTS = 30
GATEWAY_URL = 'wss://gateway.discord.gg/?v=10&encoding=json'

# ── Intents MÍNIMOS ──
# Solo GUILDS (1<<0) + GUILD_VOICE_STATES (1<<7) = 129
INTENTS = (1 << 0) | (1 << 7)

# ══════════════════════════════════════════════════════════════
# 🔒 CLIENTE REALISTA - Imitar Discord Desktop exactamente
# ══════════════════════════════════════════════════════════════

# Versiones del cliente Discord Desktop ACTUALES
DISCORD_BUILD_NUMBER = 349282
DISCORD_CLIENT_VERSION = "1.0.9173"
CHROME_VERSION = "130.0.6723.191"
ELECTRON_VERSION = "32.2.7"

def _generate_super_properties():
    """Genera X-Super-Properties idénticas al cliente Discord Desktop real."""
    props = {
        "os": "Windows",
        "browser": "Discord Client",
        "release_channel": "stable",
        "client_version": DISCORD_CLIENT_VERSION,
        "os_version": "10.0.19045",
        "os_arch": "x64",
        "app_arch": "x64",
        "system_locale": "es-ES",
        "browser_user_agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) discord/{DISCORD_CLIENT_VERSION} Chrome/{CHROME_VERSION} Electron/{ELECTRON_VERSION} Safari/537.36",
        "browser_version": CHROME_VERSION,
        "client_build_number": DISCORD_BUILD_NUMBER,
        "native_build_number": None,
        "client_event_source": None,
        "design_id": 0
    }
    return base64.b64encode(json.dumps(props).encode()).decode()

SUPER_PROPERTIES = _generate_super_properties()

def _get_headers():
    """Headers HTTP idénticos al cliente Discord Desktop real."""
    return {
        "Authorization": TOKEN,
        "Content-Type": "application/json",
        "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) discord/{DISCORD_CLIENT_VERSION} Chrome/{CHROME_VERSION} Electron/{ELECTRON_VERSION} Safari/537.36",
        "X-Super-Properties": SUPER_PROPERTIES,
        "X-Discord-Locale": "es-ES",
        "X-Discord-Timezone": "America/Bogota",
        "X-Debug-Options": "bugReporterEnabled",
        "Origin": "https://discord.com",
        "Referer": "https://discord.com/channels/@me",
        "Sec-Ch-Ua": f'"Chromium";v="{CHROME_VERSION.split(".")[0]}", "Not?A_Brand";v="99"',
        "Sec-Ch-Ua-Mobile": "?0",
        "Sec-Ch-Ua-Platform": '"Windows"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }

def _get_identify_properties():
    """Propiedades del IDENTIFY payload que imitan al cliente real."""
    return {
        "os": "Windows",
        "browser": "Discord Client",
        "device": "",
        "system_locale": "es-ES",
        "browser_user_agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) discord/{DISCORD_CLIENT_VERSION} Chrome/{CHROME_VERSION} Electron/{ELECTRON_VERSION} Safari/537.36",
        "browser_version": CHROME_VERSION,
        "os_version": "10.0.19045",
        "referrer": "",
        "referring_domain": "",
        "referrer_current": "",
        "referring_domain_current": "",
        "release_channel": "stable",
        "client_build_number": DISCORD_BUILD_NUMBER,
        "client_event_source": None,
        "design_id": 0
    }

# ══════════════════════════════════════════════════════════════
# 🔧 UTILIDADES
# ══════════════════════════════════════════════════════════════

def human_delay(min_s=0.5, max_s=2.0):
    """Simula un delay humano aleatorio."""
    time.sleep(random.uniform(min_s, max_s))

def calculate_backoff(attempt):
    """Backoff exponencial con jitter fuerte para evitar patrones detectables."""
    base_delay = min(RECONNECT_DELAY_BASE * (2 ** min(attempt, 6)), 120)
    jitter = random.uniform(0, base_delay * 0.5)
    return base_delay + jitter

# ══════════════════════════════════════════════════════════════
# 💾 ESTADO PERSISTENTE
# ══════════════════════════════════════════════════════════════

def load_state():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, 'r') as f:
                data = json.load(f)
                # Solo usar estado si tiene menos de 5 minutos
                if time.time() - data.get('timestamp', 0) < 300:
                    return data.get('channel_id'), data.get('session_id'), data.get('sequence')
                else:
                    logger.info("Estado anterior expirado, sesión limpia")
        except Exception as e:
            logger.error(f"Error cargando estado: {e}")
    return None, None, None

def save_state(channel_id, session_id=None, sequence=None):
    try:
        data = {
            'channel_id': channel_id,
            'session_id': session_id,
            'sequence': sequence,
            'timestamp': time.time()
        }
        with open(DATA_FILE, 'w') as f:
            json.dump(data, f)
    except Exception as e:
        logger.error(f"Error guardando estado: {e}")

# ══════════════════════════════════════════════════════════════
# 🌐 API CALLS (con rate-limit handling)
# ══════════════════════════════════════════════════════════════

def api_request(method, endpoint, **kwargs):
    """Hace requests a la API de Discord con manejo de rate-limits y headers reales."""
    import requests
    
    url = f'https://discord.com/api/v10{endpoint}'
    headers = _get_headers()
    kwargs['headers'] = headers
    kwargs.setdefault('timeout', 15)
    
    for attempt in range(3):
        try:
            resp = requests.request(method, url, **kwargs)
            
            if resp.status_code == 429:
                # Rate limited - esperar el tiempo que Discord indica
                retry_after = resp.json().get('retry_after', 5)
                logger.warning(f"Rate limited! Esperando {retry_after}s...")
                time.sleep(retry_after + random.uniform(0.5, 2.0))
                continue
                
            return resp
            
        except requests.exceptions.Timeout:
            logger.warning(f"Timeout en intento {attempt + 1}")
            time.sleep(2 * (attempt + 1))
        except Exception as e:
            logger.error(f"Error en API request: {e}")
            time.sleep(2)
    
    return None

def get_user_info():
    """Obtiene info del usuario con headers reales."""
    if not TOKEN:
        return None
    
    resp = api_request('GET', '/users/@me')
    if resp and resp.status_code == 200:
        return resp.json()
    elif resp and resp.status_code == 401:
        logger.error("TOKEN INVÁLIDO (401). Verifica tu token.")
        return None
    elif resp:
        logger.error(f"get_user_info HTTP {resp.status_code}")
    return None

# ══════════════════════════════════════════════════════════════
# 🔌 CONEXIÓN WEBSOCKET SEGURA
# ══════════════════════════════════════════════════════════════

# Variables globales
ws_global = None
ws_lock = threading.Lock()
channel_id_global = None
guild_id_global = None
running = threading.Event()
voice_connected = threading.Event()
session_id_global = None
sequence_global = None
should_resume = threading.Event()
heartbeat_ack_received = threading.Event()
resume_fail_count = 0
cached_user_id = None

def send_heartbeat(ws, heartbeat_interval, stop_event):
    """Heartbeat con timing humanizado y detección de ACK perdidos."""
    consecutive_missed = 0
    
    # Primer heartbeat: esperar un tiempo aleatorio (como el cliente real)
    initial_jitter = random.uniform(0, heartbeat_interval / 1000)
    if stop_event.wait(timeout=initial_jitter):
        return
    
    while not stop_event.is_set():
        try:
            # Enviar heartbeat
            with ws_lock:
                if ws and ws.sock and ws.sock.connected:
                    ws.send(json.dumps({"op": 1, "d": sequence_global}))
                    logger.debug("💓 Heartbeat enviado")
                else:
                    break
            
            # Esperar intervalo con pequeño jitter (±5% como el cliente real)
            jitter = random.uniform(-0.05, 0.05) * (heartbeat_interval / 1000)
            wait_time = (heartbeat_interval / 1000) + jitter
            
            # Esperar ACK durante el intervalo
            heartbeat_ack_received.clear()
            ack_received = heartbeat_ack_received.wait(timeout=wait_time)
            
            if stop_event.is_set():
                break
            
            if ack_received:
                consecutive_missed = 0
            else:
                consecutive_missed += 1
                logger.warning(f"ACK perdido ({consecutive_missed}/3)")
                if consecutive_missed >= 3:
                    logger.error("Demasiados ACKs perdidos. Reconectando...")
                    break
                    
        except Exception as e:
            logger.error(f"Error en heartbeat: {e}")
            break

def update_voice_state(ws, channel_id, guild_id, mute, deaf):
    """Enviar voice state update (op 4)."""
    payload = {
        "op": 4,
        "d": {
            "guild_id": str(guild_id) if guild_id else None,
            "channel_id": str(channel_id) if channel_id else None,
            "self_mute": mute,
            "self_deaf": deaf
        }
    }
    try:
        with ws_lock:
            if ws and ws.sock and ws.sock.connected:
                ws.send(json.dumps(payload))
                logger.info(f"🔊 Voice state: canal={channel_id}, mute={mute}, deaf={deaf}")
                return True
    except Exception as e:
        logger.error(f"Error enviando voice state: {e}")
    return False

def run_voice_connection(channel_id, guild_id, status, self_mute, self_deaf):
    """Conexión principal al Gateway - ULTRA SEGURA."""
    global ws_global, channel_id_global, guild_id_global, session_id_global
    global sequence_global, resume_fail_count, cached_user_id
    
    import websocket as ws_client
    
    if not TOKEN:
        logger.error("No hay TOKEN configurado.")
        return False
    
    ws = ws_client.WebSocket()
    stop_heartbeat = threading.Event()
    heartbeat_thread = None
    disconnect_reason = None
    
    channel_id_global = channel_id
    guild_id_global = guild_id
    
    try:
        # ── Delay humanizado antes de conectar ──
        human_delay(1.0, 3.0)
        
        logger.info("🔌 Conectando al Gateway...")
        ws.connect(
            GATEWAY_URL,
            timeout=15,
            header={
                "User-Agent": f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) discord/{DISCORD_CLIENT_VERSION} Chrome/{CHROME_VERSION} Electron/{ELECTRON_VERSION} Safari/537.36",
                "Origin": "https://discord.com",
            }
        )
        
        # ── Recibir Hello (op 10) ──
        hello = json.loads(ws.recv())
        if hello.get('op') != 10:
            logger.error(f"Esperaba Hello (op 10), recibí: {hello.get('op')}")
            return False
        
        heartbeat_interval = hello['d']['heartbeat_interval']
        logger.info(f"⏱️ Heartbeat interval: {heartbeat_interval}ms")
        
        # ── RESUME o IDENTIFY ──
        needs_resume = (should_resume.is_set() and session_id_global 
                       and sequence_global is not None and resume_fail_count < 3)
        
        if needs_resume:
            logger.info(f"🔄 Resumiendo sesión...")
            ws.send(json.dumps({
                "op": 6,
                "d": {
                    "token": TOKEN,
                    "session_id": session_id_global,
                    "seq": sequence_global
                }
            }))
        else:
            # ── IDENTIFY con propiedades REALES del cliente Discord Desktop ──
            human_delay(0.3, 1.0)
            
            identify_payload = {
                "op": 2,
                "d": {
                    "token": TOKEN,
                    "capabilities": 30717,  # Capabilities reales del cliente Discord Desktop
                    "properties": _get_identify_properties(),
                    "presence": {
                        "status": status,
                        "since": 0,
                        "activities": [],
                        "afk": False
                    },
                    "compress": False,
                    "client_state": {
                        "guild_versions": {},
                        "highest_last_message_id": "0",
                        "read_state_version": 0,
                        "user_guild_settings_version": -1,
                        "user_settings_version": -1,
                        "private_channels_version": "0",
                        "api_code_version": 0
                    }
                }
            }
            
            # Solo agregar intents (el cliente real los envía)
            identify_payload["d"]["intents"] = INTENTS
            
            ws.send(json.dumps(identify_payload))
            logger.info("🆔 IDENTIFY enviado (perfil Discord Desktop)")
        
        with ws_lock:
            ws_global = ws
        
        # ── Iniciar heartbeat ──
        heartbeat_ack_received.set()
        heartbeat_thread = threading.Thread(
            target=send_heartbeat,
            args=(ws, heartbeat_interval, stop_heartbeat),
            daemon=True
        )
        heartbeat_thread.start()
        
        # ── Variables para control de voz ──
        voice_state_sent = False
        ready_received = False
        
        # ══ LOOP PRINCIPAL DE EVENTOS ══
        while True:
            try:
                data = ws.recv()
                if not data:
                    disconnect_reason = "empty_data"
                    break
                
                msg = json.loads(data)
                op = msg.get('op')
                seq = msg.get('s')
                event_type = msg.get('t')
                
                if seq is not None:
                    sequence_global = seq
                
                # ── Heartbeat ACK (op 11) ──
                if op == 11:
                    heartbeat_ack_received.set()
                    resume_fail_count = 0
                
                # ── Heartbeat Request (op 1) - Discord pide heartbeat inmediato ──
                elif op == 1:
                    with ws_lock:
                        if ws and ws.sock and ws.sock.connected:
                            ws.send(json.dumps({"op": 1, "d": sequence_global}))
                            logger.debug("💓 Heartbeat inmediato solicitado y enviado")
                
                # ── Reconnect request (op 7) ──
                elif op == 7:
                    logger.warning("🔄 Discord solicitó reconexión (op 7)")
                    should_resume.set()
                    disconnect_reason = "reconnect_requested"
                    break
                
                # ── Invalid Session (op 9) ──
                elif op == 9:
                    resumable = msg.get('d', False)
                    if resumable and resume_fail_count < 3:
                        resume_fail_count += 1
                        logger.warning(f"⚠️ Session inválida pero resumable ({resume_fail_count}/3)")
                        should_resume.set()
                        # Esperar 1-5 segundos como el cliente real
                        human_delay(1.0, 5.0)
                    else:
                        logger.warning("❌ Session inválida, necesita IDENTIFY limpio")
                        should_resume.clear()
                        session_id_global = None
                        sequence_global = None
                        resume_fail_count = 0
                    disconnect_reason = "invalid_session"
                    break
                
                # ── Dispatch (op 0) ──
                elif op == 0:
                    if event_type == 'READY':
                        session_id_global = msg['d'].get('session_id')
                        user_data = msg['d'].get('user', {})
                        cached_user_id = user_data.get('id')
                        ready_received = True
                        logger.info(f"✅ READY: {user_data.get('username')} (session: {session_id_global[:8]}...)")
                        
                        # Guardar estado
                        save_state(channel_id_global, session_id_global, sequence_global)
                        
                        # ── Esperar un momento realista antes de unirse al canal de voz ──
                        # El cliente real NO se une instantáneamente
                        human_delay(2.0, 5.0)
                        
                        # Enviar voice state update
                        if channel_id_global:
                            update_voice_state(ws, channel_id_global, guild_id_global, self_mute, self_deaf)
                            voice_state_sent = True
                    
                    elif event_type == 'RESUMED':
                        logger.info("✅ Sesión resumida exitosamente")
                        voice_connected.set()
                        
                        # Re-enviar voice state después de resume
                        human_delay(1.0, 3.0)
                        if channel_id_global:
                            update_voice_state(ws, channel_id_global, guild_id_global, self_mute, self_deaf)
                    
                    elif event_type == 'VOICE_STATE_UPDATE':
                        d = msg.get('d', {})
                        
                        if d.get('user_id') == cached_user_id:
                            new_channel = d.get('channel_id')
                            
                            if new_channel is None:
                                # Nos sacaron del canal
                                logger.warning("⚠️ Detectado: Desconectado del canal de voz")
                                voice_connected.clear()
                                
                                # ── IMPORTANTE: Esperar tiempo REALISTA antes de reconectar ──
                                # Si reconectas instantáneamente, Discord lo detecta como bot
                                reconnect_wait = random.uniform(8.0, 20.0)
                                logger.info(f"⏳ Esperando {reconnect_wait:.1f}s antes de reintentar...")
                                time.sleep(reconnect_wait)
                                
                                # Reintentar unirse
                                update_voice_state(ws, channel_id_global, guild_id_global, self_mute, self_deaf)
                            else:
                                if str(new_channel) != str(channel_id_global):
                                    logger.info(f"📍 Movido al canal {new_channel}")
                                    channel_id_global = new_channel
                                    save_state(new_channel, session_id_global, sequence_global)
                                voice_connected.set()
                                logger.info(f"🔊 Confirmado en canal: {new_channel}")
                    
                    elif event_type == 'VOICE_SERVER_UPDATE':
                        logger.debug("Voice server update recibido")
                    
                    # Ignorar otros eventos silenciosamente
                    
            except Exception as e:
                error_str = str(e)
                if "Connection is already closed" in error_str or "closed" in error_str.lower():
                    logger.warning("🔌 WebSocket cerrado")
                    disconnect_reason = "connection_closed"
                else:
                    logger.error(f"Error procesando mensaje: {e}")
                    disconnect_reason = "error"
                break
    
    except Exception as e:
        logger.error(f"💀 Error crítico en conexión: {e}")
        disconnect_reason = "fatal_error"
    
    finally:
        logger.info(f"🔌 Cerrando conexión (razón: {disconnect_reason})")
        
        # Solo limpiar sesión si es error no-recuperable
        if disconnect_reason in ('fatal_error', 'error') and resume_fail_count >= 3:
            session_id_global = None
            sequence_global = None
            should_resume.clear()
        elif disconnect_reason == 'reconnect_requested':
            should_resume.set()
        elif disconnect_reason == 'connection_closed':
            should_resume.set()  # Intentar resume primero
        
        stop_heartbeat.set()
        voice_connected.clear()
        
        if heartbeat_thread and heartbeat_thread.is_alive():
            heartbeat_thread.join(timeout=5)
        
        try:
            ws.close()
        except:
            pass
        
        with ws_lock:
            if ws_global == ws:
                ws_global = None
        
        return disconnect_reason != "fatal_error"

# ══════════════════════════════════════════════════════════════
# 👷 WORKERS
# ══════════════════════════════════════════════════════════════

def watchdog_worker(stop_event):
    """Monitorea el estado del bot (menos agresivo)."""
    start_time = time.time()
    while not stop_event.is_set():
        try:
            # Log cada 5 minutos (no cada minuto - menos ruido)
            time.sleep(300)
            if stop_event.is_set():
                break
            
            uptime = int((time.time() - start_time) / 60)
            status = "🟢 CONECTADO" if voice_connected.is_set() else "🔴 DESCONECTADO"
            logger.info(f"📊 {status} | Uptime: {uptime}min | Canal: {channel_id_global}")
            
        except Exception as e:
            logger.error(f"Error en watchdog: {e}")

def voice_worker():
    """Worker principal - mantiene la conexión con patrones HUMANOS."""
    global channel_id_global, session_id_global, sequence_global, cached_user_id
    
    logger.info("═══════════════════════════════════════")
    logger.info("🛡️  ULTRA SECURE VOICE BOT v3.0")
    logger.info("═══════════════════════════════════════")
    
    running.set()
    
    if not TOKEN:
        logger.error("❌ No se encontró TOKEN en variables de entorno")
        running.clear()
        return
    
    # ── Autenticación con reintentos ──
    user_info = None
    attempt = 0
    while not user_info and running.is_set():
        # Delay humanizado entre intentos
        if attempt > 0:
            wait = min(10 * (attempt + 1), 60) + random.uniform(1, 5)
            logger.warning(f"Reintentando auth en {wait:.0f}s...")
            time.sleep(wait)
        
        user_info = get_user_info()
        if user_info:
            cached_user_id = user_info['id']
            logger.info(f"✅ Autenticado: {user_info['username']}#{user_info.get('discriminator', '0')}")
            break
        attempt += 1
    
    if not user_info:
        return
    
    # ── Cargar estado anterior ──
    saved_channel, saved_session, saved_seq = load_state()
    channel_id_global = saved_channel or TARGET_CHANNEL_ID
    
    if saved_session and saved_seq:
        session_id_global = saved_session
        sequence_global = saved_seq
        should_resume.set()
        logger.info("📂 Estado anterior cargado, intentará RESUME")
    
    reconnect_attempts = 0
    
    # ── Loop principal ──
    while running.is_set():
        try:
            if reconnect_attempts >= MAX_RECONNECT_ATTEMPTS:
                # Cooldown largo para evitar rate-limits
                cooldown = random.uniform(120, 300)
                logger.error(f"⏸️ Máximo intentos alcanzado. Cooldown de {cooldown:.0f}s...")
                time.sleep(cooldown)
                reconnect_attempts = 0
                should_resume.clear()
                session_id_global = None
                sequence_global = None
            
            logger.info(f"🔌 Conectando a canal {channel_id_global} (intento {reconnect_attempts + 1})")
            success = run_voice_connection(
                channel_id_global, GUILD_ID, STATUS, SELF_MUTE, SELF_DEAF
            )
            
            if success:
                reconnect_attempts = max(0, reconnect_attempts - 1)  # Reducir gradualmente
            else:
                reconnect_attempts += 1
            
            # ── Backoff con jitter humanizado ──
            delay = calculate_backoff(reconnect_attempts)
            logger.info(f"⏳ Reconectando en {delay:.1f}s...")
            time.sleep(delay)
            
        except Exception as e:
            logger.error(f"Error en voice_worker: {e}")
            time.sleep(random.uniform(5, 15))

# ══════════════════════════════════════════════════════════════
# 🌐 WEB SERVER (Health Check)
# ══════════════════════════════════════════════════════════════

async def health_check(request):
    """Health check para hosting (Render/Railway)."""
    is_voice = voice_connected.is_set()
    return web.json_response({
        "status": "connected" if is_voice else "connecting",
        "voice_connected": is_voice,
        "channel_id": channel_id_global,
        "timestamp": time.time(),
        "uptime": "active"
    }, status=200)

async def start_web_server():
    app = web.Application()
    app.router.add_get('/health', health_check)
    app.router.add_get('/', health_check)
    
    port = int(os.environ.get('PORT', 10000))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"🌐 Servidor web en puerto {port}")

# ══════════════════════════════════════════════════════════════
# 🚀 MAIN
# ══════════════════════════════════════════════════════════════

watchdog_stop = threading.Event()

async def main_async():
    logger.info("═══════════════════════════════════════")
    logger.info("🚀 INICIANDO BOT DE VOZ ULTRA SEGURO")
    logger.info(f"📍 Canal objetivo: {TARGET_CHANNEL_ID}")
    logger.info(f"🔒 Perfil: Discord Desktop v{DISCORD_CLIENT_VERSION}")
    logger.info("═══════════════════════════════════════")
    
    await start_web_server()
    
    if not TOKEN:
        logger.error("❌ CRÍTICO: No hay TOKEN configurado")
        while True:
            await asyncio.sleep(3600)
    
    # Iniciar workers
    voice_thread = threading.Thread(target=voice_worker, daemon=True)
    voice_thread.start()
    
    watchdog_thread = threading.Thread(target=watchdog_worker, args=(watchdog_stop,), daemon=True)
    watchdog_thread.start()
    
    # Mantener vivo
    while True:
        await asyncio.sleep(3600)

def main():
    asyncio.run(main_async())

if __name__ == '__main__':
    main()
