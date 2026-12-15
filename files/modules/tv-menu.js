// Audio, subtitle and quality menu of /tv, usable with the arrow keys of a
// remote control or with the pointer some TV browsers have.
const QUALITY_KEY = 'watchparty.tv.maxHeight';

function languageName(code) {
    if (!code || code === 'und') return 'Idioma não informado';
    try { return new Intl.DisplayNames(['pt-BR'], { type: 'language' }).of(code) || code; } catch { return code; }
}

export function buildGroups(player, maxHeight, setMaxHeight) {
    const { engine, subtitles } = player;
    const audio = engine.getAudioTracks().map(track => ({
        label: track.label || languageName(track.language), active: track.active,
        select: () => {
            engine.selectAudioTrack(track);
            // Sources without series remember it per file; keep it for the next one too.
            engine.configure({ preferredAudio: [{ language: track.language }] });
        },
    }));
    const texts = engine.getTextTracks();
    const text = texts.length ? [{
        label: 'Desligada', active: !texts.some(track => track.active), select: () => engine.selectTextTrack(null),
    }, ...texts.map(track => ({
        label: subtitles.metadata(track)?.label || track.label || languageName(track.language), active: track.active,
        select: () => engine.selectTextTrack(track),
    }))] : [];
    const heights = [...new Set(engine.getVariantTracks().map(track => track.height).filter(Boolean))].sort((a, b) => b - a);
    const quality = heights.length > 1 ? [{
        label: 'Automática', active: !maxHeight, select: () => setMaxHeight(null),
    }, ...heights.slice(1).map(height => ({
        label: `Até ${height}p`, active: maxHeight === height, select: () => setMaxHeight(height),
    }))] : [];
    return [
        { title: 'Áudio', options: audio.length > 1 ? audio : [] },
        { title: 'Legendas', options: text },
        { title: 'Qualidade', options: quality },
    ].filter(group => group.options.length);
}

export class TvMenu {
    constructor(player, { root, groups, close, onToggle = () => {} }) {
        Object.assign(this, { player, root, groups, onToggle });
        this.closeButton = close;
        close.addEventListener('click', () => this.close());
        let saved = null;
        try { saved = Number(localStorage.getItem(QUALITY_KEY)) || null; } catch { /* No storage: automatic. */ }
        this.applyMaxHeight(saved);
        // The remote's Back button navigates the history: it must leave the
        // menu, not the page.
        window.addEventListener('popstate', () => this.hide());
    }

    get isOpen() { return !this.root.hidden; }

    // An ABR restriction (unlike selecting a track) carries over to the next
    // episode and is ignored when a video has nothing that small.
    applyMaxHeight(height) {
        this.maxHeight = height;
        this.player.engine.configure({ abr: { restrictions: { maxHeight: height || Infinity } } });
    }

    setMaxHeight(height) {
        this.applyMaxHeight(height);
        try { localStorage.setItem(QUALITY_KEY, height || ''); } catch { /* Lasts until reload. */ }
    }

    render() {
        this.groups.replaceChildren(...buildGroups(this.player, this.maxHeight, height => this.setMaxHeight(height)).map(group => {
            const section = document.createElement('section');
            section.className = 'tv-menu-group';
            const title = document.createElement('h2');
            title.textContent = group.title;
            section.append(title, ...group.options.map(option => {
                const button = document.createElement('button');
                button.textContent = option.label;
                button.setAttribute('aria-pressed', String(!!option.active));
                button.addEventListener('click', () => {
                    option.select();
                    for (const other of section.querySelectorAll('button')) other.setAttribute('aria-pressed', String(other === button));
                });
                return button;
            }));
            return section;
        }));
    }

    open() {
        if (this.isOpen) return;
        this.render();
        this.root.hidden = false;
        history.pushState({ tvMenu: true }, '');
        (this.root.querySelector('[aria-pressed="true"]') || this.closeButton).focus();
        this.onToggle(true);
    }

    close() {
        if (history.state?.tvMenu) history.back(); // popstate hides it
        else this.hide();
    }

    hide() {
        if (!this.isOpen) return;
        this.root.hidden = true;
        this.onToggle(false);
    }

    // Moves the focus; returns whether the key was an arrow.
    move(key) {
        if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(key)) return false;
        const columns = [...this.groups.children].map(group => [...group.querySelectorAll('button')]);
        const current = document.activeElement;
        const column = columns.findIndex(buttons => buttons.includes(current));
        let target = null;
        if (column === -1) {
            if (key === 'ArrowUp') target = columns[0]?.[columns[0].length - 1];
        } else if (key === 'ArrowUp' || key === 'ArrowDown') {
            const next = columns[column].indexOf(current) + (key === 'ArrowUp' ? -1 : 1);
            target = next < columns[column].length ? columns[column][next] : this.closeButton;
        } else {
            const buttons = columns[column + (key === 'ArrowLeft' ? -1 : 1)];
            target = buttons?.find(button => button.getAttribute('aria-pressed') === 'true') || buttons?.[0];
        }
        target?.focus();
        return true;
    }
}
