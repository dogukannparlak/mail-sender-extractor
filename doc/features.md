# Features

- **Background scan with progress:** scans the inbox, spam and archive (Trash, Sent and Drafts are skipped). Message metadata is
  fetched with Gmail batch requests, with a progress bar and a time estimate. Gmail allows about 300 message reads per minute per
  user, so the app paces itself to that quota instead of hitting rate limits (10,000 messages ≈ 35 minutes the first time). The headers
  it read are cached per account, so **later scans only read the new messages**. Quick scans refresh categories and spam using Gmail label ID lists. Full scans read all headers again.
- **Unread mail** counts unread inbox messages across signed-in accounts. Scans do not reset the count. The menu bar lists account states and the home page flags expired sessions. Open settings, the data folder and configuration help from the macOS application menu.
- **All accounts** displays saved counts by sender and account. Moving to Trash and undoing run in the background for one account at a time. Progress counts senders when moving and messages when restoring.
- **Attachment counts** can be enabled in Settings. Each message counts once even with several attachments.
- **Scan all accounts at once:** Gmail counts the quota per account, so **Scan all accounts** runs every account in parallel with one
  progress bar each. Four accounts take as long as the slowest one, not the sum.
- **One row per sender:** messages are grouped by the actual address; the same address with different display names is one row.
  Switch to the **domain view** to see `shop.com` as a whole.
- **Categories without a model:** each sender is tagged *newsletter / promotion / notification / personal / spam* from Gmail's own
  tabs (`CATEGORY_*` labels), the `SPAM` label and the `List-Unsubscribe` header.
- **Search, filters, sorting:** search by name or address; filter by category or by *subscription link* (all / with a link / without a
  link); sort by mail count or name, and in the domain view also by the number of addresses per domain. "Select all" only selects the
  rows you can see.
- **Per-address actions inside a domain:** open a domain and every address in it has its own select box, *Preview*, *Copy*,
  *Protect* and *Unsubscribe*.
- **Protected senders:** lock an address or a whole domain (`@bank.com`, subdomains included). Locked senders can't be selected, and
  the server refuses to trash or unsubscribe them.
- **Delete with the real count:** choose *inbox only* or *all mail* (archive and spam included); the confirm dialog shows how many
  messages will actually move to Trash.
- **Undo:** the last five mail actions can be undone in reverse order per account. Messages come back with their original inbox, unread and spam state, so archived mail
  doesn't land in the inbox.
- **Unsubscribe only where there is a link:** the *Unsubscribe* button appears only for senders whose unsubscribe link
  (`List-Unsubscribe`, `https` or `mailto:`) could be read. One-click unsubscribe (RFC 8058) is only sent after you confirm the list of
  senders; otherwise you get a link or `mailto:` address to open yourself.
- **Subscriptions, notifications, activity log:** see [Pages](#pages).
- **Several Gmail accounts:** add accounts from the header and switch between them. Each account keeps its own sender list, scan, undo,
  subscriptions, notifications and log; the protected list is separate for each account too. Confirm dialogs name the account so you don't trash mail in
  the wrong one.
- **English and Turkish interface:** pick the language in the header; see [Language](configuration.md#language).
- **Preview and copy:** see a sender's latest subjects before deleting; copy an address.

## Screenshots

| | |
|---|---|
| ![Main page](screenshots/main.png) | ![Domain view with per-address actions](screenshots/domains.png) |
| **Main page:** one row per sender, with category, preview, copy, protect and unsubscribe. | **Domain view:** each address in a domain has its own actions and preview. |
| ![Scanning several accounts at once](screenshots/scan-all.png) | ![Subscriptions page](screenshots/subscriptions.png) |
| **Scan all accounts:** one progress bar per account, running in parallel. | **Subscriptions:** only senders with an unsubscribe link, with short link labels, filters and sorting. |
| ![Notifications page](screenshots/notifications.png) | ![Activity log](screenshots/log.png) |
| **Notifications:** new subscriptions, and senders that mail you after you unsubscribed. | **Activity log:** scans, deletes, undos and unsubscribes, per account. |

The screenshots use the built-in demo mode with fake data. Turkish versions are in [doc-tr/screenshots](../doc-tr/screenshots).
Regenerate both sets with `python scripts/make_screenshots.py` (see [development.md](development.md#screenshots)).

## Pages

Besides the main page (`/`), the app has three pages that show **one account at a time**. Use the account picker at the top (or
`?account=<address>` in the URL). On the main page the links in the header open them for the selected account.

| Page | Address | What it shows |
|---|---|---|
| Subscriptions | `/subscriptions` | Senders with a readable unsubscribe link: category, mail count, last mail, status (not unsubscribed / unsubscribed / unsubscribed but still mailing) and short link labels such as `emails.example.com` (the full address is in the tooltip and the link). **I unsubscribed** marks a sender you unsubscribed from yourself. Search, filter by category and status, sort by mail count, last mail or name. |
| Notifications | `/notifications` | Created after each scan: a sender seen as a subscription for the first time (not on the very first scan), and a sender you unsubscribed from that **sent new mail after you unsubscribed**. The header shows a red bubble with the unread count. Filter by type, unread only, sort by time or mail count. |
| Activity log | `/activity-log` | Scans (with how many new messages were read and how long it took), moves to Trash, undos, unsubscribes and account changes. Filter by type, errors only, sort by time. Stored in `accounts/<address>/activity_log.jsonl`. |

A sender is marked "unsubscribed" automatically after a confirmed one-click unsubscribe, or by hand with **I unsubscribed**. Whether
the unsubscribe really worked is only certain when no new mail comes afterwards: the app counts mail that arrived after the mark and
warns again whenever more has arrived since the last warning.

## Workspace and account data

- Use ⌘F or / to search, X to toggle selection, Delete for the Trash confirmation, ⌘K for commands and ⌘, for settings. In the desktop app, Pages opens a read-only sender window or the current page in a browser while the app is running.
- Quick scans reuse saved headers. A full scan fills missing size estimates. Saved searches and smart lists select senders. Review the message count and scope before applying an action to these senders.
- Gmail filters affect future mail, require separate consent and are managed per account. Remove app-created rules before adding protection. A Gmail filter can match more than an exact sender address.
- Settings can copy old tokens to macOS Keychain. Deleting the original file requires a separate confirmation. Backups contain private mail metadata and OAuth client settings. Restoration skips existing files and requires sign-in for restored accounts.
- Check for updates from the app menu. Open a release disk image, then select its signed app with Install Signed Update. The installed and incoming bundles must share an Apple team and identifier. Restore Previous Version uses the local backup.
