# Privacy

Forwardist runs entirely on your Mac. It has no server, no account and no analytics.

**What it reads:** new WhatsApp messages on this Mac, through Forwardist Reader, which only reads.

**What it sends:** emails with the text of new messages, from your own Gmail to the one address you choose. Photos, videos, voice messages, files and status updates are not sent. By default, verification codes and card numbers are replaced with a short note first.

**What it keeps on your Mac** (in `~/Library/Forwardist`):
- a local copy of your chats made by the reader;
- a queue of what is waiting to be sent;
- the text of what was sent, so nothing goes out twice. This text is cleared after 90 days by default; you can choose 30 or 7 days, or keep it.

**Google sign-in:** you connect your Gmail with Google's own sign-in page. Forwardist asks Google for one permission, **send email on your behalf** (`gmail.send`), plus your email address so it can show which Gmail is connected. It can't read, change or delete your email. Google's answer, a sign-in token, is stored only in your Mac's Keychain. It is used for one thing: sending the emails you set up, from your Gmail to the address you chose. Nothing from your Google account is sent to Geffen Studio or anyone else, and it is never used for ads or to train AI models.

Forwardist's use and transfer of information received from Google APIs adheres to the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy), including the Limited Use requirements.

You can remove the permission at any time at [myaccount.google.com/connections](https://myaccount.google.com/connections). Removing Forwardist from your Mac also asks Google to remove it.

Older setups that used a Gmail app password keep it in the Keychain the same way.

**What it never does:** send anything anywhere except the address you chose, change or delete anything in WhatsApp, or phone home.

**Removing it** deletes all of the above from your Mac. Emails already delivered stay in your assistant's inbox.

**Questions:** write to Geffen Studio at thegeffenstudio@gmail.com, or open an issue on [GitHub](https://github.com/geffen-studio/forwardist/issues).
