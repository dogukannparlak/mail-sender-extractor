# Changelog

All notable changes are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.7.0] - 2026-12-27

### Added
- The shared sidebar now includes Home, refreshes local account counts and keeps keyboard focus inside the open drawer on narrow screens.
- Scan results include accounts that failed to start. Retry failed scans without rescanning successful accounts.

### Changed
- Scan mail covers the inbox, archive and spam. The compact toolbar groups scan options and filters. Trash confirmation shows both the scanned total and the in-scope count when they differ.
- Each window remembers its sidebar preference and each account's search, filters, sort and scroll position. Bulk selections are cleared on navigation.

### Fixed
- Bulk trash, archive, label and mark-as-read confirmations apply only to the messages counted for that account. Later arrivals are excluded.
- Trashing inbox messages keeps archived and spam messages in the sender list. Undo restores cached messages and sender totals.
- Late responses no longer change another account's protection or preview state. Account changes preserve unsaved settings.
- Scans can be cancelled during initial message listing. Subscription alerts track message IDs and dates after unsubscribe, with a single pass through the cache.
- Preview buttons report the correct panel and expanded state. Keyboard focus stays clear of fixed toolbars, and long activity log paths wrap on narrow screens.

## [0.6.0] - 2026-12-20

### Added
- Account sidebar, combined read-only list, sender previews, command palette and localized macOS menus.
- Archive, label and mark as read with a five-action undo history per account. Background trash and restore with progress.
- Saved searches, smart lists, attachment counts, size estimates, weekly activity and subscription rankings.
- Resumable scans, virtual scrolling and optional Gmail filters with separate authorization.
- Keychain storage for new macOS sign-ins, opt-in migration and backup restore without access or refresh tokens.
- Manual release checks and rollback for matching Apple team-signed installations. The public DMG uses ad hoc signing.
- Separate read-only CLI authorization, CSRF tokens and pinned connections for one-click unsubscribe.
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
- The app and menu bar show unread inbox messages across signed-in accounts. Scanning does not reset this count.
- Optional check on open (`CHECK_ON_OPEN`), per-account sign-in warnings and last successful check times.
- macOS app: closing the window keeps the app running in the menu bar without a Dock icon (`RUN_IN_BACKGROUND`, on by
  default); quit with ⌘Q or the menu bar's Quit. While hidden, plain quit requests from other apps (for example
  helpers that quit windowless apps) are refused; logout and shutdown still quit it.
- macOS app: background unread count refresh every N minutes (`BACKGROUND_CHECK_MINUTES`, default 60, 0 = off).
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
