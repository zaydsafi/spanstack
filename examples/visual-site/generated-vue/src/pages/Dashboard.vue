<!-- spanstack:generated sha256=15e1e05de0195848ec40c33868c8cc54c95a0c36cc9b391b03b691367caa0de9 — edit with care; regeneration refuses to overwrite manual edits without force -->
<script setup lang="ts">
import { onMounted, ref } from "vue";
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
const bound_n_045_value = ref<any>("");
const bound_n_049_repeat = ref<any>([]);
onMounted(async () => {
  bound_n_045_value.value = jsonPath(await spanstackFetch("/api/stats"), "projects");
  bound_n_049_repeat.value = jsonPath(await spanstackFetch("/api/posts"), "posts");
});
</script>

<template>
  <div class="ss-flex ss-node-n-040">
    <aside class="ss-sidebar">
      <ul class="ss-nav-links">
        <li><a href="/dashboard">Dashboard</a></li>
        <li><a href="/">Home</a></li>
      </ul>
    </aside>
    <section class="ss-section ss-node-n-042">
      <h1 class="ss-heading">Dashboard</h1>
      <div class="ss-grid ss-node-n-044">
        <div class="ss-stat">
          <div class="ss-stat-label">Projects</div>
          <div class="ss-stat-value">{{ bound_n_045_value }}</div>
          <div>from /api/stats</div>
        </div>
        <div class="ss-stat">
          <div class="ss-stat-label">Pages</div>
          <div class="ss-stat-value">48</div>
        </div>
        <div class="ss-stat">
          <div class="ss-stat-label">Exports</div>
          <div class="ss-stat-value">7</div>
        </div>
      </div>
      <h2 class="ss-heading">Latest posts</h2>
      <ul class="ss-list">
        <li v-for="(item, index) in bound_n_049_repeat" :key="index">
          <article class="ss-card">
            <h3>{{ item.title }}</h3>
            <p>{{ item.excerpt }}</p>
          </article>
        </li>
      </ul>
    </section>
  </div>
</template>
