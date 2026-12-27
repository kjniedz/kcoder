// kcoder.app: everything is a static file (see build.mjs) except the installers.
//
// `curl -fsSL https://kcoder.app/install.sh | bash` and
// `irm https://kcoder.app/install.ps1 | iex` get the scripts from the repo's main
// branch, so the site never serves an installer older than the code it installs.
// They are kept for five minutes at the edge; if GitHub cannot be reached the
// answer is an error (a shell script that says so), never a stale or partial file.

const RAW = "https://raw.githubusercontent.com/kjniedz/kcoder/main/";
const INSTALLERS = { "/install.sh": "install.sh", "/install": "install.sh", "/install.ps1": "install.ps1" };

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.hostname === "www.kcoder.app" || url.protocol === "http:") { url.hostname = "kcoder.app"; url.protocol = "https:"; return Response.redirect(url.toString(), 301); }
    const file = INSTALLERS[url.pathname];
    if (file && (req.method === "GET" || req.method === "HEAD")) {
      let r = null;
      try { r = await fetch(RAW + file, { cf: { cacheTtl: 300, cacheEverything: true } }); } catch { r = null; }
      if (!r || !r.ok) {
        const say = "kcoder: the installer could not be fetched from GitHub just now. Try again in a minute, or see https://kcoder.app/#install";
        const body = file.endsWith(".ps1") ? `Write-Error '${say}'\n` : `echo '${say}' >&2\nexit 1\n`;
        return new Response(body, { status: 502, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" } });
      }
      return new Response(req.method === "HEAD" ? null : r.body, {
        headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff", "X-Robots-Tag": "noindex" },
      });
    }
    return env.ASSETS.fetch(req);
  },
};
