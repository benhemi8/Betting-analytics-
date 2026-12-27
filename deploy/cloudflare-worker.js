// Linework Analytics on lineworka.com (Cloudflare Worker).
// Serves www.lineworka.com from the live PythonAnywhere site and sends lineworka.com to www.
const ORIGIN = "nflapp-benjimeier.pythonanywhere.com";
const SITE = "www.lineworka.com";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    if (url.hostname !== SITE || url.protocol !== "https:") {
      url.hostname = SITE;
      url.protocol = "https:";
      url.port = "";
      return Response.redirect(url.toString(), 301);
    }
    const upstream = new URL(url.pathname + url.search, "https://" + ORIGIN);
    const headers = new Headers(request.headers);
    headers.delete("Host");
    headers.set("X-Forwarded-Host", SITE);
    headers.set("X-Forwarded-Proto", "https");
    // Clicks between pages should count as internal visits on the site's own counter.
    const ref = headers.get("Referer");
    if (ref) {
      try {
        const r = new URL(ref);
        if (r.hostname === SITE || r.hostname === "lineworka.com") {
          r.hostname = ORIGIN;
          headers.set("Referer", r.toString());
        }
      } catch (e) {}
    }
    const resp = await fetch(upstream.toString(), {
      method: request.method,
      headers,
      body: request.method === "GET" || request.method === "HEAD" ? undefined : request.body,
      redirect: "manual",
    });
    const out = new Response(resp.body, resp);
    const loc = out.headers.get("Location");
    if (loc) {
      try {
        const l = new URL(loc, upstream);
        if (l.hostname === ORIGIN) {
          l.hostname = SITE;
          l.protocol = "https:";
          out.headers.set("Location", l.toString());
        }
      } catch (e) {}
    }
    return out;
  },
};
