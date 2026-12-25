# NedsNodes website

The project overview is served at `/`. `build_nedsnodes_website.py` renders the Google Docs export `google_docs_export.html` and applies the site styles from `layout.css`.
The export comes from the manifesto in Google Docs. Fix the content in the Doc, then save a new export over this file: an edit made only here is lost at the next export.
The React starter is served at `/app/`. Add components to `src/App.jsx` and remove the
`noindex` tag in `app/index.html` when the app is ready to share.

Use Node.js 22.12 or newer and uv. Then run:

```sh
npm ci
npm run dev
```

After you change `layout.css` or the export, restart `npm run dev`: it builds the overview only when it starts.

Run `npm run build` to generate both pages in `dist/`. Use `npm run preview` to view
the production build locally.
