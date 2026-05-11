// Configuration
const CONFIG = {
    API_BASE: window.location.origin,
    WS_BASE: window.location.origin.replace(/^http/, 'ws'),
    SAMPLE_RATE: 16000,
    CHANNELS: 1
};

// State Management
let state = {
    token: localStorage.getItem('access_token') || '',
    socket: null,
    audioContext: null,
    recorder: null,
    processor: null,
    stream: null,
    isRecording: false
};

// UI Elements
const el = {
    btnRegister: document.getElementById('btn-register'),
    btnLogin: document.getElementById('btn-login'),
    btnConnect: document.getElementById('btn-connect'),
    btnDisconnect: document.getElementById('btn-disconnect'),
    chatBox: document.getElementById('chat-box'),
    statusLabel: document.getElementById('auth-status'),
    wsStatus: document.getElementById('ws-status'),
    latencyLabel: document.getElementById('metric-latency'),
    costLabel: document.getElementById('metric-cost'),
    sessionIdLabel: document.getElementById('session-id'),
    micStatus: document.getElementById('mic-status'),
    usernameIn: document.getElementById('username'),
    passwordIn: document.getElementById('password')
};

// --- Initialization ---

if (state.token) {
    el.statusLabel.innerText = 'Authenticated';
    el.statusLabel.style.color = '#10b981';
    el.btnConnect.disabled = false;
}

// --- Auth Functions ---

async function handleAuth(action) {
    const username = el.usernameIn.value;
    const password = el.passwordIn.value;
    
    if (!username || !password) {
        alert("Please enter username and password");
        return;
    }

    try {
        const endpoint = action === 'register' ? '/auth/register' : '/auth/token';
        const response = await fetch(`${CONFIG.API_BASE}${endpoint}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password, email: `${username}@demo.com` })
        });

        const data = await response.json();
        
        if (!response.ok) throw new Error(data.detail || 'Auth failed');

        if (action === 'login') {
            state.token = data.access_token;
            localStorage.setItem('access_token', state.token);
            el.statusLabel.innerText = 'Authenticated';
            el.statusLabel.style.color = '#10b981';
            el.btnConnect.disabled = false;
            addMessage('system', 'Login successful. Session ready.');
        } else {
            addMessage('system', 'Registration successful. Now login.');
        }
    } catch (err) {
        alert(err.message);
    }
}

// --- Audio Handling ---

async function setupAudio() {
    state.audioContext = new (window.AudioContext || window.webkitAudioContext)({
        sampleRate: CONFIG.SAMPLE_RATE
    });
    
    state.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const source = state.audioContext.createMediaStreamSource(state.stream);
    
    // Create a ScriptProcessor to capture raw PCM
    state.processor = state.audioContext.createScriptProcessor(4096, 1, 1);
    
    state.processor.onaudioprocess = (e) => {
        if (!state.isRecording || !state.socket || state.socket.readyState !== WebSocket.OPEN) return;
        
        const inputData = e.inputBuffer.getChannelData(0);
        // Convert Float32 to Int16
        const buffer = new Int16Array(inputData.length);
        for (let i = 0; i < inputData.length; i++) {
            buffer[i] = Math.max(-1, Math.min(1, inputData[i])) * 0x7FFF;
        }
        state.socket.send(buffer.buffer);
    };

    source.connect(state.processor);
    state.processor.connect(state.audioContext.destination);
}

function playAudioBlob(blob) {
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    audio.play();
}

// --- WebSocket Management ---

function connectWS() {
    const url = `${CONFIG.WS_BASE}/ws/talk?token=${state.token}`;
    state.socket = new WebSocket(url);
    state.socket.binaryType = 'arraybuffer';

    state.socket.onopen = async () => {
        console.log("WS Connected");
        el.wsStatus.classList.add('online');
        el.wsStatus.innerHTML = '<span class="status-dot"></span> Online';
        el.btnConnect.disabled = true;
        el.btnDisconnect.disabled = false;
        el.micStatus.innerText = 'Listening...';
        state.isRecording = true;
        
        if (!state.audioContext) await setupAudio();
        addMessage('system', 'Connected to Voice Gateway.');
    };

    state.socket.onmessage = (event) => {
        if (typeof event.data === 'string') {
            const data = JSON.parse(event.data);
            handleJsonMessage(data);
        } else {
            // Binary audio (TTS response)
            const blob = new Blob([event.data], { type: 'audio/wav' });
            playAudioBlob(blob);
        }
    };

    state.socket.onclose = (event) => {
        console.log("WS Closed", event.code, event.reason);
        cleanup();
        let reason = event.reason || 'Connection closed';
        if (event.code === 4001) reason = 'Rate limit exceeded or invalid token.';
        addMessage('system', `Disconnected: ${reason}`);
    };

    state.socket.onerror = (err) => {
        console.error("WS Error", err);
        addMessage('system', 'Connection error occurred.');
    };
}

function handleJsonMessage(data) {
    switch (data.type) {
        case 'ready':
            el.sessionIdLabel.innerText = `Session ID: ${data.session_id}`;
            break;
        case 'transcript':
            addMessage(data.role || 'user', data.text);
            break;
        case 'turn_complete':
            el.latencyLabel.innerText = `${data.e2e_ms}ms`;
            el.costLabel.innerText = `$${data.session_cost.total_cost_usd.toFixed(4)}`;
            break;
        case 'error':
            addMessage('system', `Error: ${data.detail}`);
            break;
    }
    
    // If there is assistant text in the message, it usually comes via turn_complete or similar
    // Actually, in our pipeline, we don't send a specific "assistant_text" message type yet,
    // but the assistant text is added to the conversation. 
    // Let's modify the pipeline later to send assistant text if needed.
    // For now, I'll assume we might want to see the text.
}

function addMessage(role, text) {
    const div = document.createElement('div');
    div.className = role === 'system' ? 'system-msg' : `msg ${role}`;
    div.innerText = text;
    el.chatBox.appendChild(div);
    el.chatBox.scrollTop = el.chatBox.scrollHeight;
}

function cleanup() {
    state.isRecording = false;
    if (state.socket) state.socket.close();
    el.wsStatus.classList.remove('online');
    el.wsStatus.innerHTML = '<span class="status-dot"></span> Offline';
    el.btnConnect.disabled = false;
    el.btnDisconnect.disabled = true;
    el.micStatus.innerText = 'Microphone Idle';
    el.sessionIdLabel.innerText = 'No active session';
}

// --- Event Listeners ---

el.btnRegister.addEventListener('click', () => handleAuth('register'));
el.btnLogin.addEventListener('click', () => handleAuth('login'));
el.btnConnect.addEventListener('click', connectWS);
el.btnDisconnect.addEventListener('click', cleanup);
