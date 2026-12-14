# Security

Please report security problems privately, through GitHub's
[private vulnerability reporting](https://github.com/geffen-studio/forwardist/security/advisories/new)
for this repository. Don't open a public issue for them.

You'll get an answer within a week. We fix confirmed problems before they are made public, and credit you if you'd like.

## Supported versions

Only the latest release gets security fixes.

## What to expect from a release

- Built on GitHub-hosted runners from a tagged commit, with a build attestation.
- The bundled Python comes from python-build-standalone, pinned by SHA-256.
- Forwardist Reader comes inside the app, taken at build time from its open-source project's own release (see THIRD-PARTY-NOTICES.md), pinned by version and SHA-256. Setup checks its developer signature before using it.
- `install.sh` pins the SHA-256 of the release it installs.
