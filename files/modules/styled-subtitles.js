// Draws ASS/SSA subtitles with libass (JASSUB) over the video. Shaka keeps
// owning the track menu and the WebVTT copy of each subtitle: the plain text
// stays visible until libass is drawing, and comes back if libass fails.
export const HIDDEN_CLASS = 'watchparty-styled-subtitles';
const RETRY_MS = 500;

export class StyledSubtitles {
    constructor(engine, video, metadata, { load = () => import('../vendor/jassub/jassub.js'), fetcher = url => fetch(url) } = {}) {
        this.engine = engine;
        this.video = video;
        this.container = video.parentElement;
        this.metadata = metadata;
        this.loadLibrary = load;
        this.fetcher = fetcher;
        this.renderer = null;
        this.url = null;
        // Track switches are applied one at a time, always to the latest state.
        this.queue = Promise.resolve();
        const refresh = () => this.refresh();
        // Shaka 5 has no separate text visibility: "Off" selects no track.
        engine.addEventListener('textchanged', refresh);
        engine.addEventListener('trackschanged', refresh);
        // JASSUB draws on new video frames; a paused video needs an explicit one.
        video.addEventListener('seeked', () => { if (video.paused) this.repaint(); });
    }

    repaint() {
        const renderer = this.renderer;
        const { videoWidth: width, videoHeight: height, currentTime: mediaTime } = this.video;
        if (!renderer || !width || !height) return;
        const frame = () => ({ mediaTime, width, height, expectedDisplayTime: performance.now() });
        // The first render after a size change only resizes the canvas; the
        // second one draws.
        const draw = () => renderer.manualRender(frame(), true).then(() => renderer.manualRender(frame(), true));
        renderer.ready.then(draw)
            // Fonts still loading draw nothing; try once more if still paused.
            .then(() => new Promise(resolve => setTimeout(resolve, RETRY_MS)))
            .then(() => this.renderer === renderer && this.video.paused && this.video.currentTime === mediaTime ? draw() : null)
            .catch(error => console.warn('Falha ao redesenhar a legenda estilizada.', error));
    }

    // The styled URL of the active text track, or null for none or plain ones.
    target() {
        const track = this.engine.getTextTracks().find(item => item.active);
        const styled = track && this.metadata(track)?.styled_subtitles;
        if (!styled) return null;
        return styled[track.originalTextId] || Object.values(styled)[0] || null;
    }

    refresh() { return this.enqueue(() => this.apply()); }

    unload() { return this.enqueue(() => { this.url = null; return this.stop(); }); }

    enqueue(task) {
        this.queue = this.queue.then(task).catch(error => console.warn('Falha na legenda estilizada.', error));
        return this.queue;
    }

    async apply() {
        const url = this.target();
        if (url === this.url) return;
        // A failing track keeps its URL, so it is not retried on every event.
        this.url = url;
        if (!url) { await this.stop(); return; }
        try {
            const response = await this.fetcher(url);
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            const content = await response.text();
            if (this.target() !== url) return; // Superseded; the queued refresh handles it.
            await this.show(content);
            this.container?.classList.add(HIDDEN_CLASS);
            this.repaint();
        } catch (error) {
            console.warn('Legenda estilizada indisponível; usando o texto simples.', error);
            await this.stop();
        }
    }

    async show(content) {
        if (this.renderer) {
            await this.renderer.ready;
            await this.renderer.renderer.setTrack(content);
            return;
        }
        const { default: JASSUB } = await this.loadLibrary();
        // Preload the fallback font: libass skips frames while a lazily
        // loaded font downloads, and a paused video has no later frame.
        const font = new URL('../vendor/jassub/default.woff2', import.meta.url).href;
        this.renderer = new JASSUB({ video: this.video, subContent: content, fonts: [font] });
        await this.renderer.ready;
    }

    async stop() {
        this.container?.classList.remove(HIDDEN_CLASS);
        const renderer = this.renderer;
        this.renderer = null;
        if (renderer) await renderer.destroy().catch(error => console.warn('Falha ao encerrar o JASSUB.', error));
    }
}
