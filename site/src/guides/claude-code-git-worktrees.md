# How to run Claude Code in parallel with git worktrees

One Claude Code session changes files in one folder. Start a second session
in the same folder and the two edit the same files, run the same tests and
commit over each other. A git worktree fixes that: it is a second working
copy of the same repository, on its own branch, in its own folder. Give each
session a worktree and you can run as many as your plan and your attention
allow.

This page shows three ways to do it, from the one that needs nothing extra
to the one that does the bookkeeping for you.

## What a git worktree is

A normal clone has one working folder. `git worktree add` gives the same
repository another folder with a different branch checked out. All of them
share one history, so a commit made in one is visible from the others at
once, with no push or pull in between.

Two rules to know before you start:

- A branch can be checked out in only one worktree at a time.
- A worktree is a fresh checkout. Files git ignores, such as `.env` and
  `node_modules`, are not in it until you copy or install them.

## Way 1: plain git, one terminal per session

From your repository, make a worktree with a new branch for each task:

```bash
git worktree add ../shop-gift-cards -b gift-cards
git worktree add ../shop-cart-fix -b cart-fix
```

Open a terminal for each one and start Claude Code in it:

```bash
cd ../shop-gift-cards
npm install        # or whatever sets your project up
claude
```

Check what you have, and clean up when a task is merged:

```bash
git worktree list
git worktree remove ../shop-gift-cards
git branch -d gift-cards
```

This works with any version of Claude Code and any other tool. The cost is
that you keep track of the folders, the branches and the terminals yourself.

## Way 2: the `--worktree` flag in Claude Code

Claude Code can make the worktree for you. Run this from the repository:

```bash
claude --worktree gift-cards
```

According to
[Anthropic's worktrees documentation](https://code.claude.com/docs/en/worktrees),
this creates the worktree under `.claude/worktrees/gift-cards/` at the root
of your repository, on a new branch named `worktree-gift-cards`, and starts
Claude in it. `-w` is the short form, and leaving the name out gets you a
generated one. The repository needs at least one commit.

Three things from the same documentation are worth doing:

- Add `.claude/worktrees/` to `.gitignore`, so the worktrees do not show up
  as untracked files in your main checkout.
- List the ignored files a session needs in a `.worktreeinclude` file (it
  uses `.gitignore` syntax), for example `.env`. Claude Code copies them into
  each new worktree.
- When you exit, Claude Code offers to remove a worktree. Removing deletes
  the folder and its branch with the work in them, and ignored files are
  not counted as work, so copy out anything you need first.

Run the command again in another terminal with another name for the next
session.

## Way 3: let kcoder do the bookkeeping

[kcoder](/) is a free app that runs Claude Code underneath, on the same
Claude subscription, and gives every session a worktree without you asking:

- Click **+ new**, pick a repository, type the task. The session gets a
  worktree and a branch named `kcoder/<session name>`. The worktrees live in
  kcoder's own data folder, so nothing is added to your repository and
  nothing needs ignoring.
- All sessions are in one window, as a grid or one to four side by side, each
  showing whether it is working, waiting on you or done.
- Each session's changes open in a review view: accept, edit or reject each
  hunk, then merge the branch or open a draft pull request.
- Sessions run in a background service, so closing the window does not stop
  them, and a paired phone can answer questions and approve pushes.
- `/fanout <what to build>` asks a session to plan a goal as a few parallel
  tasks and starts a session for each.

<figure class="shot"><img loading="lazy" src="/img/sessions.webp" width="1600" height="1000" alt="Six Claude Code sessions running in parallel in kcoder, each in its own git worktree"></figure>

Install it with one command from the [home page](/#install).

## Which one to pick

| | Plain git | `claude --worktree` | kcoder |
|---|---|---|---|
| Sets up the worktree | you | Claude Code | kcoder |
| Where sessions run | a terminal each | a terminal each | one window, plus your phone |
| Seeing what each is doing | switch terminals | switch terminals | grid and panes with status |
| Reviewing before merge | `git diff` | `git diff` | review per hunk, then merge or draft PR |
| Closing the terminal or window | ends the session | ends the session | the session keeps working |
| Extra software | none | none | kcoder |

Two or three sessions on a quiet afternoon are fine in terminals. Past that,
the time goes into finding the right tab and remembering which branch is
which, and that is the part an app is for.

## Habits that keep parallel sessions out of trouble

- **Split by files, not by features.** Two sessions that both rewrite the
  same module produce a merge conflict no matter how they are isolated. Give
  each one a different part of the code.
- **Merge small and often.** After merging one branch, bring the others up
  to date (`git merge main` in each worktree, or ask the session to do it)
  before they drift.
- **Set each worktree up.** Dependencies, `.env` files and local databases
  do not follow a worktree. Decide once how a new one gets them.
- **Watch shared things.** Worktrees isolate files, not ports, databases or
  caches. Two dev servers both want port 3000.
- **Mind your plan.** Every session uses the same Claude subscription, so
  five sessions reach a usage limit about five times as fast as one.

## Questions

### How many Claude Code sessions can I run at once?

There is no fixed number. Your computer can hold many; your Claude plan's
usage limits and how much you can review are what run out first. Three to
five is a comfortable start.

### Do parallel sessions cost more?

Not per session. On a Claude subscription they all draw from the same usage
limits, so the limits are reached sooner.

### Can two sessions use the same branch?

No. Git allows a branch in one worktree at a time. Give each session its own
branch and merge them.

### Do I need to push for one worktree to see another's commits?

No. Worktrees of one repository share its history. A commit on `gift-cards`
can be merged from any other worktree right away.
