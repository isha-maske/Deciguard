/** @type {import('next').NextConfig} */

/**
 * In production, Caddy sits in front and routes `/api/*`, `/auth/*`,
 * `/.well-known/*`, `/skills/*` and `/mcp` to the API, and everything else
 * here. Run the web app on its own — `npm run dev`, or `next start` without
 * the proxy — and those paths have nowhere to go: server components still
 * work, because they call the API directly through `lib/server-api.ts`, but
 * every *browser* fetch 404s against the Next server.
 *
 * The effect is a page that renders perfectly and does nothing. Sign-in does
 * not sign in, the Sign button does nothing, and there is no error worth
 * reading, because a 404 from the wrong server looks like a missing route
 * rather than a missing proxy.
 *
 * These rewrites make a bare `next dev` behave like the full stack. Caddy
 * still handles it in production and never sees them.
 */
const API = process.env.MEM_MCP_API_URL ?? "http://127.0.0.1:8080";

const nextConfig = {
  async rewrites() {
    return [
      { source: "/api/web/:path*", destination: `${API}/api/web/:path*` },
      { source: "/auth/:path*", destination: `${API}/auth/:path*` },
      { source: "/skills/:name", destination: `${API}/skills/:name` },
      { source: "/.well-known/:path*", destination: `${API}/.well-known/:path*` },
    ];
  },
};

export default nextConfig;
