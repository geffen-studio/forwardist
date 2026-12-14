# Contributing

Thanks for helping. Forwardist is small on purpose, so the bar for new features is high and the bar for fixes is low.

## Reporting a problem

Open an [issue](https://github.com/geffen-studio/forwardist/issues/new/choose). Please don't paste messages, email addresses, phone numbers or passwords. Security problems go through [private reporting](https://github.com/geffen-studio/forwardist/security/advisories/new), never a public issue.

## Changing code

1. Fork, then make a branch from `main`.
2. Run the tests: `python3 -m pytest -q tests` (Python 3.12).
3. Shell scripts must pass `shellcheck` and stay ASCII only, because macOS ships bash 3.2.
4. Open a pull request. Say what changes for the person using the app, in one or two sentences. The checks have to pass, including the build and install test on a real Mac.

Keep the app's promises: it runs on the Mac only, it sends nothing but the emails the user set up, and it never signs in to WhatsApp.

## Versions

[Semantic Versioning](https://semver.org). Test builds carry a suffix such as `1.1.0-beta.1` and are marked as pre-releases. Every change is listed in [CHANGELOG.md](CHANGELOG.md).

## Conduct

Everyone here follows the [Code of Conduct](CODE_OF_CONDUCT.md).
