# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Subscriptions page: protected senders carry a 🔒 badge; each row can copy the address, copy a `from:` search for
  Gmail, and open the sender's newest mail in Gmail (in the selected account).
- Subscriptions page: a confirmed one-click unsubscribe that failed is shown on the row until the sender is marked
  as unsubscribed.
- Main page preview: each previewed mail has "Open in Gmail", which opens that mail in the selected account.

- Main page filters: senders quiet for 1+/3+/6+/12+ months, and senders mailing 1+/3+/7+ times a week (mails divided
  by the weeks between their first and last mail, at least one week). Senders without dates (old cache) are hidden
  while these filters are on.
- Activity log: "This month" summary (mails cleaned up net of undos, senders unsubscribed from, including manual
  marks) and a table of earlier months.
- Setting "Check for new mail on open" (`CHECK_ON_OPEN`, off by default): runs "Anything new?" for every account when
  the main page opens, once per window; a notice appears only when something is new.
- macOS app: menu bar icon with "Open window", "Anything new?" (the result and new-mail count appear in the menu and
  next to the icon; "N new mails · scan" opens the window and scans every account), the two settings below and Quit.
- macOS app: closing the window keeps the app running in the menu bar without a Dock icon (`RUN_IN_BACKGROUND`, on by
  default); quit with ⌘Q or the menu bar's Quit. While hidden, plain quit requests from other apps (for example
  helpers that quit windowless apps) are refused; logout and shutdown still quit it.
- macOS app: background "Anything new?" check every N minutes (`BACKGROUND_CHECK_MINUTES`, default 60, 0 = off).
- macOS app: "Open at login" in the menu bar and on the Settings page (`SMAppService`, off by default; errors are
  shown, approval in System Settings is opened when needed). When started at login the window stays hidden.
- macOS build: the app is signed with an "Apple Development" certificate when one is in the keychain (ad-hoc
  otherwise, `SIGN_IDENTITY` overrides), after the Info.plist edit, so the signature stays valid.

### Changed
- CI installs Playwright and Chromium, so the browser tests run on every push instead of being skipped.

## [0.5.0] - 2026-11-08

First release with a macOS app. The unsigned `.dmg` is attached to the GitHub release.

### Added
- **macOS app** (`Mail Sender Extractor.app`): the same local app in its own window, native menu, app icon,
  external links open in the default browser, optional "Open in browser". Build with `packaging/macos/build.sh`
  (`install` copies it to /Applications). Data lives in `~/Library/Application Support/Mail Sender Extractor/`
  (override with `MAIL_CLEANER_HOME`).
- **In-app settings** (⌘,): language, default delete scope, Gmail quota, compact files; applied live.
- **Export and backup from the app:** sender list as CSV, data-folder shortcut, backup zip (to Downloads).
- **Built-in documentation** (Help): setup, features, configuration in English and Turkish.
- **Scanning:** cancel button for running scans, full scan for all accounts, and an "Anything new?" check that looks
  for new mail in every account without scanning.
- **Notifications:** select rows and mark them read or unread; clicking a notification marks it read.
- **Sign in again:** renew the Google session of an account whose token expired or was revoked.
- One **active account** shared by every page and tab, remembered between launches.
- Subscriptions: unsubscribed senders stay listed after their mails are deleted, missing names and links are filled
  from Gmail, multi-select category filter, full-width table; home page sorted by last mail date.

### Fixed
- "Mark all as read" on the Notifications page did nothing because of a leftover script error.
- A background check with an expired token reported a missing `credentials.json` instead of asking to sign in again.

### Notes
- If your Google Cloud project is in "Testing" status, Google expires the sign-in about every 7 days; set the
  publishing status to "In production" to avoid it (see `doc/setup.md`).
