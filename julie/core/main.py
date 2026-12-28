"""Julie core FastAPI application."""

import json
import uuid
import asyncio
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded

try:
    from brain.model_client import answer_with_llm, classify_with_llm, parse_classifier_json, amplify_prompt
    from brain.prompt_builder import build_prompt
    from core.config import get_config
    from core.database import close_db, init_db
    from core.memory import get_recent_turns, get_relevant_memories, save_conversation_turn
    from core.router import ClassifiedIntent, IntentType, classify_intent
    from core.security import SecurityZone, action_name_for_params, classify_zone, describe_zone
    from core.token_tracker import log_token_usage
    from core.tool_executor import execute_intent
    from core.scheduler import get_scheduler
    from core.cache import get_cached_response, set_cached_response
    from core.agent_core import execute_with_verification
    from core.cursor_tracker import cursor_tracker
    import core.whatsapp_gateway as whatsapp_gateway
    from core.state_manager import SystemMode, get_current_mode, set_mode
    from tools.dictation_tools import paste_text_to_cursor
    from tools.window_capture import list_windows
    from tools.screen_tools import CaptureGrant, vision_preflight
except ImportError:
    from julie.brain.model_client import answer_with_llm, classify_with_llm, parse_classifier_json, amplify_prompt
    from julie.brain.prompt_builder import build_prompt
    from julie.core.config import get_config
    from julie.core.database import close_db, init_db
    from julie.core.memory import get_recent_turns, get_relevant_memories, save_conversation_turn
    from julie.core.router import ClassifiedIntent, IntentType, classify_intent
    from julie.core.security import SecurityZone, action_name_for_params, classify_zone, describe_zone
    from julie.core.token_tracker import log_token_usage
    from julie.core.tool_executor import execute_intent
    from julie.core.scheduler import get_scheduler
    from julie.core.cache import get_cached_response, set_cached_response
    from julie.core.agent_core import execute_with_verification
    from julie.core.cursor_tracker import cursor_tracker
    import julie.core.whatsapp_gateway as whatsapp_gateway
    from julie.core.state_manager import SystemMode, get_current_mode, set_mode
    from julie.tools.dictation_tools import paste_text_to_cursor
    from julie.tools.window_capture import list_windows
    from julie.tools.screen_tools import CaptureGrant, vision_preflight


app = FastAPI(title="Julie Core", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

limiter = Limiter(key_func=get_remote_address, default_limits=["50/hour"])
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

config = get_config()
db = None
active_connections = []
cursor_connections = []
pending_actions = {}
pending_captures = {}

CONFIRMATION_TIMEOUT_SECONDS = 5
CAPTURE_SELECTION_TIMEOUT_SECONDS = 60
CAPTURE_UI_ORIGINS = frozenset({
    "http://tauri.localhost", "tauri://localhost",
    "http://localhost:1420", "http://127.0.0.1:1420",
})


async def broadcast_state(state: str) -> None:
    """Broadcast Julie's current state to all connected WebSocket clients (e.g. the HUD)."""
    msg = {"type": "STATE_CHANGE", "payload": {"state": state}}
    dead = []
    for conn in active_connections:
        try:
            await conn.send_json(msg)
        except Exception:
            dead.append(conn)
    for conn in dead:
        if conn in active_connections:
            active_connections.remove(conn)

async def broadcast_audio(wav_bytes: bytes) -> None:
    """Broadcast raw WAV audio to all connected WebSocket clients."""
    dead = []
    for conn in active_connections:
        try:
            await conn.send_bytes(wav_bytes)
        except Exception:
            dead.append(conn)
    for conn in dead:
        if conn in active_connections:
            active_connections.remove(conn)

async def broadcast_cursor(payload: dict) -> None:
    """Broadcast cursor coordinates to the CursorOverlay."""
    dead = []
    for conn in cursor_connections:
        try:
            await conn.send_json(payload)
        except Exception:
            dead.append(conn)
    for conn in dead:
        if conn in cursor_connections:
            cursor_connections.remove(conn)


fastapi_loop = None

def sync_broadcast_audio(wav_bytes):
    if fastapi_loop and fastapi_loop.is_running():
        import asyncio
        asyncio.run_coroutine_threadsafe(broadcast_audio(wav_bytes), fastapi_loop)

@app.on_event("startup")
async def startup_event():
    """Initialize database and log startup."""
    global db, fastapi_loop
    import asyncio
    fastapi_loop = asyncio.get_running_loop()
    
    import julie.voice.speaker as speaker
    speaker.set_audio_callback(sync_broadcast_audio)
    
    logger.add(
        Path(config.julie_data_dir) / "julie.log",
        rotation="500 MB",
        retention="7 days",
    )

    logger.info("Julie core starting...")
    db = await init_db(config.db_path)
    logger.info(f"Database initialized at {config.db_path}")
    logger.info(f"WebSocket: ws://127.0.0.1:{config.julie_port_ws}")
    logger.info(f"HTTP: http://127.0.0.1:{config.julie_port_http}")
    await get_scheduler().start()
    cursor_tracker.start(broadcast_cursor)
    logger.info("Ready.")


@app.on_event("shutdown")
async def shutdown_event():
    """Cleanup."""
    global db
    if db:
        await close_db(db)
    await get_scheduler().stop()
    cursor_tracker.stop()
    logger.info("Julie core shutting down.")


@app.get("/health")
async def health():
    """Health check."""
    return {
        "status": "ok",
        "version": "1.0.0",
        "timestamp": datetime.utcnow().isoformat(),
    }


@app.get("/config")
async def get_app_config():
    """Return current config with sensitive fields omitted."""
    return {
        "wake_word": config.julie_wake_word,
        "voice": config.julie_voice,
        "log_level": config.julie_log_level,
        "ws_port": config.julie_port_ws,
        "http_port": config.julie_port_http,
    }


@app.get("/webhook/whatsapp")
async def verify_whatsapp_webhook(request: Request):
    """Webhook verification for Meta Cloud API."""
    mode = request.query_params.get("hub.mode")
    token = request.query_params.get("hub.verify_token")
    challenge = request.query_params.get("hub.challenge")

    if mode and token:
        if mode == "subscribe" and token == config.whatsapp_verify_token:
            logger.info("WhatsApp webhook verified successfully.")
            return int(challenge)
        else:
            return {"error": "Verification failed"}
    return {"error": "Missing parameters"}


@app.post("/webhook/whatsapp")
async def receive_whatsapp_webhook(request: Request):
    """Receive messages from WhatsApp."""
    data = await request.json()
    logger.debug(f"WhatsApp webhook received: {data}")

    try:
        if data.get("object") == "whatsapp_business_account":
            for entry in data.get("entry", []):
                for change in entry.get("changes", []):
                    value = change.get("value", {})
                    if "messages" in value:
                        for msg in value["messages"]:
                            if msg.get("type") == "text":
                                sender_phone = msg["from"]
                                text = msg["text"]["body"].strip()
                                msg_id = msg["id"]
                                
                                # 1. Security Check: Is number allowed?
                                if not whatsapp_gateway.is_number_allowed(sender_phone):
                                    logger.warning(f"Unauthorized WhatsApp message from {sender_phone}")
                                    continue
                                    
                                # 2. Check for confirmation replies
                                if sender_phone in whatsapp_gateway.whatsapp_pending_actions:
                                    if text.lower() == "confirm":
                                        action_id = whatsapp_gateway.whatsapp_pending_actions.pop(sender_phone)
                                        # Process confirmation
                                        conf_payload = {"action_id": action_id, "decision": "confirm"}
                                        resp = await handle_confirmation(conf_payload)
                                        await whatsapp_gateway.send_whatsapp_message(sender_phone, resp.get("response", "Action confirmed."))
                                        return {"status": "ok"}
                                    elif text.lower() == "cancel":
                                        whatsapp_gateway.whatsapp_pending_actions.pop(sender_phone)
                                        await whatsapp_gateway.send_whatsapp_message(sender_phone, "Action cancelled.")
                                        return {"status": "ok"}
                                
                                # 3. Normal input routing
                                payload = {
                                    "text": text,
                                    "source": "whatsapp",
                                    "session_id": f"whatsapp_{sender_phone}"
                                }
                                
                                # Route it through the core pipeline
                                response = await handle_user_input(payload, msg_id)
                                
                                # 4. Handle YELLOW zones
                                if response.get("needs_confirmation"):
                                    whatsapp_gateway.whatsapp_pending_actions[sender_phone] = response["action_id"]
                                    confirm_msg = f"{response['response']}\n\nReply 'confirm' to execute, or 'cancel' to abort."
                                    await whatsapp_gateway.send_whatsapp_message(sender_phone, confirm_msg)
                                else:
                                    # Normal response
                                    await whatsapp_gateway.send_whatsapp_message(sender_phone, response.get("response", "Done."))
    except Exception as e:
        logger.error(f"Error processing WhatsApp webhook: {e}")

    return {"status": "ok"}


@app.websocket("/ws/cursor")
async def cursor_websocket_endpoint(websocket: WebSocket):
    """Dedicated WebSocket endpoint for streaming cursor coords at high frequency."""
    await websocket.accept()
    cursor_connections.append(websocket)
    try:
        while True:
            await websocket.receive_text() # Ignore incoming
    except WebSocketDisconnect:
        if websocket in cursor_connections:
            cursor_connections.remove(websocket)
    except Exception as exc:
        if websocket in cursor_connections:
            cursor_connections.remove(websocket)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """WebSocket endpoint for UI, voice, and terminal clients."""
    await websocket.accept()
    active_connections.append(websocket)
    logger.info(f"Client connected. Total: {len(active_connections)}")

    try:
        while True:
            message = await websocket.receive_text()
            data = json.loads(message)

            msg_type = data.get("type")
            msg_id = data.get("id", str(uuid.uuid4()))
            payload = data.get("payload", {})

            logger.info(f"Received WS Message: {msg_type} | {msg_id}")

            if msg_type in {"USER_INPUT_TEXT", "USER_INPUT_VOICE"}:
                # Apply global rate limit logic to WebSocket manually using limiter
                client_ip = websocket.client.host if websocket.client else "127.0.0.1"
                try:
                    from limits import parse
                    if not limiter.limiter.hit(parse("50/minute"), client_ip):
                        response = {"success": False, "error": "Rate limit exceeded (50/minute). Please try again later."}
                        await websocket.send_json({
                            "type": f"{msg_type}_RESPONSE",
                            "id": msg_id,
                            "timestamp": datetime.utcnow().isoformat(),
                            "payload": response,
                        })
                        continue
                except Exception as e:
                    logger.error(f"Rate limit hit error: {e}")

                # Broadcast LISTENING -> THINKING state transitions to the HUD
                if payload.get("source") == "voice":
                    await broadcast_state("THINKING")
                
                response = await handle_user_input(
                    payload, msg_id, connection_owner=id(websocket),
                    capture_ui_trusted=websocket.headers.get("origin") in CAPTURE_UI_ORIGINS,
                )
                
                is_dictate_mode = (get_current_mode() == SystemMode.DICTATE)

                should_speak = (
                    payload.get("source") == "voice" and response.get("response")
                    and not is_dictate_mode and not response.get("needs_capture_selection")
                    and not response.get("needs_confirmation")
                )
            elif msg_type == "CONFIRM_ACTION":
                response = await handle_confirmation(payload)
            elif msg_type == "CONFIRM_CAPTURE":
                if websocket.headers.get("origin") not in CAPTURE_UI_ORIGINS:
                    response = {"success": False, "error": "Capture approval requires the desktop UI"}
                else:
                    response = await handle_capture_confirmation(payload, connection_owner=id(websocket))
            elif msg_type == "STATE_CHANGE":
                state = payload.get("state")
                if state in {"IDLE", "LISTENING", "THINKING", "SPEAKING"}:
                    await broadcast_state(state)
                    response = {"success": True}
                else:
                    response = {"success": False, "error": "Invalid state"}
            elif msg_type in {"HEALTH_CHECK", "HEARTBEAT"}:
                response = {"status": "ok"}
            else:
                response = {"success": False, "error": f"Unknown message type: {msg_type}"}

            await websocket.send_json(
                {
                    "type": f"{msg_type}_RESPONSE",
                    "id": msg_id,
                    "timestamp": datetime.utcnow().isoformat(),
                    "payload": response,
                }
            )
            if msg_type in {"USER_INPUT_TEXT", "USER_INPUT_VOICE"}:
                if should_speak:
                    import julie.voice.speaker as speaker
                    await broadcast_state("SPEAKING")
                    await asyncio.to_thread(speaker.speak, response["response"])
                    await asyncio.to_thread(speaker.get_speaker().tts_queue.join)
                await broadcast_state("IDLE")

    except WebSocketDisconnect:
        active_connections.remove(websocket)
        logger.info(f"Client disconnected. Total: {len(active_connections)}")
    except Exception as exc:
        logger.error(f"WebSocket error: {exc}")
        if websocket in active_connections:
            active_connections.remove(websocket)
    finally:
        for action_id, pending in list(pending_captures.items()):
            if pending["owner"] == id(websocket):
                pending_captures.pop(action_id, None)


async def handle_capture_confirmation(payload: dict, *, connection_owner: int) -> dict:
    """Approve one selected window for one screen question."""
    action_id = payload.get("action_id")
    pending = pending_captures.get(action_id)
    if pending is None or pending["owner"] != connection_owner:
        return {"success": False, "error": "Unknown capture request"}
    pending_captures.pop(action_id, None)  # A decision consumes the request.
    if payload.get("decision") != "confirm":
        return {"success": True, "response": "Screen sharing cancelled"}
    if time.monotonic() - pending["created_at"] > CAPTURE_SELECTION_TIMEOUT_SECONDS:
        return {"success": False, "error": "Screen sharing request expired"}
    selected = str(payload.get("window_id", ""))
    binding = next((w for w in pending["windows"] if str(w.hwnd) == selected), None)
    if binding is None:
        return {"success": False, "error": "Choose one of the listed windows"}
    grant = CaptureGrant(binding, time.monotonic())
    result = await execute_with_verification(pending["classified"], db=db, capture_grant=grant)
    return {"success": result.get("success", False), "response": format_execution_response(result),
            "detail": result}


async def handle_confirmation(payload: dict) -> dict:
    """Confirm or cancel a pending YELLOW action."""
    action_id = payload.get("action_id")
    decision = payload.get("decision")
    if not action_id or action_id not in pending_actions:
        return {"success": False, "error": "Unknown or expired action_id"}

    pending = pending_actions.pop(action_id)
    if decision != "confirm":
        return {"success": True, "response": "Cancelled", "action_id": action_id}

    created_at = datetime.fromisoformat(pending["created_at"])
    age_seconds = (datetime.utcnow() - created_at).total_seconds()
    if age_seconds > CONFIRMATION_TIMEOUT_SECONDS:
        return {"success": False, "response": "Confirmation timed out", "action_id": action_id}

    exec_result = await execute_with_verification(pending["classified"], db=db, confirmed=True)
    response_text = format_execution_response(exec_result)
    try:
        await save_conversation_turn(
            db,
            session_id=pending.get("payload", {}).get("session_id", "default"),
            role="julie",
            content=str(response_text),
            intent_type=pending["classified"].intent_type.value,
        )
    except Exception:
        pass
    return {"success": exec_result.get("success", False), "response": response_text, "detail": exec_result}


async def handle_user_input(payload: dict, msg_id: str, connection_owner: int | None = None,
                            capture_ui_trusted: bool = False) -> dict:
    """Handle user input from text or voice."""
    text = payload.get("text", "").strip()
    source = payload.get("source", "unknown")
    session_id = payload.get("session_id", "default")

    if not text:
        return {"success": False, "error": "Empty input"}

    logger.info(f"Input from {source}: {text}")

    text_lower = text.lower().strip()
    is_exit_dictate = any(phrase in text_lower for phrase in ["exit dictate mode", "switch off dictate mode", "disable dictate mode", "turn off dictate mode", "stop dictate mode", "stop dictating"])
    is_enter_dictate = any(phrase in text_lower for phrase in ["enter dictate mode", "switch on dictate mode", "enable dictate mode", "turn on dictate mode", "start dictate mode", "start dictating"])
    
    current_mode = get_current_mode()
    
    if current_mode == SystemMode.DICTATE and is_exit_dictate:
        set_mode("normal")
        response_text = "I've turned off dictate mode."
        try:
            if db:
                await save_conversation_turn(db, session_id=session_id, role="user", content=text, intent_type="system_action")
                await save_conversation_turn(db, session_id=session_id, role="julie", content=response_text, intent_type="system_action")
        except Exception:
            pass
        return {
            "success": True,
            "response": response_text,
            "intent": "system_action",
            "zone": "green",
            "params": {},
            "detail": {"success": True}
        }
        
    if is_enter_dictate:
        set_mode("dictate")
        response_text = "Dictate mode enabled. Speak in plain English, and I will amplify and type it out at your cursor."
        try:
            if db:
                await save_conversation_turn(db, session_id=session_id, role="user", content=text, intent_type="system_action")
                await save_conversation_turn(db, session_id=session_id, role="julie", content=response_text, intent_type="system_action")
        except Exception:
            pass
        return {
            "success": True,
            "response": response_text,
            "intent": "system_action",
            "zone": "green",
            "params": {},
            "detail": {"success": True}
        }
        
    if current_mode == SystemMode.DICTATE:
        logger.info(f"Dictation Mode: Amplifying prompt: '{text}'...")
        try:
            if db:
                await save_conversation_turn(db, session_id=session_id, role="user", content=text, intent_type="dictate")
        except Exception:
            pass
            
        llm_result = await amplify_prompt(text)
        if not llm_result.success:
            logger.error(f"Prompt Amplifier failed: {llm_result.error}")
            return {
                "success": False,
                "response": "Failed to amplify text.",
                "intent": "contextual_action",
                "zone": "green",
                "params": {},
                "detail": {"success": False, "error": llm_result.error}
            }
            
        amplified_text = llm_result.content.strip()
        logger.success(f"Amplified to: '{amplified_text}'")
        
        paste_success = await paste_text_to_cursor(amplified_text)
        
        try:
            if db:
                await save_conversation_turn(db, session_id=session_id, role="julie", content=amplified_text, intent_type="dictate")
        except Exception:
            pass
            
        return {
            "success": paste_success,
            "response": "",  # Empty response so it remains silent
            "intent": "contextual_action",
            "zone": "green",
            "params": {"text": amplified_text},
            "detail": {"success": paste_success, "response": amplified_text}
        }

    classified = await classify_user_input(text)
    logger.info(f"Intent: {classified.intent_type.value} (confidence: {classified.confidence:.2f})")

    if classified.intent_type == IntentType.SCREEN_ACTION:
        if connection_owner is None or not capture_ui_trusted:
            return {"success": False, "error": "Screen sharing needs the desktop consent dialog"}
        preflight = await vision_preflight()
        if not preflight["success"]:
            return {"success": False, "error": "Gemma vision is unavailable; no window was captured. "
                    + preflight["error"]}
        for old_id, old in list(pending_captures.items()):
            if old["owner"] == connection_owner or time.monotonic() - old["created_at"] > CAPTURE_SELECTION_TIMEOUT_SECONDS:
                pending_captures.pop(old_id, None)
        try:
            windows = await asyncio.to_thread(list_windows)
        except (RuntimeError, OSError, ImportError) as exc:
            return {"success": False, "error": f"Cannot list shareable windows: {exc}"}
        if not windows:
            return {"success": False, "error": "No shareable app window is available"}
        action_id = str(uuid.uuid4())
        pending_captures[action_id] = {
            "owner": connection_owner,
            "created_at": time.monotonic(),
            "classified": classified,
            "windows": windows,
        }
        return {
            "success": True,
            "needs_capture_selection": True,
            "action_id": action_id,
            "response": "Choose one app window to share with hosted Gemma 4 for this question. "
                        "Free-tier content may be used to improve Google's products.",
            "windows": [w.display() for w in windows],
        }

    try:
        await save_conversation_turn(
            db,
            session_id=session_id,
            role="user",
            content=text,
            intent_type=classified.intent_type.value,
            tokens_used=1 if classified.used_llm else 0,
        )
    except Exception as exc:
        logger.warning(f"Failed to save conversation turn: {exc}")

    if classified.params.get("clarification_question"):
        response_text = classified.params["clarification_question"]
        return {
            "success": True,
            "response": response_text,
            "intent": classified.intent_type.value,
            "confidence": classified.confidence,
            "zone": SecurityZone.GREEN.value,
            "params": classified.params,
        }

    action_name = action_name_for_params(classified.intent_type.value, classified.params)
    zone = classify_zone(action_name)

    logger.info(f"Security zone: {zone.value} | {describe_zone(zone)}")

    if zone == SecurityZone.RED:
        response_text = f"I can't do that. {action_name} is blocked because it touches protected system areas."
        return {
            "success": False,
            "response": response_text,
            "intent": classified.intent_type.value,
            "zone": zone.value,
        }

    if zone == SecurityZone.YELLOW:
        action_id = str(uuid.uuid4())
        pending_actions[action_id] = {
            "classified": classified,
            "payload": payload,
            "created_at": datetime.utcnow().isoformat(),
        }
        response_text = f"Confirmation required for action: {action_name} {classified.params}"
        try:
            await save_conversation_turn(db, session_id=session_id, role="julie", content=response_text, intent_type=classified.intent_type.value)
        except Exception:
            pass
        return {
            "success": True,
            "needs_confirmation": True,
            "action_id": action_id,
            "response": response_text,
            "zone": zone.value,
            "tool": action_name,
        }

    execution_result = await execute_with_verification(classified, db=db)
    if not execution_result.get("success") and classified.intent_type in {IntentType.INFORMATION, IntentType.CONVERSATION}:
        cached = get_cached_response(text)
        if cached:
            execution_result = {
                "success": True,
                "tool": "cache_hit",
                "detail": {"text": cached}
            }
        else:
            execution_result = await call_full_brain(text, session_id)
            if execution_result.get("success"):
                set_cached_response(text, execution_result["detail"]["text"])

    response_text = format_execution_response(execution_result)

    try:
        await save_conversation_turn(db, session_id=session_id, role="julie", content=response_text, intent_type=classified.intent_type.value)
    except Exception as exc:
        logger.warning(f"Failed to save assistant turn: {exc}")

    try:
        recent_turns = await get_recent_turns(db, session_id=session_id, limit=20)
    except Exception:
        recent_turns = []

    return {
        "success": execution_result.get("success", False),
        "response": response_text,
        "intent": classified.intent_type.value,
        "confidence": classified.confidence,
        "zone": zone.value,
        "params": classified.params,
        "detail": execution_result,
        "recent_turns": recent_turns,
    }


async def classify_user_input(text: str) -> ClassifiedIntent:
    """Run rule-first classification with optional cheap LLM fallback."""
    classified = classify_intent(text)
    if classified.confidence >= 0.8:
        return classified

    llm_result = await classify_with_llm(text)
    if not llm_result.success:
        return classified

    if db:
        await log_token_usage(
            db,
            model=llm_result.model,
            provider=llm_result.provider,
            intent_type="classification",
            tokens_in=llm_result.tokens_in,
            tokens_out=llm_result.tokens_out,
            latency_ms=llm_result.latency_ms,
        )

    parsed = parse_classifier_json(llm_result.content)
    if not parsed:
        return classified

    try:
        intent_type = IntentType(parsed.get("intent", "conversation"))
    except ValueError:
        intent_type = IntentType.CONVERSATION

    if parsed.get("needs_clarification"):
        return ClassifiedIntent(
            intent_type=IntentType.CONVERSATION,
            confidence=float(parsed.get("confidence", 0.5)),
            params={
                "query": text,
                "clarification_question": parsed.get("clarification_question") or "What should I do next?",
            },
            raw_input=text,
            used_llm=True,
        )

    params = parsed.get("extracted_params") if isinstance(parsed.get("extracted_params"), dict) else {}
    if not params:
        params = {"query": text}

    return ClassifiedIntent(
        intent_type=intent_type,
        confidence=float(parsed.get("confidence", 0.6)),
        params=params,
        raw_input=text,
        used_llm=True,
    )


async def call_full_brain(text: str, session_id: str) -> dict:
    """Use the full prompt path for information/conversation turns."""
    if not db:
        return {"success": False, "error": "Database is not initialized"}

    history = await get_recent_turns(db, session_id=session_id, limit=10)
    memories = await get_relevant_memories(db, text, limit=5)
    prompt = build_prompt(text, history, memories)
    llm_result = await answer_with_llm(prompt)

    if not llm_result.success:
        return {"success": False, "tool": "full_brain", "error": f"LLM unavailable: {llm_result.error}"}

    await log_token_usage(
        db,
        model=llm_result.model,
        provider=llm_result.provider,
        intent_type="full_brain",
        tokens_in=llm_result.tokens_in,
        tokens_out=llm_result.tokens_out,
        latency_ms=llm_result.latency_ms,
    )
    return {
        "success": True,
        "tool": "full_brain",
        "detail": {
            "text": llm_result.content,
            "tokens": {
                "provider": llm_result.provider,
                "model": llm_result.model,
                "tokens_in": llm_result.tokens_in,
                "tokens_out": llm_result.tokens_out,
                "latency_ms": llm_result.latency_ms,
            },
        },
    }


def format_execution_response(execution_result: dict) -> str:
    """Convert a tool result into Julie's short response text."""
    if not execution_result.get("success"):
        error_msg = execution_result.get("error")
        if not error_msg and isinstance(execution_result.get("detail"), dict):
            error_msg = execution_result["detail"].get("error")
        return error_msg or "I'm sorry, but that action could not be completed."

    detail = execution_result.get("detail")
    tool = execution_result.get("tool")

    if tool == "analyze_screen" and isinstance(detail, dict):
        return detail.get("answer", "Action completed.")

    if tool == "save_memory" and isinstance(detail, dict):
        return f"Got it, I'll remember that {detail.get('value')}."
    if tool == "list_memories" and isinstance(detail, dict):
        memories = detail.get("memories", [])
        if not memories:
            return "I don't have any memories saved right now."
        return f"I have {len(memories)} memories saved."
    if tool == "get_token_summary" and isinstance(detail, dict):
        return (
            f"Token usage today: {detail.get('total_calls', 0)} calls, "
            f"{detail.get('tokens_in', 0)} input tokens, "
            f"{detail.get('tokens_out', 0)} output tokens. "
        )
    if tool in {"full_brain", "cache_hit"} and isinstance(detail, dict):
        return detail.get("text", "")

    # Natural conversational confirmations for system actions
    if tool == "launch_application":
        return "Opening the application for you now."
    if tool == "run_terminal_command":
        return "I've executed the terminal command."
    if tool == "list_directory":
        return "I've scanned the directory."
    if tool == "read_file":
        return "I have read the file contents."
    if tool == "write_file":
        return "I've successfully saved the file."

    return "Action completed."


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="127.0.0.1",
        port=config.julie_port_http,
        ws_ping_interval=20,
        ws_ping_timeout=20,
    )
