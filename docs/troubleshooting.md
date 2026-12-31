# Updates, uninstall, troubleshooting

Part of the [kcoder guide](../README.md#the-guide).

**Updates.** kcoder runs from your git checkout. When the daemon starts (and
once a day) it fetches the upstream branch; the app offers new commits and
the status bar shows "N new commits" until you take them. Accepting pulls,
reinstalls or rebuilds what changed, checks that the new code imports, and
restarts kcoderd; if the new daemon does not come up healthy the checkout is
reset to the previous commit. Open windows (the app and a paired phone)
reload themselves onto the new version when kcoderd comes back, waiting until
nothing is typed in a prompt. `kcoder update` lists, `kcoder update --now`
takes. Local changes block the pull; nothing is overwritten.

**Keep the daemon alive.** `kcoder daemon install` registers kcoderd as a
login item, so it is up when you open the app and comes back after a crash.
Without it the daemon starts on demand and a stopped daemon stays stopped
until the app or the CLI starts it.

**Uninstall.** `kcoder uninstall` removes the app, the login item, the daemon,
caches and the package; it keeps session history and keys unless told
otherwise. `--dry-run` prints what it would do.

**"kcoderd not running"** in the status bar: the app's window starts it again
by itself; a browser tab cannot, so run `kcoder app`. The Claude plan button
shows `plan ?` meanwhile; Claude is fine, the app just cannot reach kcoderd.

**Turning the phone on says "relay unreachable" with "certificate verify
failed".** The computer did not trust the certificate it was shown. kcoder
trusts the system's own certificate store together with certifi's list, and on
a Mac the roots an administrator added to the System keychain, so an antivirus
or an office network that inspects secure connections works as long as its
root is installed on the computer (it is, if browsers work). Update kcoder and
restart it first: versions before this fix trusted certifi's list alone. If it
still fails, turn off HTTPS scanning for kcoder in that product, or set
`SSL_CERT_FILE` to its root certificate before starting kcoder.

**The phone shows nothing, or "your Mac is offline", while the phone dialog
on the Mac says connected** and the daemon log repeats "phone: could not open
a local connection: Connection refused": the daemon's own Unix socket file
(`~/.local/share/kcoder/kcoderd.sock`) is dead. A second kcoderd started by
hand next to the running one used to replace the live socket file and then
die on the port, and every phone and terminal client that preferred the
socket was refused from then on. Since November 2026 the daemon binds the
port before it touches the socket, never removes a socket something still
answers on, and the phone's connection falls back to loopback TCP when the
socket refuses; on an older daemon, delete the socket file (the daemon
falls through to TCP) or restart kcoderd.

**A session shows ERROR.** Click **details** (on the red note, the sidebar
badge, the pane status or in the inbox). It shows the error, the last things
the turn did, a **send again** button, and **copy report** for a bug report.
Logs: `~/.local/share/kcoder/daemon.log` and
`~/.local/share/kcoder/sessions/<id>/events.jsonl`.

**"Claude Code's sign-in was refused (401 …)"** or any `authentication_error`
from a turn: Claude Code's login to your Claude account is no longer accepted
(it expired, was revoked, or an API key got into Claude Code's own settings).
Claude Code's own wording for this ("Login expired · Run /login to sign in
again") is caught too. Click **Reconnect Claude** on the red note, or type
`/login` in any chat: the Claude dialog opens with the sign-in link. On the
Mac the browser opens on it and hands the sign-in back by itself; from the
phone, open the link, sign in with the Claude account that holds the plan,
and paste the code the page shows into the dialog. kcoderd runs `claude auth
login` for you, so no Terminal window is involved (`kcoder login` in a
terminal still works). Then send again. Nothing was billed. If the session is pinned to **fable** (with `/model`), the error says so instead: Fable is not on
every plan and has its own weekly limit, and the error carries a **use the
plan's default model** button that unpins the session and sends the last
prompt again. The same button is on a weekly limit error for a pinned
model, or type `/model` and pick another one (`opus`, `sonnet`).

**"Claude Code was stopped from outside this turn (SIGTERM)"** means something
ended the `claude` process while it worked: a kill command, the system, or
another kcoderd instance. Nothing was re-run; send the message again.
