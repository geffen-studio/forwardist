# Changelog

## 1.0.2

- The one-line installer works with the bash that ships with macOS (1.0.1's failed with "unbound variable").
- The app no longer writes cache files inside itself on first launch, which broke its signature.
- Clear message if installing fails, with a link to the .dmg.
- Updating closes an open copy first.

## 1.0.1

- The app now carries the licence texts of the Python it bundles and of its font, in `Contents/Resources/licenses`. Nothing else changed.

## 1.0.0

First public release.

- Setup in five steps, one thing at a time: Mac check, reader, Full Disk Access, Gmail, turn on.
- Status screen with live delivery, pause, test email, and one-click removal.
- Bundled Python: no Apple developer tools needed.
- Codes and card numbers hidden by default; group chats optional; sent text cleared after 90 days by default.
