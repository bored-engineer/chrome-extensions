# Chrome Extension `manifest.json` Dataset
> [!NOTE]
> In April 2025, Google replaced [the API](https://github.com/bored-engineer/chrome-extensions/blob/a341f00b2ad6c1bcd7cb3002605205459a2736c4/.github/workflows/release.yml#L77) that was used to easily collect the `manifest.json` without downloading the entire CRX. As a result, there is a gap in the dataset:
> - [2025-04-15](https://github.com/bored-engineer/chrome-extensions/releases/tag/2025-04-15) is the last release before the gap with manifests.
> - There are no releases from 2025-04-16 through 2025-06-01.
> - Releases from [2025-06-02](https://github.com/bored-engineer/chrome-extensions/releases/tag/2025-06-02) through [2026-12-13](https://github.com/bored-engineer/chrome-extensions/releases/tag/2026-12-13) only contain the list of extension IDs (any `manifests.tar.bz2` before 2026-05-03 is empty).
> - Manifests resume with the [2026-12-14](https://github.com/bored-engineer/chrome-extensions/releases/tag/2026-12-14) release, which collects them from the store's current `batchexecute` RPC via [`decode.py`](./decode.py).
>
> Each release contains `sitemaps.tar.bz2` (the extension IDs), `manifests.tar.bz2` (`<id>.json` as served by the store) and `details.tar.bz2` (`<id>.json` with the store metadata: name, description, category, rating, users, version, publisher/trader info, privacy data types, languages, support/privacy URLs, screenshots, related extensions, etc).

This repository contains [`manifest.json`](https://developer.chrome.com/extensions/manifest) files (as well as associated store metadata) extracted from Chrome extensions from the [Chrome webstore](https://chrome.google.com/webstore/category/extensions). 

This dataset is [automatically updated](./.github/workflows/release.yml) every day. It's meant to be useful for analysis of the Chrome extension ecosystem, such as what permissions are requested, common Content Security Policies, etc.

This repository was directly inspired by [mandatoryprogrammer/chrome-extension-manifests-dataset](https://github.com/mandatoryprogrammer/chrome-extension-manifests-dataset).
