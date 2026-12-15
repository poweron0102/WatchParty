# Watch Party

Aplicação Python para assistir a vídeos sincronizados com amigos. Os catálogos são origens independentes e somente leitura.

## Instalação local

1. Instale as dependências com `pip install -r requirements.txt`.
2. Copie `save.example.json` para `save.json` e configure uma ou mais origens:

```json
{
  "port": 5467,
  "use_cloudflare": false,
  "sources": [
    {
      "id": "filmes",
      "type": "directory",
      "label": "Filmes",
      "enabled": true,
      "options": { "path": "D:/Filmes" }
    }
  ]
}
```

O diretório deve existir e ser legível. IDs precisam ser únicos e podem conter letras, números, ponto, hífen e sublinhado. Mudanças exigem reiniciar o processo. Tipos de Source são plugins descobertos em `src/media_sources/plugins`; consulte `docs/media-source-plugins.md`.

3. Execute `python src/main.py` e abra `http://localhost:5467/host`.

Para assistir em uma TV, abra `http://<endereço>:5467/tv` no navegador dela. A página mostra
só o vídeo, sem login nem chat, acompanha o host e nunca assume o lugar dele. OK no controle
(ou um clique) abre o menu de áudio, legenda e qualidade. A transmissão de tela do host não
aparece na TV.

O playback usa um manifesto MPEG-DASH local e Shaka Player 5.2.0 hospedado pelo próprio
WatchParty. A origem `directory` gera segmentos por pipe e os guarda apenas em RAM,
compartilhados entre os espectadores, sem escrever derivados no disco. Copia faixas
H.264/AAC compatíveis e usa hardware disponível para as conversões necessárias,
com alternativa por software. `memory_cache_bytes` limita a retenção por origem
(padrão: 268435456 bytes, 256 MiB). FFmpeg e respostas em andamento usam memória
adicional. Sem FFmpeg/FFprobe, o catálogo continua navegável e anuncia playback
indisponível. Consulte `docs/media-source-plugins.md` para o contrato e as opções.

Em `save.json`, configure `playback.allow_resolution_selection`: `true` (padrão)
permite escolher entre as resoluções oferecidas pela origem; `false` limita o player
à resolução padrão de download. Para origens sem resolução de download definida,
usa a primeira representação da faixa de vídeo padrão. Áudio e legendas continuam
disponíveis. Reinicie o programa após alterar essa configuração.

Áudio e legendas são escolhas individuais, lembradas no navegador. As legendas
começam desligadas quando ainda não há escolha salva. A seleção de legenda é
lembrada por episódio e idioma de áudio; quando a origem informa a série e uma
identidade equivalente da faixa, também vale para os próximos episódios. Se a
faixa lembrada desaparecer ou houver ambiguidade, o player mantém as legendas
desligadas e avisa. Escolher “Desativado” também é lembrado.

Legendas ASS/SSA (as da Crunchyroll, por exemplo) são desenhadas com libass via
JASSUB, mantendo posição, fontes, cores e efeitos de placas e letreiros. Fontes
que o arquivo pede e o navegador não oferece usam a fonte padrão do JASSUB. Se o
renderizador falhar, o player mostra a cópia WebVTT da mesma faixa.

### Logs

O servidor registra no terminal (nível `INFO`) e em `logs/watchparty.log` (nível `DEBUG`,
rotativo: 5 arquivos de 10 MB), sempre com horário. O arquivo inclui cada segmento baixado,
então use-o para investigar falhas: `grep -E "WARNING|ERROR" logs/watchparty.log`.
Ajuste com `WATCHPARTY_LOG_LEVEL`, `WATCHPARTY_LOG_FILE` (vazio desativa o arquivo) e
`WATCHPARTY_LOG_FILE_LEVEL`.

Vídeos aceitos: MP4, MKV, WebM e AVI. Sidecars ficam junto ao vídeo nas convenções `.subs/<nome>.<idioma>.vtt` e `.dubs/<nome>.<idioma>.mp3|aac|ogg`. Imagens usam `.previews/<nome>_poster.png`, `.previews/<nome>_thumbnail.png`, `.previews/poster.png` e `.previews/thumbnail.png`; os nomes antigos com `banner.png` continuam aceitos para compatibilidade.

## Docker e TURN

Copie `.env.example` para `.env`. O Compose monta `WATCHPARTY_MEDIA_DIR` em `/media` com leitura e escrita para as ferramentas de `.previews`, e usa `docker/save.json` gravável para persistir o toggle administrativo. A reprodução local funciona com a biblioteca somente leitura; escrita é necessária apenas para administrar capas. Para várias origens, adicione mounts e os respectivos caminhos internos ao arquivo JSON.

Execute `docker compose up -d --build`. Configure `TURN_HOST` e um `TURN_SECRET` longo; publique as portas TURN indicadas no Compose. O modo WebRTC pode ser alterado no painel do host.

## Banners administrativos

O plugin `directory` pode escrever pôsteres e thumbnails diretamente em `.previews` pelo painel.
Como alternativa administrativa em lote, use:

```bash
python make_banners.py
python make_banners.py --source-id filmes
```

O script processa apenas origens `directory` habilitadas, continua após falhas e apresenta um resumo.
