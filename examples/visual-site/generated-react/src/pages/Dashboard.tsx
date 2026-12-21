// spanstack:generated sha256=967d1af718b1bed4abd84f34f86109bdd9a5c8fd1400dcbe06f64306945bd22e — edit with care; regeneration refuses to overwrite manual edits without force
import { useState, useEffect } from "react";

async function spanstackFetch(endpoint: string, options: RequestInit = {}): Promise<any> {
  const token = typeof localStorage !== "undefined"
    ? localStorage.getItem("spanstack_token") : null;
  const response = await fetch(endpoint, {
    ...options,
    headers: { "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(options.headers || {}) },
  });
  return response.json().catch(() => ({}));
}
function jsonPath(data: any, path: string): any {
  if (!path) return data;
  return path.split(".").reduce((acc: any, key: string) => acc?.[key], data);
}
async function submitForm(
    event: { preventDefault(): void; currentTarget: HTMLFormElement },
    endpoint: string, method: string): Promise<any> {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(event.currentTarget));
  const data = await spanstackFetch(endpoint,
    { method, body: JSON.stringify(payload) });
  if (data && data.token) localStorage.setItem("spanstack_token", data.token);
  return data;
}

export default function DashboardPage() {
  const [bound_n_045_value, setBound_n_045_value] = useState<any>("");
  const [bound_n_049_repeat, setBound_n_049_repeat] = useState<any>([]);
  useEffect(() => {
    spanstackFetch("/api/stats").then((data) => setBound_n_045_value(jsonPath(data, "projects")));
    spanstackFetch("/api/posts").then((data) => setBound_n_049_repeat(jsonPath(data, "posts")));
  }, []);
  return (
    <div className="ss-flex ss-node-n-040">
      <aside className="ss-sidebar">
        <ul className="ss-nav-links">
          <li><a href="/dashboard">Dashboard</a></li>
          <li><a href="/">Home</a></li>
        </ul>
      </aside>
      <section className="ss-section ss-node-n-042">
        <h1 className="ss-heading">Dashboard</h1>
        <div className="ss-grid ss-node-n-044">
          <div className="ss-stat">
            <div className="ss-stat-label">Projects</div>
            <div className="ss-stat-value">{bound_n_045_value}</div>
            <div>from /api/stats</div>
          </div>
          <div className="ss-stat">
            <div className="ss-stat-label">Pages</div>
            <div className="ss-stat-value">48</div>
          </div>
          <div className="ss-stat">
            <div className="ss-stat-label">Exports</div>
            <div className="ss-stat-value">7</div>
          </div>
        </div>
        <h2 className="ss-heading">Latest posts</h2>
        <ul className="ss-list">
          {bound_n_049_repeat.map((item, index) => (
            <li key={index}>
            <article className="ss-card">
              <h3>{item.title}</h3>
              <p>{item.excerpt}</p>
            </article>
            </li>
          )))}
        </ul>
      </section>
    </div>
  );
}
