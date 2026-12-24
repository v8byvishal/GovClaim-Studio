# Vendored PDF.js — provenance and license

- Upstream package: `pdfjs-dist@3.11.174` (Mozilla PDF.js)
- Registry: https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-3.11.174.tgz
- Registry dist.shasum (SHA-1): `5ff47b80f2d58c8dd0d74f615e7c6a7e7e704c4b`
- Repository: https://github.com/mozilla/pdfjs-dist
- Homepage: https://mozilla.github.io/pdf.js/
- License: Apache License, Version 2.0 (full text in `LICENSE` in this directory)

Files copied verbatim from the upstream package's `build/` directory:

| File | SHA-256 |
|---|---|
| `pdf.min.js` | `5b5799e6f8c680663207ac5b42ee14eed2a406fa7af48f50c154f0c0b1566946` |
| `pdf.worker.min.js` | `feabdf309770ed24bba31a5467836cdc8cf639c705af27d52b585b041bb8527b` |

The file headers carry Mozilla's Apache-2.0 copyright notice. The application
loads these local files via `/static/vendor/pdfjs/pdf.min.js` and
`/static/vendor/pdfjs/pdf.worker.min.js`; there is no runtime CDN dependency.
