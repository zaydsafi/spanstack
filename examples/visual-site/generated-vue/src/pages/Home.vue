<!-- spanstack:generated sha256=99553a9ceef40dbc18d1aafc54bb6e6e7138ad6257d5522c50163470918115f4 — edit with care; regeneration refuses to overwrite manual edits without force -->
<script setup lang="ts">
import CtaBanner from "../components/CtaBanner.vue";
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
</script>

<template>
  <section class="ss-section ss-node-n-001">
    <nav class="ss-navbar">
      <a class="ss-brand" href="/">Spanstack</a>
      <ul class="ss-nav-links">
        <li><a href="/">Home</a></li>
        <li><a href="/login">Login</a></li>
        <li><a href="/dashboard">Dashboard</a></li>
      </ul>
    </nav>
    <section class="ss-section ss-node-n-003">
      <div class="ss-container ss-node-n-004">
        <span class="ss-badge">Spanstack Framework</span>
        <h1 class="ss-heading ss-node-n-006">Build Anything. Connect Everything.</h1>
        <p class="ss-text ss-node-n-007">Design pages visually and generate real code for HTML, React, Vue and more.</p>
        <div class="ss-flex ss-node-n-008">
          <a class="ss-button ss-button-primary" href="#features">Get started</a>
          <a class="ss-button ss-button-ghost" href="#pricing">View pricing</a>
        </div>
      </div>
    </section>
    <section class="ss-section ss-node-n-011">
      <div class="ss-container ss-node-n-012">
        <h2 class="ss-heading ss-node-n-013">Features</h2>
        <div class="ss-grid ss-node-n-014">
          <article class="ss-card">
            <h3>Visual editing</h3>
            <p>Compose pages from a component library with themes and tokens.</p>
          </article>
          <article class="ss-card">
            <h3>Real code</h3>
            <p>Generate runnable HTML or framework code you own.</p>
          </article>
          <article class="ss-card">
            <h3>Data binding</h3>
            <p>Bind props and lists to your API endpoints.</p>
          </article>
        </div>
      </div>
    </section>
    <section class="ss-section ss-node-n-018">
      <div class="ss-container ss-node-n-019">
        <h2 class="ss-heading">Pricing</h2>
        <div class="ss-grid ss-node-n-021">
          <article class="ss-card">
            <h3>Starter — $0</h3>
            <ul class="ss-list">
              <li>1 project</li>
              <li>HTML export</li>
            </ul>
            <a class="ss-button ss-button-primary" href="#">Choose Starter</a>
          </article>
          <article class="ss-card">
            <h3>Pro — $12</h3>
            <ul class="ss-list">
              <li>Unlimited projects</li>
              <li>All code targets</li>
              <li>Custom components</li>
            </ul>
            <a class="ss-button ss-button-primary" href="#">Choose Pro</a>
          </article>
          <article class="ss-card">
            <h3>Team — $39</h3>
            <ul class="ss-list">
              <li>Shared library</li>
              <li>Version history</li>
              <li>Priority support</li>
            </ul>
            <a class="ss-button ss-button-primary" href="#">Choose Team</a>
          </article>
        </div>
      </div>
    </section>
    <CtaBanner title="Build Anything. Connect Everything." action="Start now">
      <p class="ss-text">Generate real code from a visual design.</p>
    </CtaBanner>
  </section>
</template>
