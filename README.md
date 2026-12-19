# Mail Sender Extractor

*Other languages: [🇹🇷 Türkçe](doc-tr/README.md)*

A local Gmail workspace for macOS and browsers. Scan senders, preview recent mail, compare storage estimates and manage messages by account. Archive, label, mark as read or move to Trash with a count preview. Each account keeps its last five mail actions for undo, newest first.

Use **make demo** for fake accounts, **make run** for the local server and **make test** for the test suite after installing dependencies. The UI supports English and Turkish. Google handles authentication and mail access. One-click unsubscribe contacts the confirmed provider. Manual update checks contact GitHub.

![Demo showing the sender list, preview, actions and insights](doc/screenshots/demo.gif)

> 🤖 **Tip:** You can ask an AI agent (e.g. Claude Code, Codex) to do the Google Cloud setup for you. Do the Google sign-in and consent screens yourself, and don't paste the contents of your `client_secret_….json` into the chat.

![Sender list in demo mode](doc/screenshots/main.png)

## Highlights

- Fast rescans: headers are cached, so later scans only read new messages; several accounts can be scanned **at the same time**.
- One row per sender, **domain view** with per-address actions, search, filters and sorting, categories without any model.
- Safe deletes: moves to Trash with the real count, **undo**, protected senders; unsubscribe only where a link exists, one-click only after you confirm.
- **Subscriptions**, **Notifications** and **Activity log** pages for each account.
- Every Gmail account connects with its own Google Cloud client; no shared project or test-user list.

## Download (macOS)

Get `Mail-Sender-Extractor-0.6.0.dmg` from the [Releases](https://github.com/dogukannparlak/mail-sender-extractor/releases)
page for Apple silicon Macs. Verify the SHA-256 checksum, open the image and drag the app to Applications.
The public build uses an ad hoc signature and has no Apple notarization. macOS may block it.
In-app package installation requires matching Apple team signatures, so use manual installation for this build.
Everything else (Google Cloud client, adding accounts) is explained in the in-app **Help** or [setup](doc/setup.md).

## Quick start

Try it without a Gmail account (fake data, nothing leaves your machine):

```bash
git clone https://github.com/dogukannparlak/mail-sender-extractor.git
cd mail-sender-extractor
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
DEMO=1 python app.py
```

Open `http://localhost:5050`. To use your real Gmail, follow the [setup guide](doc/setup.md).

## Documentation

| Guide | What is in it |
|---|---|
| [Setup](doc/setup.md) | Demo mode, installing, the Google Cloud client, adding one or several Gmail accounts |
| [Features](doc/features.md) | Everything the app does, screenshots, the Subscriptions / Notifications / Activity log pages |
| [Configuration](doc/configuration.md) | `.env` settings, interface language, the command-line tool |
| [Architecture](doc/architecture.md) | How it works, project layout, front-end and translation structure, security notes |
| [Development](doc/development.md) | Tests, regenerating screenshots, adding a language |

Documentation in Turkish: [doc-tr](doc-tr/README.md).
