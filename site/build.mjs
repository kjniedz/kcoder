// Builds the kcoder.app website into site/public/.
//
//   node site/build.mjs
//
// The home page and the business page are hand-written (src/*.html). The guide,
// the changelog, the security policy and the privacy page are rendered from the
// same markdown the repository shows, so the site and the repo never disagree.
// No dependencies: markdown is rendered by the copy of marked the app ships.
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.dirname(here);
const src = path.join(here, 'src');
const out = path.join(here, 'public');
const require = createRequire(import.meta.url);
const { marked } = require(path.join(root, 'kcoder/web/vendor/marked.min.js'));

const SITE = 'https://kcoder.app';
const REPO = 'https://github.com/kjniedz/kcoder';
const CONTACT = 'hello@kyleniedzwiecki.com';
const read = (...p) => fs.readFileSync(path.join(...p), 'utf8');
const version = (read(root, 'kcoder/__init__.py').match(/__version__\s*=\s*"([^"]+)"/) || [])[1] || '';
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const layout = read(src, 'layout.html');
const css = read(src, 'style.css');
const cssv = String(css.length) + '-' + [...css].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7).toString(36);
const pages = [];      // for the sitemap

// the day a source file last changed, from git (today when it is not committed yet)
function changed(...files) {
  let best = '';
  for (const f of files) {
    try { const d = execFileSync('git', ['-C', root, 'log', '-1', '--format=%cs', '--', f], { encoding: 'utf8' }).trim(); if (d > best) best = d; } catch {}
  }
  return best || new Date().toISOString().slice(0, 10);
}

// the day a source file was first committed
function first(f) {
  try { const d = execFileSync('git', ['-C', root, 'log', '--diff-filter=A', '--follow', '--format=%cs', '--', f], { encoding: 'utf8' }).trim().split('\n').pop(); if (d) return d; } catch {}
  return changed(f);
}

function write(rel, text) {
  const full = path.join(out, rel);
  fs.mkdirSync(path.dirname(full), { recursive: true });
  fs.writeFileSync(full, text);
}
function copy(from, rel) {
  const full = path.join(out, rel);
  fs.mkdirSync(path.dirname(full), { recursive: true });
  fs.copyFileSync(from, full);
}

function page({ url, file, title, description, body, jsonld = [], ogtype = 'website', ogtitle, robots = 'index, follow, max-image-preview:large', lastmod, priority = '0.6', listed = true }) {
  if (description.length > 160) throw new Error(`description over 160 characters (${description.length}): ${url}`);
  if (title.length > 62) throw new Error(`title over 62 characters (${title.length}): ${url}`);
  const ld = jsonld.map((o) => `<script type="application/ld+json">${JSON.stringify(o).replace(/</g, '\\u003c')}</script>`).join('\n');
  let html = layout
    .replaceAll('{{title}}', esc(title)).replaceAll('{{ogtitle}}', esc(ogtitle || title)).replaceAll('{{description}}', esc(description))
    .replaceAll('{{canonical}}', SITE + url).replaceAll('{{robots}}', robots).replaceAll('{{ogtype}}', ogtype)
    .replaceAll('{{contact}}', CONTACT).replaceAll('{{cssv}}', cssv).replaceAll('{{year}}', String(new Date().getFullYear()))
    .replace('{{jsonld}}', () => ld).replace('{{body}}', () => body);
  if (robots === 'noindex') html = html.replace(/<link rel="canonical"[^>]*>\n/, '');
  if (/\u2014/.test(html)) throw new Error(`an em dash in ${url}`);
  write(file, html);
  if (listed) pages.push({ url, lastmod: lastmod || changed('site'), priority });
}

const crumbs = (items) => ({
  '@context': 'https://schema.org', '@type': 'BreadcrumbList',
  itemListElement: items.map(([name, url], i) => ({ '@type': 'ListItem', position: i + 1, name, item: SITE + url })),
});

// ---- markdown pages: the links and images of the repository, pointed at the site
const DOCS = {
  app: ['The kcoder app: sessions, panes, inbox and settings', 'A guide to the kcoder app: sessions and panes, the background tab, skills, the inbox, stats, settings and the optional extras.'],
  safety: ['Working safely with coding agents in kcoder', 'Trust levels, diff review, checkpoints, secret scanning, plan-only billing and several Claude accounts: how kcoder keeps agent work safe.'],
  automation: ['Automation, scheduled tasks and the phone', 'Model routing, live previews, scheduled tasks, the morning brief and kcoder on your phone through a relay that cannot read your messages.'],
  terminal: ['The kcoder terminal client and other AI providers', 'Use kcoder from a terminal against the same background sessions, and connect other AI providers with your own API key.'],
  troubleshooting: ['Update, uninstall and troubleshoot kcoder', 'How kcoder updates itself, how to uninstall it, and what to do when the app, the daemon or Claude Code does not behave.'],
  developing: ['Developing kcoder: run from source, tests, code map', 'Run kcoder from a checkout, run the tests and the smoke test, and find your way around the code.'],
};
const LINKS = { 'README.md': '/', '../README.md': '/', 'CHANGELOG.md': '/changelog', '../CHANGELOG.md': '/changelog', 'SECURITY.md': '/security', '../SECURITY.md': '/security' };
function fixLinks(html) {
  return html
    .replace(/href="([^"#]+?)(#[^"]*)?"/g, (m, href, hash = '') => {
      if (/^[a-z]+:/i.test(href) || href.startsWith('/')) return m;
      if (href in LINKS) return `href="${LINKS[href] === '/' && hash === '#the-guide' ? '/docs/' : LINKS[href] + hash}"`;
      const d = href.match(/^(?:\.\.\/)?(?:docs\/)?([a-z]+)\.md$/);
      if (d && DOCS[d[1]]) return `href="/docs/${d[1]}${hash}"`;
      return `href="${REPO}/blob/main/${href.replace(/^(\.\.\/)+/, '')}${hash}"`;
    })
    .replace(/<a href="mailto:[^"]*@example\.[a-z]+">(.*?)<\/a>/g, '$1')      // an example address in the text is not a link
    .replace(/<a href="(https?:\/\/[^"]+)"/g, '<a rel="noopener" href="$1"')
    .replace(/<img src="(?:\.\.\/)?(?:docs\/)?([a-z0-9-]+)\.png"/g, (m, name) => fs.existsSync(path.join(src, 'img', name + '.webp')) ? `<img loading="lazy" src="/img/${name}.webp"` : `<img loading="lazy" src="${REPO}/raw/main/docs/${name}.png"`)
    .replace(/<table>/g, '<div class="tablewrap"><table>').replace(/<\/table>/g, '</table></div>');
}
function ids(html) {
  const seen = new Set();
  return html.replace(/<h([23])>(.*?)<\/h\1>/g, (m, n, inner) => {
    let id = inner.replace(/<[^>]+>/g, '').toLowerCase().replace(/&[a-z]+;/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'section';
    while (seen.has(id)) id += '-2';
    seen.add(id);
    return `<h${n} id="${id}">${inner}</h${n}>`;
  });
}
function md(text) {
  text = text.replace(/^Part of the \[kcoder guide\]\([^)]*\)\.\n+/m, '');
  return ids(fixLinks(marked.parse(text, { gfm: true })));
}
function article({ url, file, title, description, markdown, trail, source, priority, type = 'TechArticle', h1 }) {
  // the page's one heading says what the page is about in words people search for; the repository's file keeps its short one
  const content = h1 ? md(markdown).replace(/<h1>.*?<\/h1>/, () => `<h1>${esc(h1)}</h1>`) : md(markdown);
  const body = `<section class="prose"><p class="crumbs">${trail.map(([n, u], i) => i < trail.length - 1 ? `<a href="${u}">${esc(n)}</a> / ` : esc(n)).join('')}</p>\n${content}</section>`;
  const lastmod = changed(source);
  page({
    url, file, title, description, body, ogtype: 'article', lastmod, priority,
    jsonld: [crumbs(trail), type === 'TechArticle'
      ? { '@context': 'https://schema.org', '@type': 'TechArticle', headline: h1 || title, description, url: SITE + url, mainEntityOfPage: SITE + url, image: SITE + '/og.png', datePublished: first(source), dateModified: lastmod, author: { '@type': 'Person', name: 'Kyle Niedzwiecki' }, publisher: { '@type': 'Organization', '@id': SITE + '/#org', name: 'kcoder', url: SITE + '/', logo: SITE + '/icon-512.png' }, about: { '@type': 'SoftwareApplication', '@id': SITE + '/#software', name: 'kcoder', url: SITE + '/' } }
      : { '@context': 'https://schema.org', '@type': 'WebPage', name: h1 || title, description, url: SITE + url, dateModified: lastmod, isPartOf: { '@type': 'WebSite', '@id': SITE + '/#website', name: 'kcoder', url: SITE + '/' } }],
  });
}

// ---- start clean
fs.rmSync(out, { recursive: true, force: true });
fs.mkdirSync(out, { recursive: true });

// ---- the home page
const FAQ = [
  ['Can I run multiple Claude Code agents at the same time?', 'Yes. Every kcoder session is its own Claude Code agent with its own git branch and worktree, so several can change the same repository at once without touching each other\'s files. You see all of them in one window, one to four side by side. How many you can run at once depends on your Claude plan\'s limits, and kcoder shows how much of the plan is left.'],
  ['Does kcoder need an Anthropic API key?', 'No. Claude sessions run through Claude Code, signed in with your claude.ai subscription. kcoder never moves a Claude session to an API key or to extra-usage credits: at a plan limit the turn stops. API keys are only used if you choose to add another AI provider yourself.'],
  ['How is kcoder different from using Claude Code directly?', 'kcoder runs Claude Code underneath and adds what you need to run several agents at once: a worktree and branch per session, a review of every change hunk by hunk, checkpoints to undo to, secret scanning, an approval step before a push, a background service that keeps sessions alive with the window closed, and a phone inbox with push notifications.'],
  ['Does kcoder work on Windows?', 'Yes. kcoder runs on Windows 10 and 11, on macOS and on Linux. One command installs it on each, and the installer sets up Git and Python if they are missing.'],
  ['Can I reach my Claude Code sessions from my phone, and is it private?', 'Yes. Pair a phone by scanning a QR code and every session is there, with approvals and push notifications. The QR code carries a 256-bit key that never reaches the relay, and every message between the phone and your computer is sealed with it, so the relay passes along bytes it cannot read. Your computer opens no port.'],
  ['Is kcoder free, and where does my code go?', 'kcoder is free and open source under the Apache 2.0 licence. It has no account, no analytics and no telemetry, and your code, chats and settings stay on your computer. A Claude session sends its conversation to Claude, exactly as Claude Code does. kcoder is an independent project and is not affiliated with Anthropic.'],
  ['Does kcoder work with Codex or other agents?', 'Yes. A session can run on Codex, Antigravity (the agent from Google) or OpenCode, through that program and your own sign-in to it, with the same worktrees, review, proof and phone around it. When your Claude plan reaches its limit, a session can go on with one of them if you switch that on. kcoder never moves work to a pay-per-token key by itself.'],
  ['What do I need before installing?', 'A Mac, a Windows PC or a Linux machine, and a Claude subscription for the Claude sessions. The installer takes care of the rest, and the first run walks you through signing in to Claude and connecting GitHub.'],
];
const faqHtml = FAQ.map(([q, a]) => `  <details><summary>${esc(q)}</summary><p>${esc(a)}</p></details>`).join('\n');
const homeDesc = 'Free app for Mac, Windows and Linux. Run several Claude Code agents at once on your Claude plan, each in its own git worktree. Review, approve from your phone.';
page({
  url: '/', file: 'index.html', priority: '1.0', lastmod: changed('site', 'README.md', 'kcoder/__init__.py'),
  title: 'Run Multiple Claude Code Agents in Parallel | kcoder',
  ogtitle: 'kcoder: run several Claude Code agents at once',
  description: homeDesc,
  body: read(src, 'home.html').replaceAll('{{version}}', esc(version)).replace('{{faq}}', () => faqHtml),
  jsonld: [
    { '@context': 'https://schema.org', '@type': 'WebSite', '@id': SITE + '/#website', url: SITE + '/', name: 'kcoder', description: homeDesc, inLanguage: 'en', publisher: { '@id': SITE + '/#org' } },
    { '@context': 'https://schema.org', '@type': 'Organization', '@id': SITE + '/#org', name: 'kcoder', url: SITE + '/', logo: SITE + '/icon-512.png', sameAs: [REPO], founder: { '@type': 'Person', name: 'Kyle Niedzwiecki' } },
    {
      '@context': 'https://schema.org', '@type': 'SoftwareApplication', '@id': SITE + '/#software', name: 'kcoder', url: SITE + '/',
      description: 'kcoder runs several Claude Code coding agents at once on your own computer, on your Claude subscription, each in its own git worktree, with diff review, checkpoints, secret scanning, a background service and a phone inbox.',
      applicationCategory: 'DeveloperApplication', operatingSystem: 'macOS, Windows 10, Windows 11, Linux', softwareVersion: version,
      offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' }, isAccessibleForFree: true,
      downloadUrl: SITE + '/#install', installUrl: SITE + '/#install', releaseNotes: SITE + '/changelog', softwareHelp: SITE + '/docs/',
      image: SITE + '/og.png', screenshot: [SITE + '/img/chat-3-panes.webp', SITE + '/img/sessions.webp', SITE + '/img/changes.webp'],
      author: { '@type': 'Person', name: 'Kyle Niedzwiecki' }, publisher: { '@id': SITE + '/#org' },
      featureList: ['Several Claude Code agents in parallel', 'A git worktree and branch per session', 'Diff review hunk by hunk', 'Checkpoints and undo', 'Secret scanning', 'Push approval', 'A record of the checks that ran', 'Codex, Antigravity and OpenCode sessions', 'Errors, revenue and uptime per project', 'Background service', 'Phone inbox with push notifications', 'Scheduled tasks'],
    },
    { '@context': 'https://schema.org', '@type': 'FAQPage', mainEntity: FAQ.map(([q, a]) => ({ '@type': 'Question', name: q, acceptedAnswer: { '@type': 'Answer', text: a } })) },
  ],
});

// ---- for your business
page({
  url: '/business', file: 'business.html', priority: '0.8',
  title: 'Run a One-Person Software Company with kcoder',
  description: 'Agents do the work, you approve what ships: scheduled routines, marketing drafts, deploy status and one inbox of decisions, on your desk or your phone.',
  body: read(src, 'business.html'),
  jsonld: [crumbs([['kcoder', '/'], ['For your business', '/business']])],
});

// ---- the guide
const order = ['app', 'safety', 'automation', 'terminal', 'troubleshooting', 'developing'];
for (const name of order) {
  const [title, description] = DOCS[name];
  const text = read(root, 'docs', name + '.md');
  const h1 = (text.match(/^# (.+)$/m) || [, name])[1];
  article({ url: `/docs/${name}`, file: `docs/${name}.html`, title, h1: title, description, markdown: text, trail: [['kcoder', '/'], ['Guide', '/docs/'], [h1, `/docs/${name}`]], source: `docs/${name}.md`, priority: '0.7' });
}
page({
  url: '/docs/', file: 'docs/index.html', priority: '0.8', lastmod: changed('docs'),
  title: 'kcoder guide: install, use and automate',
  description: 'The kcoder guide: the app, working safely with coding agents, automation and the phone, the terminal client, and troubleshooting.',
  body: `<section class="prose"><p class="crumbs"><a href="/">kcoder</a> / Guide</p><h1>The kcoder guide</h1><p>New here? <a href="/#install">Install kcoder</a> with one command, then start with the app.</p><ul class="doclist">${order.map((n) => `<li><a href="/docs/${n}">${esc((read(root, 'docs', n + '.md').match(/^# (.+)$/m) || [, n])[1])}</a><p>${esc(DOCS[n][1])}</p></li>`).join('')}</ul></section>`,
  jsonld: [crumbs([['kcoder', '/'], ['Guide', '/docs/']])],
});
article({ url: '/changelog', file: 'changelog.html', title: 'kcoder changelog: what changed in each version', h1: 'kcoder changelog', type: 'WebPage', description: `Every kcoder release up to version ${version} and what changed in it, newest first: new features, fixes, and changes to the app, the phone and the installers.`, markdown: read(root, 'CHANGELOG.md'), trail: [['kcoder', '/'], ['Changelog', '/changelog']], source: 'CHANGELOG.md', priority: '0.5' });
article({ url: '/security', file: 'security.html', title: 'kcoder security policy and how to report a problem', h1: 'kcoder security policy', type: 'WebPage', description: 'How to report a security problem in kcoder, which versions get fixes, and what kcoder can reach on your computer.', markdown: read(root, 'SECURITY.md'), trail: [['kcoder', '/'], ['Security', '/security']], source: 'SECURITY.md', priority: '0.4' });
article({ url: '/privacy', file: 'privacy.html', title: 'kcoder privacy: what the app and the relay see', h1: 'kcoder privacy: what the app and the relay see', type: 'WebPage', description: 'kcoder has no account, analytics or telemetry. Every service the app contacts, and exactly what the phone relay stores.', markdown: read(src, 'privacy.md'), trail: [['kcoder', '/'], ['Privacy', '/privacy']], source: 'site/src/privacy.md', priority: '0.4' });

// ---- pages written for the site: a how-to, the phone, and the comparisons
const EXTRA = [
  { url: '/guides/claude-code-git-worktrees', src: 'guides/claude-code-git-worktrees.md', priority: '0.8',
    title: 'Run Claude Code in Parallel with Git Worktrees', description: 'Three ways to run several Claude Code sessions at once with git worktrees: plain git, the --worktree flag, and kcoder. Commands, trade-offs and habits.',
    trail: [['kcoder', '/'], ['Guides', '/guides/claude-code-git-worktrees'], ['Claude Code and git worktrees', '/guides/claude-code-git-worktrees']] },
  { url: '/phone', src: 'phone.md', priority: '0.8',
    title: 'Use Claude Code from Your Phone | kcoder', description: 'Every Claude Code session on your phone: answer questions, approve commands and pushes, get notifications. Sealed end to end, nothing to install.',
    trail: [['kcoder', '/'], ['Phone', '/phone']] },
];
const COMPARE = [
  ['conductor', 'kcoder vs Conductor', 'kcoder and Conductor compared: platforms, agents, isolation, review, phone, price and licence, from each project\'s own pages.'],
  ['claude-squad', 'kcoder vs Claude Squad', 'kcoder and Claude Squad compared: app or terminal, agents, isolation, review, phone, price and licence, from each project\'s own pages.'],
  ['vibe-kanban', 'kcoder vs Vibe Kanban', 'kcoder and Vibe Kanban compared: how each runs coding agents in parallel, review, phone, price and licence, from each project\'s own pages.'],
].filter(([slug]) => fs.existsSync(path.join(src, 'compare', slug + '.md')));
for (const [slug, title, description] of COMPARE) {
  EXTRA.push({ url: `/compare/${slug}`, src: `compare/${slug}.md`, priority: '0.7', title: `${title}: an honest comparison`, description,
    trail: [['kcoder', '/'], ['Compare', '/compare/'], [title, `/compare/${slug}`]] });
}
for (const e of EXTRA) {
  article({ url: e.url, file: e.url.slice(1) + '.html', title: e.title, description: e.description, markdown: read(src, e.src), trail: e.trail, source: 'site/src/' + e.src, priority: e.priority });
}
if (COMPARE.length) {
  page({
    url: '/compare/', file: 'compare/index.html', priority: '0.7',
    title: 'kcoder compared with other ways to run Claude Code',
    description: 'How kcoder compares with other tools for running coding agents in parallel, with every fact taken from each project\'s own pages.',
    body: `<section class="prose"><p class="crumbs"><a href="/">kcoder</a> / Compare</p><h1>kcoder compared with other tools</h1><p>Several tools run coding agents side by side. These pages set kcoder next to three of them. Every fact about another tool comes from its own website or repository on the date shown on the page, and each page says who the other tool suits better.</p><ul class="doclist">${COMPARE.map(([slug, title, d]) => `<li><a href="/compare/${slug}">${esc(title)}</a><span>${esc(d)}</span></li>`).join('')}<li><a href="/#compare">kcoder vs Claude Code in terminal tabs</a><span>What kcoder adds to running Claude Code by itself.</span></li></ul></section>`,
    jsonld: [crumbs([['kcoder', '/'], ['Compare', '/compare/']])],
  });
}

page({
  url: '/404', file: '404.html', listed: false, robots: 'noindex',
  title: 'Page not found on kcoder.app', description: 'That page does not exist on kcoder.app.',
  body: '<section class="hero small"><h1>That page is not here</h1><p class="lead">The link may be old. The home page and the guide are good places to start again.</p><div class="actions"><a class="btn primary" href="/">Home</a><a class="btn" href="/docs/">The guide</a></div></section>',
});

// ---- files that are not pages
write('style.css', css);
for (const w of ['400', '500', '600']) copy(path.join(root, `kcoder/web/vendor/poppins-${w}.woff2`), `fonts/poppins-${w}.woff2`);
copy(path.join(root, 'kcoder/web/vendor/poppins-OFL.txt'), 'fonts/poppins-OFL.txt');
copy(path.join(root, 'kcoder/web/icon.ico'), 'favicon.ico');
for (const f of ['favicon-32.png', 'icon-192.png', 'icon-512.png']) copy(path.join(root, 'kcoder/web', f), f);
for (const f of fs.readdirSync(path.join(src, 'img'))) copy(path.join(src, 'img', f), f === 'og.png' || f === 'apple-touch-icon.png' ? f : `img/${f}`);

write('site.webmanifest', JSON.stringify({
  name: 'kcoder', short_name: 'kcoder', description: 'Run several Claude Code agents at once on your own computer.',
  start_url: '/', display: 'browser', background_color: '#0C0E12', theme_color: '#0C0E12',
  icons: [{ src: '/icon-192.png', sizes: '192x192', type: 'image/png' }, { src: '/icon-512.png', sizes: '512x512', type: 'image/png' }],
}, null, 2) + '\n');
write('robots.txt', `User-agent: *\nAllow: /\n\nSitemap: ${SITE}/sitemap.xml\n`);
write('sitemap.xml', `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${pages.map((p) => `  <url><loc>${SITE}${p.url}</loc><lastmod>${p.lastmod}</lastmod><priority>${p.priority}</priority></url>`).join('\n')}\n</urlset>\n`);
const expires = new Date(Date.now() + 330 * 86400e3).toISOString().slice(0, 10) + 'T00:00:00Z';
write('.well-known/security.txt', `Contact: ${REPO}/security/advisories/new\nContact: mailto:${CONTACT}\nExpires: ${expires}\nPreferred-Languages: en\nCanonical: ${SITE}/.well-known/security.txt\nPolicy: ${SITE}/security\n`);
write('llms.txt', `# kcoder

> kcoder is a free, open source (Apache-2.0) desktop, terminal and phone app for macOS, Windows and Linux that runs several Claude Code coding agents at once on the user's own computer, on their Claude subscription (never an API key), each in its own git worktree. It adds diff review per hunk, checkpoints, secret scanning, an approval step before pushes, scheduled tasks, a background service, and a phone inbox with push notifications through a relay that cannot read the messages.

Install on macOS or Linux: \`curl -fsSL ${SITE}/install.sh | bash\`
Install on Windows: \`irm ${SITE}/install.ps1 | iex\`

## Guide

${order.map((n) => `- [${(read(root, 'docs', n + '.md').match(/^# (.+)$/m) || [, n])[1]}](${SITE}/docs/${n}): ${DOCS[n][1]}`).join('\n')}

## More

- [For your business](${SITE}/business): businesses, a today screen, routines that report, marketing drafts and one inbox of decisions for a one-person software company
- [Run Claude Code in parallel with git worktrees](${SITE}/guides/claude-code-git-worktrees): plain git, the --worktree flag, and kcoder
- [Claude Code from your phone](${SITE}/phone): how the phone page and the relay work
${COMPARE.map(([slug, title]) => `- [${title}](${SITE}/compare/${slug})`).join('\n')}
- [Changelog](${SITE}/changelog)
- [Privacy](${SITE}/privacy): every service the app contacts and what the phone relay stores
- [Security](${SITE}/security)
- [Source code](${REPO})
- Contact: ${CONTACT}
`);
// long cache for files whose names or query strings change with their contents; pages are always checked
write('_headers', `/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: strict-origin-when-cross-origin
  Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
  Permissions-Policy: camera=(), microphone=(), geolocation=(), interest-cohort=()
  Content-Security-Policy: default-src 'self'; media-src 'self'; img-src 'self' https://github.com https://raw.githubusercontent.com data:; style-src 'self'; script-src 'self' 'unsafe-inline'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
/fonts/*
  Cache-Control: public, max-age=31536000, immutable
/img/*
  Cache-Control: public, max-age=604800
/img/demo.mp4
  Cache-Control: public, max-age=86400
/style.css
  Cache-Control: public, max-age=31536000, immutable
/og.png
  Cache-Control: public, max-age=86400
`);

console.log(`built ${pages.length} pages into ${path.relative(root, out)}/ (kcoder ${version})`);
