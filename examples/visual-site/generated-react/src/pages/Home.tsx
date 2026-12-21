// spanstack:generated sha256=6519c91bfd0c52183fef04292b1793524d70719241dbddc171af1a8d9cb2ec03 — edit with care; regeneration refuses to overwrite manual edits without force
import CtaBanner from "../components/CtaBanner";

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
