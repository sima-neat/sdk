# Systems Builder Guide

Standalone Docusaurus documentation for system engineers creating custom Modalix
images with Palette Image Builder, a companion to Palette SDK. Application
workflows belong at <https://developer.sima.ai/software>.

## Local preview

Use Node.js 24 and npm:

```sh
cd website
npm ci
npm start -- --host 127.0.0.1 --port 3040 --no-open
```

The development preview prepares English documentation. To build and preview all
five languages:

```sh
npm run build
npm run serve -- --host 127.0.0.1 --port 3040 --no-open
```

## Curated documentation

`docs-manifest.json` is the publication allowlist. Only those documents from
`../docs/` are copied into the generated site. Links to unpublished documents
inside `docs/` fail preparation. Other repository references link to GitHub.
Generated content, installed dependencies, and build output are excluded from Git.
The existing repository wordmark is copied during preparation for the navigation.
The favicon is the square SiMa brand mark from
<https://developer.sima.ai/img/sima-logo.png>, stored at
`static/img/sima-favicon.png`.

The manifest records the hostname and publication allowlist. `site-settings.cjs`
selects the channel: production uses `sdk/pib` with source links to `main`;
`DOCS_CHANNEL=preview` uses `sdk/pib@develop` with source links to `develop`
and serves the site under `/docs/sys-builder/` on `developer-stg.sima.ai`. To preview that layout locally:

```sh
DOCS_CHANNEL=preview npm run build
npm run serve -- --host 127.0.0.1 --port 3040 --no-open
# Open http://127.0.0.1:3040/docs/sys-builder/
```

Preview pages carry noindex metadata. The GitHub
Pages hostname is `sdk.neat.sima.ai`; building this site does not configure
GitHub Pages or DNS.

## Translations

English sources live in `../docs/`. Ukrainian, Japanese, Korean, and Traditional
Chinese sources live in `translations/`. The navigation has no language dropdown;
localized builds remain available at `/uk/`, `/ja/`, `/ko/`, and `/zh-Hant/`.
Homepage copy for every locale lives in `src/content/site-copy.json`.

After changing an English document, review and update each translation. Preserve
heading levels, command blocks, file paths, and link destinations. Record the
reviewed English source's SHA256 in `translations/source-hashes.json` for each
locale and document. Preparation rejects stale source hashes, different heading
structures, or changed executable examples. Localized headings retain English
anchor IDs so cross-document links work in every language.

Before pushing, run `npm run build` to check every locale and its internal links.

## Documentation publishing

`.github/workflows/docs-pages.yml` builds both channels in all five languages.
Pull requests, documentation tags, and dispatches on feature branches validate
without publishing.

- `main` publishes the production build to GitHub Pages at `sdk.neat.sima.ai`.
- `develop` publishes the preview build to
  `https://developer-stg.sima.ai/docs/sys-builder/` through Vulcan staging.

The publications have separate concurrency groups and destinations. Each
publisher consumes the validated artifact from its own run. Superseded develop
builds skip publication when the branch head has moved.

Staging uploads are limited to `s3://sima-neat-sys-builder-docs-staging/docs/sys-builder/`.
The dedicated `NeatStagingSysBuilderDocsPublisherRole` trusts only
`repo:sima-neat/sdk:ref:refs/heads/develop`; the publishing job deliberately has
no GitHub environment so its OIDC subject retains that exact branch ref.
The existing `vulcan-resolve-config` workflow reads the staging Developer Center
distribution settings. The dedicated bucket and its matching KMS alias are
explicit staging constants, separate from the shared root docs publisher. The
publisher replaces only its own prefix and invalidates `/docs/sys-builder` and `/docs/sys-builder/*`.

Vulcan's staging routing and publisher role must be deployed before enabling
publication from `develop`. See Vulcan's `docs/sys-builder-staging.md` guide.
No AWS credentials are stored as GitHub secrets. Staging retains the Developer
Center's network access restrictions and noindex response policy. Preview HTML
also carries noindex metadata and does not include a GitHub Pages `CNAME` file.

GitHub Pages environment protection remains limited to `main`. A failed staging
build does not publish. This workflow does not publish PIB packages: preview
installation still requires a qualified `sdk/pib@develop` package from the
separate image workflow.

## Reader paths

The published menu contains Palette SDK System Stack, Custom Image Workflow,
Build Kernel Packages, Example Image (with Neat Minimal beneath it), and
Palette Image Builder Reference.
The workflow explains the general lifecycle; the example owns the runnable sample
recipe; the reference owns technical rules and troubleshooting. The lower-level
system-software draft remains in the repository but is excluded from publication.

The system-stack diagram uses reviewable light/dark SVG sources under `../images/`.
Diagram assets are explicitly listed in `docs-manifest.json` and copied during
preparation. Markdown uses GitHub's theme fragments; site CSS follows the guide's
manual light/dark selection. Select the diagram to open its full-size SVG.
