<p align="center"><img src="docs/media/hero.gif" alt="Forwardist: chat messages spiral into the Forwardist name, then the welcome screen opens" width="760"></p>

<h1 align="center">Forwardist</h1>
<p align="center"><b>New WhatsApp messages on your Mac, emailed to your assistant.</b><br>Runs on your Mac only. No account, no server, no subscription.</p>
<p align="center"><a href="docs/media/launch-film.mp4">▶ Watch the 30-second film</a></p>

<p align="center">
  <a href="https://github.com/geffen-studio/forwardist/actions/workflows/test.yml"><img alt="Tests" src="https://github.com/geffen-studio/forwardist/actions/workflows/test.yml/badge.svg"></a>
  <a href="https://github.com/geffen-studio/forwardist/actions/workflows/codeql.yml"><img alt="CodeQL" src="https://github.com/geffen-studio/forwardist/actions/workflows/codeql.yml/badge.svg"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/geffen-studio/forwardist"><img alt="OpenSSF Scorecard" src="https://api.scorecard.dev/projects/github.com/geffen-studio/forwardist/badge"></a>
  <a href="https://github.com/geffen-studio/forwardist/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/geffen-studio/forwardist?include_prereleases"></a>
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-blue"></a>
</p>

## Install

Paste this in Terminal:

```sh
curl -fsSL https://raw.githubusercontent.com/geffen-studio/forwardist/main/install.sh | bash
```

It downloads the latest release, checks its SHA-256, copies Forwardist into Applications and opens it in its own window.

Prefer a disk image? Download the **.dmg** file from the [latest release](https://github.com/geffen-studio/forwardist/releases), drag the app into Applications and open it. The first time, macOS asks you to allow it: **System Settings › Privacy & Security › Open Anyway**. Forwardist is open source and signed ad hoc, not with a paid Apple developer account.

Setup then takes about five minutes, one step at a time.

<p align="center"><img src="docs/media/setup.png" alt="The setup window: four steps on the left, the current step on the right" width="760"></p>

## What you need

- A Mac with macOS 13 or newer, Apple silicon or Intel
- WhatsApp for Mac, signed in
- A Gmail address (Forwardist sends from your own Gmail)
- An AI assistant that reads email: one connected to your Gmail (Claude, ChatGPT, Gemini and others can be), or one with its own email address

## What gets forwarded

| Forwarded | Not forwarded |
|---|---|
| The text of new messages in your chats and groups | Photos, videos, voice messages and files |
| Captions, plus a note when a photo or file arrives | Status updates |

Verification codes and card numbers are replaced with a short note before anything is sent (you can turn this off). Group chats can be switched off too.

## How it works

```
WhatsApp for Mac ──read──▶ Forwardist Reader ──▶ Forwardist ──Gmail──▶ your assistant's inbox
```

- **Forwardist Reader**, a small open-source reader ([credited here](THIRD-PARTY-NOTICES.md)), copies new messages from the database WhatsApp for Mac already keeps on your disk. It can't send or change anything. Neither it nor Forwardist signs in to your WhatsApp account or talks to WhatsApp's servers. It needs Full Disk Access, which the setup walks you through. Its download is pinned to one version and checked against a SHA-256 and its developer signature.
- **Forwardist** batches new messages and sends them from your Gmail over an encrypted connection. You connect Gmail with Google's own sign-in, which gives Forwardist permission to send email only: it can't read, change or delete your email. The sign-in is kept in your Mac's Keychain, never in a file.
- Two background tasks run while your Mac is awake. When it sleeps, messages wait and go out after it wakes.

<p align="center"><img src="docs/media/status.png" alt="The status screen: messages travelling from your chats to Gmail to the assistant" width="760"></p>

## Privacy

Everything happens on your Mac. Forwardist has no server and collects nothing. The only things that leave your Mac are the emails you set up, sent from your own Gmail. Details in [PRIVACY.md](PRIVACY.md).

## Questions

**How do I update?** Run the install command again, or download the new `.dmg` from the [latest release](https://github.com/geffen-studio/forwardist/releases). Your settings, your Google sign-in and the reader's Full Disk Access stay as they are.

**What if my Mac is asleep or off?** Nothing is lost. New messages wait and go out after it wakes.

**Does it work with Google Workspace accounts?** Yes, unless the workspace's admin blocks apps from sending email for you.

**Something isn't working.** Open an [issue](https://github.com/geffen-studio/forwardist/issues/new/choose). Please don't paste messages, email addresses or passwords.

## Remove it

Open Forwardist and choose **Remove Forwardist from this Mac**. It stops the background tasks and deletes its folder, your Google sign-in and the reader. WhatsApp itself isn't touched, and emails already sent stay sent.

## Security

See [SECURITY.md](SECURITY.md) to report a problem privately. Every release is built on GitHub from this repository, with a [build attestation](https://docs.github.com/actions/security-for-github-actions/using-artifact-attestations) you can check:

```sh
gh attestation verify Forwardist-1.0.0.zip --repo geffen-studio/forwardist
```

## Licence

MIT. Made by Geffen Studio. Forwardist ships with Python and a font under their own permissive licences, listed in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

Forwardist is an independent open-source project. It is not affiliated with, endorsed by or sponsored by Meta, WhatsApp, Google or Apple. WhatsApp is a trademark of WhatsApp LLC; Gmail is a trademark of Google LLC.
