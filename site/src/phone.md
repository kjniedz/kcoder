# Use Claude Code from your phone with kcoder

Coding agents stop and wait: for an answer, for permission to run a command,
for a yes before a push. If you are away from the desk, they wait until you
are back. kcoder puts every session on your phone, so the waiting ends when
you look at it.

<figure class="shot phone"><img loading="lazy" src="/img/phone.webp" width="520" height="1126" alt="kcoder on an iPhone: the list of Claude Code sessions, the working one on top, each with its last line"></figure>

## What you can do from the phone

- See every session, with what needs you on top, then what is working, then
  the rest.
- Read a session's conversation and send it a message, with photos or files
  attached.
- Approve or refuse a command, a push or a site the agent wants to open.
- Start a new session in any of your projects.
- Read the reports your project routines wrote, on the projects tab, and copy their next steps.
- Get a push notification when an agent asks for approval, has a question,
  or finishes.
- Talk to a session: `/talk` listens, sends what you said when you pause and
  reads the answer aloud. Approvals are never given by voice.
- Keep several computers on one phone and move between them.

## How it works

The sessions never leave your computer. Claude Code runs there, on your
Claude subscription, in your folders. The phone shows the same app the
desktop window shows, in a layout made for a small screen.

1. You turn the phone on in kcoder (Settings, then Phone) and a QR code
   appears.
2. You scan it with the phone's camera. The page that opens is your own
   computer's kcoder, reached through a relay.
3. On an iPhone, use Share, then Add to Home Screen, and allow notifications.
   On other phones, allow notifications when the page asks.

There is no app to install and no account to make. On a computer with no
screen, `kcoder phone on` draws the same QR code in the terminal.

## Is it private?

The QR code carries a 256-bit key that goes from your screen to your phone's
camera and never reaches the relay. Every message between the phone and your
computer is sealed with that key. The relay passes sealed messages along and
cannot read them: not your code, not your chats, not your prompts.

What the relay does store is listed, item by item, on the
[privacy page](/privacy). The relay's code is in the kcoder repository and
you can run your own.

Making a new key in the phone settings cuts off every phone paired before.

## What it needs

- kcoder running on a Mac, a Windows PC or a Linux machine. See the
  [install command](/#install).
- That computer awake and online. kcoder can hold a Mac awake with the lid
  closed while it is plugged in; the phone settings have the switch.
- A phone with a modern browser. iPhone needs the page added to the Home
  Screen for notifications.

## Questions

### Does Claude Code run on my phone?

No. It runs on your computer. The phone is a window onto those sessions, so
they have your files, your tools and your git setup.

### Does the phone work when my computer is asleep?

No. The page says the computer is offline until it wakes. Keep awake, in the
phone settings on the desktop, prevents that while the computer is plugged
in. Routines are different: "wake this Mac for routines" lets the Mac sleep
and wakes it just for them. And kcoder runs as a service on a Linux machine
with no screen, so a home server can be the computer that is always on.

### Does it cost anything?

No. kcoder is free and the relay is free. Sessions use your Claude
subscription exactly as they do at the desk.

### Can I use my own relay?

Yes. The relay is a small Cloudflare Worker in the `relay` folder of the
repository. Deploy it and point kcoder at its address in the phone settings.

More detail is in the guide under
[automation and the phone](/docs/automation).
