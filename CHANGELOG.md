# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org). Versions 1.0.0 to 1.0.3 are pre-releases made while testing on real Macs.

## Unreleased

- Connect Gmail with **Sign in with Google** instead of an app password. Forwardist asks only for permission to send email; it can't read, change or delete your email. No 2-Step Verification or 16-letter password needed.
- Emails are sent through the Gmail API. Setups that already use an app password keep working.
- Removing Forwardist also asks Google to remove its permission.
- Forwardist opens in its own window instead of a browser tab, with a calm light look and the Mac's own font.
- The reader now comes inside Forwardist: nothing extra to download during setup, and setup is 4 steps instead of 5.
- Plainer wording throughout setup.
- Plainer wording on the status page, in Advanced settings, and when removing Forwardist.
- macOS now lists the background task as Forwardist instead of python3.
- A large chat history no longer stalls forwarding: a slow read is left to finish instead of being stopped and retried, and Forwardist rests between reads so it is not busy all the time.
- Fixed a leak that could fill the disk: when a read of the chats was stopped half way, the reader's temporary copy of the chat database (hundreds of MB) stayed behind. The reader now works in Forwardist's own scratch folder, leftovers are cleared automatically, and a reader is asked to stop before it is forced.
- Switching to another Gmail removes the old sign-in from this Mac and ends it at Google.
- Forwardist Reader has a friendly icon in Finder instead of the black "exec" one.
- Says so plainly when the Mac is almost out of disk space.
- Problem emails and notifications are written in plain words.
- After an update, background tasks that are already on are brought up to date by themselves.
- The disk image is opened and tested before every release.
- New launch film and animation showing the 1.1 app.
- A small website (home page and privacy policy) is ready in `site/`; `scripts/build_site.py` builds it.
- "Start from now" really starts from the moment you turn Forwardist on, even if setup was spread over several days.
- The last Gmail step asks how your assistant reads email: in your own Gmail (nothing to type) or at its own address.
- The test-email screen tells you what to ask your assistant to look for.
- After signing in with Google, the browser tab closes itself and Forwardist comes back to the front.
- If Google ends the sign-in later, one click on the status page signs in again, tests and resumes.
- Forwardist stays open while its window is open, and remembers the Google sign-in if it is reopened mid-setup.
- Fixed: finishing setup with Google sign-in failed with an unrelated "app password" message.
- Calmer setup: the Mac check ticks item by item, every step ends on a clear "done" before you continue, nothing starts until you click, and Full Disk Access is one move (Settings and the folder open together).
- Coming back from Settings checks access by itself and shows a clear result; the first read has its own screen.
- Testers can install a pre-release with the one-line command by giving its version and checksum.

## 1.0.3

- Fixed: setup could stay on "Reading WhatsApp for the first time" after the read had finished (seen on macOS 27), and then wrongly say the switch wasn't on.

## 1.0.2

- The one-line installer works with the bash that ships with macOS (1.0.1's failed with "unbound variable").
- The app no longer writes cache files inside itself on first launch, which broke its signature.
- Clear message if installing fails, with a link to the .dmg.
- Updating closes an open copy first.
- The reader is installed as **Forwardist Reader**, so that is the name you see in Full Disk Access. It is still the open-source wacrawl, credited in THIRD-PARTY-NOTICES.md, and its licence is saved next to it. If you set up an earlier version, turn on Full Disk Access for Forwardist Reader once, and you can remove the old entry.

## 1.0.1

- The app now carries the licence texts of the Python it bundles and of its font, in `Contents/Resources/licenses`. Nothing else changed.

## 1.0.0

First public release.

- Setup in five steps, one thing at a time: Mac check, reader, Full Disk Access, Gmail, turn on.
- Status screen with live delivery, pause, test email, and one-click removal.
- Bundled Python: no Apple developer tools needed.
- Codes and card numbers hidden by default; group chats optional; sent text cleared after 90 days by default.
