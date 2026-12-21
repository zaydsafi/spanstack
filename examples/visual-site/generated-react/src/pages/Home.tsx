// spanstack:generated sha256=7cecf94a919dc357c5999bc3509695405aaa520953857e4c4b58371750d32ff0 — edit with care; regeneration refuses to overwrite manual edits without force
import CtaBanner from "../components/CtaBanner";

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

export default function HomePage() {
  return (
    <section className="ss-section ss-node-n-001">
      <nav className="ss-navbar">
        <a className="ss-brand" href="/">Spanstack</a>
        <ul className="ss-nav-links">
          <li><a href="/">Home</a></li>
          <li><a href="/login">Login</a></li>
          <li><a href="/dashboard">Dashboard</a></li>
        </ul>
      </nav>
      <section className="ss-section ss-node-n-003">
        <div className="ss-container ss-node-n-004">
          <span className="ss-badge">Spanstack Framework</span>
          <h1 className="ss-heading ss-node-n-006">Build Anything. Connect Everything.</h1>
          <p className="ss-text ss-node-n-007">Design pages visually and generate real code for HTML, React, Vue and more.</p>
          <div className="ss-flex ss-node-n-008">
            <a className="ss-button ss-button-primary" href="#features">Get started</a>
            <a className="ss-button ss-button-ghost" href="#pricing">View pricing</a>
          </div>
        </div>
      </section>
      <section className="ss-section ss-node-n-011">
        <div className="ss-container ss-node-n-012">
          <h2 className="ss-heading ss-node-n-013">Features</h2>
          <div className="ss-grid ss-node-n-014">
            <article className="ss-card">
              <h3>Visual editing</h3>
              <p>Compose pages from a component library with themes and tokens.</p>
            </article>
            <article className="ss-card">
              <h3>Real code</h3>
              <p>Generate runnable HTML or framework code you own.</p>
            </article>
            <article className="ss-card">
              <h3>Data binding</h3>
              <p>Bind props and lists to your API endpoints.</p>
            </article>
          </div>
        </div>
      </section>
      <section className="ss-section ss-node-n-018">
        <div className="ss-container ss-node-n-019">
          <h2 className="ss-heading">Pricing</h2>
          <div className="ss-grid ss-node-n-021">
            <article className="ss-card">
              <h3>Starter — $0</h3>
              <ul className="ss-list">
                <li>1 project</li>
                <li>HTML export</li>
              </ul>
              <a className="ss-button ss-button-primary" href="#">Choose Starter</a>
            </article>
            <article className="ss-card">
              <h3>Pro — $12</h3>
              <ul className="ss-list">
                <li>Unlimited projects</li>
                <li>All code targets</li>
                <li>Custom components</li>
              </ul>
              <a className="ss-button ss-button-primary" href="#">Choose Pro</a>
            </article>
            <article className="ss-card">
              <h3>Team — $39</h3>
              <ul className="ss-list">
                <li>Shared library</li>
                <li>Version history</li>
                <li>Priority support</li>
              </ul>
              <a className="ss-button ss-button-primary" href="#">Choose Team</a>
            </article>
          </div>
        </div>
      </section>
      <CtaBanner title="Build Anything. Connect Everything." action="Start now">
        <p className="ss-text">Generate real code from a visual design.</p>
      </CtaBanner>
    </section>
  );
}
