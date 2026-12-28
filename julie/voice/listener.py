"""Continuous Voice listener using VAD and faster-whisper."""

import time
import threading
import math
import numpy as np
import pyaudio
from scipy.signal import resample_poly
from faster_whisper import WhisperModel
from loguru import logger

from julie.core.config import get_config
from .ipc_client import get_ipc_client, start_ipc_client_sync

# Configuration
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 16000
SILENCE_THRESHOLD = 400   # Amplitude threshold for speech detection
SILENCE_DURATION = 1.5    # Seconds of silence to end a spoken phrase
MIN_RECORD_DURATION = 1.0 # Minimum seconds to record to avoid tiny blips
CONTINUOUS_TIMEOUT = 20.0 # Seconds of silence before going back to sleep
MAX_RECORD_DURATION = 15.0

class VoiceState:
    SLEEPING = 0
    CONTINUOUS = 1


def select_input_device(audio: pyaudio.PyAudio, preference: str = "") -> tuple[int, int]:
    """Choose a mono input and a sample rate the device actually accepts."""
    candidates = [
        (index, audio.get_device_info_by_index(index))
        for index in range(audio.get_device_count())
        if audio.get_device_info_by_index(index)["maxInputChannels"] > 0
    ]
    if preference:
        matches = [(i, d) for i, d in candidates
                   if str(i) == preference or preference.lower() in d["name"].lower()]
        if not matches:
            raise RuntimeError(f"No input device matches JULIE_INPUT_DEVICE={preference!r}")
        candidates = matches
    else:
        candidates.sort(key=lambda item: (
            "microphone" not in item[1]["name"].lower(),
            "headset" not in item[1]["name"].lower(),
            item[0],
        ))
    for index, info in candidates:
        for sample_rate in dict.fromkeys((RATE, int(info["defaultSampleRate"]))):
            try:
                if audio.is_format_supported(sample_rate, input_device=index,
                                             input_channels=CHANNELS, input_format=FORMAT):
                    return index, sample_rate
            except ValueError:
                pass
    raise RuntimeError("No usable mono microphone input is available")


def to_whisper_audio(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    audio_float32 = samples.astype(np.float32) / 32768.0
    if sample_rate != RATE:
        divisor = math.gcd(sample_rate, RATE)
        audio_float32 = resample_poly(audio_float32, RATE // divisor,
                                      sample_rate // divisor).astype(np.float32)
    return audio_float32

def listen_and_transcribe():
    """Start the VAD + Whisper continuous listening loop."""
    logger.info("Initializing Voice IPC Client...")
    ipc_thread = threading.Thread(target=start_ipc_client_sync, daemon=True)
    ipc_thread.start()
    
    logger.info("Initializing Faster-Whisper Model...")
    whisper_model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
    
    audio = pyaudio.PyAudio()
    device_index, capture_rate = select_input_device(audio, get_config().julie_input_device)
    chunk_size = int(capture_rate * 0.08)
    logger.info(f"Using input device {device_index} at {capture_rate} Hz")
    try:
        mic_stream = audio.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=capture_rate,
            input=True,
            input_device_index=device_index,
            frames_per_buffer=chunk_size
        )
    except OSError as exc:
        audio.terminate()
        raise RuntimeError(
            f"Could not open input device {device_index} at {capture_rate} Hz. "
            "Check Windows Sound input selection and microphone privacy permissions."
        ) from exc

    state = VoiceState.SLEEPING
    last_interaction_time = time.time()
    
    logger.info("Listening for wake word 'Hey Sixteen'...")
    
    try:
        while True:
            # Check timeout for continuous mode
            if state == VoiceState.CONTINUOUS and (time.time() - last_interaction_time) > CONTINUOUS_TIMEOUT:
                logger.info("Continuous mode timeout. Going back to sleep...")
                state = VoiceState.SLEEPING
                get_ipc_client().send_state_update("IDLE")

            # Read audio chunk
            pcm_data = mic_stream.read(chunk_size, exception_on_overflow=False)
            
            # If Sixteen is currently speaking, completely ignore the microphone to prevent echo loops
            if get_ipc_client().playback_active:
                last_interaction_time = time.time()  # Keep continuous mode alive while she speaks
                continue
                
            audio_data = np.frombuffer(pcm_data, dtype=np.int16)
            amplitude = np.max(np.abs(audio_data.astype(np.int32)))
            
            if amplitude > SILENCE_THRESHOLD:
                # Speech detected, begin recording
                if state == VoiceState.SLEEPING:
                    pass # We don't change state until we confirm wake word
                else:
                    get_ipc_client().send_state_update("LISTENING")
                
                recorded_frames = [audio_data]
                silent_chunks = 0
                max_silent_chunks = int((capture_rate / chunk_size) * SILENCE_DURATION)
                min_chunks = int((capture_rate / chunk_size) * MIN_RECORD_DURATION)
                max_chunks = int((capture_rate / chunk_size) * MAX_RECORD_DURATION)
                
                # Record loop
                while True:
                    pcm_data = mic_stream.read(chunk_size, exception_on_overflow=False)
                    
                    # Again, safety kill-switch if TTS starts speaking mid-recording
                    if get_ipc_client().playback_active:
                        break
                        
                    audio_data = np.frombuffer(pcm_data, dtype=np.int16)
                    recorded_frames.append(audio_data)
                    
                    amp = np.max(np.abs(audio_data.astype(np.int32)))
                    if amp < SILENCE_THRESHOLD:
                        silent_chunks += 1
                    else:
                        silent_chunks = 0
                        
                    if len(recorded_frames) > min_chunks and silent_chunks > max_silent_chunks:
                        break
                    if len(recorded_frames) >= max_chunks:
                        break
                
                if get_ipc_client().playback_active:
                    continue  # Discard recorded buffer because she started talking
                
                logger.info("Transcribing...")
                full_audio = np.concatenate(recorded_frames)
                audio_float32 = to_whisper_audio(full_audio, capture_rate)
                
                segments, info = whisper_model.transcribe(audio_float32, beam_size=5)
                transcript = " ".join([segment.text for segment in segments]).strip()
                
                if not transcript:
                    if state == VoiceState.CONTINUOUS:
                        get_ipc_client().send_state_update("IDLE")
                    continue
                    
                text_lower = transcript.lower()
                logger.success(f"Heard: {transcript}")
                
                if state == VoiceState.SLEEPING:
                    # Look for wake word
                    if "sixteen" in text_lower or "16" in text_lower:
                        logger.success("Wake word detected! Entering continuous conversation mode.")
                        state = VoiceState.CONTINUOUS
                        last_interaction_time = time.time()
                        
                        # Check if they said a command immediately after the wake word
                        # E.g. "Hey Sixteen what time is it"
                        # We will send the full transcript; Sixteen's LLM is smart enough to handle it
                        get_ipc_client().send_voice_input(transcript)
                        get_ipc_client().send_state_update("THINKING")
                
                elif state == VoiceState.CONTINUOUS:
                    # In continuous mode, every spoken phrase is sent directly
                    last_interaction_time = time.time()
                    get_ipc_client().send_voice_input(transcript)
                    get_ipc_client().send_state_update("THINKING")

    except KeyboardInterrupt:
        logger.info("Shutting down voice listener.")
    finally:
        mic_stream.stop_stream()
        mic_stream.close()
        audio.terminate()

if __name__ == "__main__":
    listen_and_transcribe()
