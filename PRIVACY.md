# Privacy

Forwardist runs entirely on your Mac. It has no server, no account and no analytics.

**What it reads:** new WhatsApp messages on this Mac, through Forwardist Reader, which only reads.

**What it sends:** emails with the text of new messages, from your own Gmail to the one address you choose. Photos, videos, voice messages, files and status updates are not sent. By default, verification codes and card numbers are replaced with a short note first.

**What it keeps on your Mac** (in `~/Library/Forwardist`):
- a local copy of your chats made by the reader;
- a queue of what is waiting to be sent;
- the text of what was sent, so nothing goes out twice. This text is cleared after 90 days by default; you can choose 30 or 7 days, or keep it.

Your Gmail app password is stored in the macOS Keychain.

**What it never does:** send anything anywhere except the address you chose, change or delete anything in WhatsApp, or phone home.

**Removing it** deletes all of the above from your Mac. Emails already delivered stay in your assistant's inbox.
