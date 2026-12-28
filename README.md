<div align="center">
  <img src="julie-ui/public/sixteen-logo.png" alt="Sixteen AI" width="120" />
  <h1>Sixteen</h1>
  <p><strong>The Premium Agentic AI Operating System</strong></p>

  <p>
    <a href="#overview">Overview</a> •
    <a href="#features">Features</a> •
    <a href="#capabilities">Capabilities</a> •
    <a href="#tech-stack">Tech Stack</a> •
    <a href="#installation">Installation</a>
  </p>
</div>

---

## Overview

**Sixteen** is not just an assistant—it is a deeply integrated, highly autonomous **Agentic Operating System** designed for modern workflows. Operating primarily through a visually unobtrusive, always-on-top transparent UI (the "Orb" and the "AI Cursor"), Sixteen serves as a bridge between human intent and computer execution.

Combining real-time screen vision, advanced UI accessibility hooks, and an autonomous "Action-Observation" loop, Sixteen is capable of fully taking over the system to execute complex browser-based or system-level tasks.

**Development status:** the current cloud-model integration is text-only. Screen uploads and autonomous screenshot-driven browser actions are disabled while capture consent and per-action safety controls are built. The capabilities below describe the intended product, not a finished release.

---

## Features

- **The Orb Interface:** A sleek, transparent, always-on-top React/Tauri component that visually indicates the AI's current state (IDLE, LISTENING, THINKING, SPEAKING).
- **Agentic Computer Use & AI Cursor:** An overlay cursor controlled by Sixteen that mimics human movements and performs high-level automation, giving you visual feedback of the AI's actions.
- **Contextual Pointing (Hybrid Approach):** Point at an element and say *"Type XYZ in here."* Windows UI Automation provides the pointer context.
- **Action-Observation Loop:** Give Sixteen a high-level goal (e.g., *"Book a flight to NYC"*). It will recursively analyze the browser screen, determine the next steps, and execute UI events (clicks, typing, navigation) completely autonomously.
- **Always-on Wake Word:** Continuous local background listening with ultra-low latency, instantly activating the system when it hears *"Hey, Sixteen"*.
- **Physical Interruptibility:** When Sixteen is autonomously controlling the mouse, simply moving your physical mouse will interrupt and cancel the AI's current task, instantly returning control to you.

---

## Capabilities

| Capability | Description |
| :--- | :--- |
| **System Navigation** | Launch applications, manage files, and execute terminal commands. |
| **Web Navigation** | Open URLs, perform Google searches, or play specific YouTube videos autonomously. |
| **Autonomous Booking** | Navigate flight, hotel, or booking websites with the Action-Observation loop. |
| **Visual Analysis** | Take screenshots and ask deep questions about what is currently visible on the screen. |
| **Memory** | Remember important facts across sessions through the integrated SQLite database. |
| **Agent Handoff** | Delegate complex coding tasks to the integrated `Antigravity` CLI tools. |

---

## Tech Stack

### Frontend / UI
- **Framework:** React 18 & TypeScript
- **Desktop Runtime:** Tauri v2
- **Build Tool:** Vite
- **Styling:** CSS-in-JS & Vanilla CSS with modern animations

### Backend / Core
- **Server:** FastAPI (Python 3.11)
- **AI Core:** Hosted open-weight Gemma 4 through the Gemini Developer API
- **Database:** SQLite & aiosqlite
- **Event Bus:** Asynchronous WebSockets (`websockets`)

### Agentic Capabilities
- **Screen Capture:** MSS & Pillow (with aggressive caching/compression)
- **Computer Vision:** The Gemma adapter can probe image input with a generated test image. Live screen uploads and autonomous screenshot-driven browser actions are disabled pending capture consent and action-level safeguards.
- **UI Automation:** Windows `uiautomation`, `pyautogui`, & `pynput`
- **Browser Control:** Playwright & `CloakBrowser` framework for isolated execution

### Voice Pipeline
- **Speech-to-Text:** Faster-Whisper
- **Text-to-Speech:** Kokoro-ONNX
- **Wake Word Detection:** OpenWakeWord & Web Speech API

---

## Installation

### Prerequisites
- Windows 10/11 (due to `uiautomation` dependencies)
- Python 3.11+
- Node.js 18+ and `npm`
- Git

### 1. Clone the Repository
```bash
git clone https://github.com/Subhamcode16/SIXTEEN.git
cd SIXTEEN
```

### 2. Set Up the Python Backend
Sixteen relies on a FastAPI backend for AI processing and voice integration.
```bash
# Create a virtual environment
python -m venv .venv311

# Activate the virtual environment
.venv311\Scripts\activate

# Install dependencies
pip install -r julie/requirements.txt
```

Copy `julie/.env.example` to `julie/.env` and add a Gemini Developer API key:
```env
GEMINI_API_KEY=your_key_here
GEMMA_MODEL=gemma-4-26b-a4b-it
```

Run `python -m julie.brain.model_client` from the repository root to test text and image API access with a generated colour square; it never captures your screen. Both checks must report `ok` before using screen analysis. The hosted Gemma image endpoint has had failure reports. The API's free tier has quotas and requires a key.

Screen questions first check Gemma vision with a generated red square. If that check fails, no window is captured. When it succeeds, the desktop UI requires selecting one visible app window and pressing **Share for this question**. Sixteen captures that window once, masks password controls reported by Windows UI Automation, and sends the reduced JPEG to hosted Gemma 4. There is no monitor capture fallback. Capture fails when the window changes, accessibility inspection fails, or the window cannot be captured privately. Avoid sharing windows containing other secrets, since custom controls may not identify them as password fields. Cancel closes the request without capturing. Free-tier API content may be used to improve Google's products. The autonomous browser loop remains disabled.

### 3. Set Up the Tauri/React Frontend
Open a **new** terminal window and run:
```bash
cd julie-ui
npm install
```

### 4. Running Sixteen
Build the Windows desktop executable once with Rust/Cargo and Visual Studio C++ Build Tools installed:
```powershell
cd julie-ui
npm run tauri build -- --no-bundle
cd ..
```

Then start both the local backend and desktop UI from the repository root:
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-sixteen.ps1
```

The launcher reuses a healthy Sixteen backend on port 8766. If another process occupies that port, it stops with an error; check `data/backend-stderr.log`. Closing the desktop window stops the backend started by this launcher.

To use the local Whisper microphone listener, place `kokoro-v1.0.onnx` and `voices-v1.0.bin` in the repository root, make sure Windows Sound has a working microphone input, then run:
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-sixteen.ps1 -WithVoice
```

Say *"Hey Sixteen"* after the listener starts. Voice recognition waits for a complete phrase and is not a microsecond-latency streaming pipeline.

---

<div align="center">
  <sub>Built for the future of Human-Computer Interaction.</sub>
</div>
