# Third-party notices

## Shaka Player 5.2.0

The locally hosted browser player in `files/vendor/shaka` is Shaka Player 5.2.0.
Its Apache-2.0 license is preserved in that directory.

## JASSUB 2.5.38

`files/vendor/jassub` holds JASSUB 2.5.38 (libass compiled to WebAssembly),
bundled with esbuild together with its runtime dependencies `abslink` 1.3.1
(Apache-2.0) and `lfa-ponyfill` 1.1.1 (MIT). The `rvfc-polyfill` dependency was
left out: every supported browser implements `requestVideoFrameCallback`.
JASSUB's license file is preserved in that directory; the WebAssembly build
includes libass and FreeType (LGPL-2.1-or-later, FTL or GPL-2.0-or-later) and
the other libraries named in its package license.

To rebuild it, install `jassub@2.5.38` and `esbuild` in an empty folder and run:

```sh
D=node_modules/jassub/dist; OUT=<WatchParty>/files/vendor/jassub
echo '' > empty.js
npx esbuild $D/jassub.js --bundle --format=esm --minify --target=es2022 \
  --alias:rvfc-polyfill=./empty.js --legal-comments=inline --outfile=$OUT/jassub.js
npx esbuild $D/worker/worker.js --bundle --format=esm --minify --target=es2022 \
  --legal-comments=inline --outfile=$OUT/worker/worker.js
cp $D/wasm/jassub-worker*.js $D/wasm/jassub-worker*.wasm $OUT/wasm/
cp $D/default.woff2 node_modules/jassub/LICENSE $OUT/
```
