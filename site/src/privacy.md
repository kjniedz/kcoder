# Privacy

kcoder has no account, no analytics and no telemetry. Your code, your chats
and your settings stay on your computer. This page lists everything kcoder
and this website contact or store.

## The app

These are the only outside services the app talks to, and when:

| Service | When | What is sent |
|---|---|---|
| Claude (through the Claude Code CLI) | every turn of a Claude session | the conversation, as with Claude Code itself |
| Another AI provider's API | only for sessions on a provider you added a key for | the conversation |
| GitHub (`git`, `gh`, api.github.com) | clone, push, pull requests, issues, checks, and the daily check for a kcoder update | what those commands send, as your GitHub account |
| Codex, Antigravity or OpenCode (their own programs) | only for sessions you start on one, or after a plan limit with "go on with another agent" switched on | the conversation, as that program sends it on your sign-in there |
| The phone relay | only after you pair a phone | sealed messages the relay cannot read, and push notifications |
| The phone relay, for hooks | only for a hook address you made | the body the outside service posted, readable by the relay, kept for up to a day while the computer is off |
| Sentry, PostHog, Stripe, RevenueCat | only for a project you connected to one, with a read-only key you pasted | requests for that project's errors and numbers |
| A web address you asked kcoder to watch | every five minutes | a plain request, to see whether it answers |
| The package managers' audits (`npm audit`, `pip-audit` and the like) | only in the weekly dependency report | what those tools send |
| Railway, Supabase, Cloudflare CLIs | only in a project that uses one, to show its deploy status | what those CLIs send, as your account there |
| Google Fonts | only with the montserrat style chosen under Customize | a request for the font |
| ipinfo.io, ipapi.co, ipwho.is | only with the conditions accent on and following your location | a request from your IP address, to find your city |
| Open-Meteo | only with the conditions accent on (snow) | a latitude and longitude |
| CoinGecko, Binance | only with the conditions accent on (bitcoin) | nothing about you |

The conditions accent is off on a new install.

## The phone relay

The phone feature is off until you turn it on. When it is on, your computer
keeps one outbound connection to a relay (relay.kcoder.app unless you run
your own), and your phone opens a page on that relay.

Every message between the phone and your computer is sealed with a key that
only the two of them hold. The relay passes those messages along and cannot
read them. It never sees your code, your chats or your prompts.

For each computer that turned the phone on, the relay stores:

- a random token that identifies the computer to the relay
- a hash of the pairing key, which a phone shows to be let through
- the computer's name, as shown on the phone when it is offline
- the version of the kcoder web app the computer serves, to cache its files
- for each phone that allowed notifications: an id, a name and the push
  subscription the phone's browser issued
- when the computer was last connected

A hook is the one thing the relay can read. A hook is an address you make so
an outside service (an error tracker, a form, a script of yours) can start a
session by posting to it. The relay holds a hash of each hook address, passes
the posted body to your computer, and keeps it for up to a day if the
computer is off, twenty at most. The sender is not your paired phone, so the
body is not sealed. Do not point a service at a hook if its messages must not
pass through a relay in the clear; run your own relay, or use `kcoder
trigger` from a script on the computer itself. No hooks exist until you make
one.

"New key" on the computer replaces the pairing and removes every stored
phone. "Turn off" deletes everything the relay holds for that computer.

The relay runs on Cloudflare Workers, and Cloudflare handles the network
traffic as it does for any site it serves.

## This website

kcoder.app is a set of static pages on Cloudflare. It sets no cookies, loads
no third-party scripts and has no analytics of its own. The install commands
fetch the installer scripts from the kcoder repository on GitHub.

## Questions

Open an issue at https://github.com/kjniedz/kcoder/issues, or for a security
problem follow the [security page](/security).
