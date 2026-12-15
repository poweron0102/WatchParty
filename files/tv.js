// /tv: a display-only viewer. It follows the host like any other viewer but
// never becomes a room user, so it cannot be elected host.
import { PlayerController } from './modules/player-controller.js';
import { handleForceSync, handleSyncEvent, handleSyncState, syncState } from './modules/video-sync.js';
import { isScreenShareVideo } from './modules/screen-share.js';
import { TvMenu } from './modules/tv-menu.js';

const SYNC_MS = 3000;
const RETRY_MS = 5000;
const IDLE_MS = 4000;
const BACK_KEYS = [461, 10009]; // webOS, Tizen

const byId = id => document.getElementById(id);
const player = new PlayerController(byId('player'));
const status = byId('tv-status');
const start = byId('tv-start');
const startButton = byId('tv-start-button');
const socket = io({ autoConnect: false });
const isHostRef = { value: false };
const pingSink = document.createElement('span');
let buffering = false;
let retryTimer = null;
let idleTimer = null;

// The host drives playback, so Shaka's own controls and shortcuts stay off.
player.overlay.configure({ enableKeyboardPlaybackControls: false, singleClickForPlayAndPause: false,
    doubleClickForFullscreen: false, mediaSession: { enabled: false } });
player.overlay.getControls().setEnabledShakaControls(false);
// Plain subtitles are a fixed, desktop-sized text: scale them to the screen.
const scaleSubtitles = () => player.engine.configure({ textDisplayer: { fontScaleFactor: Math.max(1, window.innerHeight / 400) } });
scaleSubtitles();
window.addEventListener('resize', scaleSubtitles);

const menu = new TvMenu(player, { root: byId('tv-menu'), groups: byId('tv-menu-groups'), close: byId('tv-menu-close'), onToggle: wake });

const hasVideo = () => !!player.engine.getAssetUri() && !syncState.loadingState;

function statusText() {
    if (!socket.connected) return 'Sem conexão com o servidor. Reconectando…';
    if (isScreenShareVideo(syncState.currentVideo)) return 'O host está transmitindo a tela dele. Essa transmissão ainda não aparece na TV.';
    if (!syncState.currentVideo) return 'Aguardando o host escolher um vídeo…';
    if (!hasVideo() || buffering) return 'Carregando…';
    if (player.media.ended) return '';
    return player.paused ? 'Pausado' : '';
}

function render() {
    const text = start.hidden ? statusText() : '';
    status.textContent = text;
    status.hidden = !text;
    status.classList.toggle('over-video', hasVideo());
}

// Hides the pointer while nobody is using the remote.
function wake() {
    document.body.classList.remove('tv-watching');
    clearTimeout(idleTimer);
    idleTimer = setTimeout(() => document.body.classList.toggle('tv-watching', start.hidden && !menu.isOpen), IDLE_MS);
}

// Nobody is at the TV to reload the page: ask for the room state again.
function retryLater() {
    if (retryTimer) return;
    retryTimer = setTimeout(() => {
        retryTimer = null;
        if (socket.connected) socket.emit('join_display');
    }, RETRY_MS);
}

async function follow(change) {
    const pending = change();
    render();
    await pending;
    render();
    const { currentVideo, loadingState } = syncState;
    if (currentVideo && !isScreenShareVideo(currentVideo) && !loadingState && !player.engine.getAssetUri()) retryLater();
}

async function clearVideo() {
    syncState.loadToken++; // Drops a load still in progress.
    syncState.loadingState = null;
    syncState.currentVideo = null;
    await player.unload();
}

const event = data => handleSyncEvent(data, player, null, null, isHostRef, null, null, () => null, () => {});

let failed = false;
player.on('shaka-error', ({ detail }) => {
    if (detail?.severity !== 2) return; // Shaka recovers from the others by itself.
    failed = true;
    retryLater();
});

socket.on('connect', () => socket.emit('join_display'));
socket.on('disconnect', render);
socket.on('sync_state', state => {
    if (!state.video) return follow(() => clearVideo());
    // After a short network drop the video is usually still buffered.
    if (!failed && hasVideo() && JSON.stringify(state.video) === JSON.stringify(syncState.currentVideo)) return render();
    failed = false;
    return follow(() => handleSyncState(state, player));
});
socket.on('sync_event', data => {
    if (data.type === 'set_video') failed = false;
    return follow(() => event(data));
});
socket.on('force_sync', data => {
    if (hasVideo() && !failed) handleForceSync(data, player, isHostRef, pingSink);
});
socket.on('screen_share_stopped', () => {
    if (isScreenShareVideo(syncState.currentVideo)) return follow(() => clearVideo());
});

for (const name of ['play', 'pause', 'ended', 'playing', 'loadeddata']) player.on(name, render);
player.engine.addEventListener('buffering', ({ buffering: value }) => { buffering = value; render(); });

// Also while paused, so a lost play or pause event corrects itself.
setInterval(() => {
    if (!start.hidden || !socket.connected || !hasVideo()) return;
    syncState.syncRequestTime = Date.now();
    socket.emit('request_sync');
}, SYNC_MS);

// Browsers only allow sound after a key press or click on the page.
startButton.addEventListener('click', () => {
    document.documentElement.requestFullscreen?.().catch(() => {});
    start.hidden = true;
    startButton.blur();
    socket.connect();
    render();
    wake();
});

document.addEventListener('pointermove', wake);
document.addEventListener('click', click => {
    wake();
    if (start.hidden && !menu.isOpen && hasVideo() && !start.contains(click.target) && !byId('tv-menu').contains(click.target)) menu.open();
});
document.addEventListener('keydown', key => {
    if (!start.hidden) return; // OK presses the focused start button.
    wake();
    if (!menu.isOpen) {
        if (hasVideo() && ['Enter', 'ArrowUp', 'ArrowDown'].includes(key.key)) { key.preventDefault(); menu.open(); }
    } else if (key.key === 'Escape' || BACK_KEYS.includes(key.keyCode)) {
        key.preventDefault();
        menu.close();
    } else if (menu.move(key.key)) key.preventDefault();
});

window.watchPartyTvReady = true;
startButton.disabled = false;
startButton.textContent = 'Começar';
startButton.focus();
