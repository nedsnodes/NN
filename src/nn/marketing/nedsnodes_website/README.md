# NedsNodes website

The project overview, served at `/`, is NN's manifesto, written in Google Docs. `build_nedsnodes_website.py` makes the page from `google_docs_export.html`, an export of that Doc, and the site styles in `layout.css`. `npm run dev` and `npm run build` run it for you.
To change the text, change the Doc and save a new export over `google_docs_export.html`: an edit made only in the export is lost at the next one. website_publishing__runbook, in the NN Drive folder, links the Doc and says how to export it and release the site.
The React starter is served at `/app/`. Add components to `src/App.jsx` and remove the
`noindex` tag in `app/index.html` when the app is ready to share.

Use Node.js 22.12 or newer and uv. Then run, in this directory:

```sh
npm ci
npm run dev
```

After you change `layout.css`, the export or the script, restart `npm run dev`: it builds the overview only when it starts.

Run `npm run build` to generate both pages in `dist/`. Use `npm run preview` to view
the production build locally.
