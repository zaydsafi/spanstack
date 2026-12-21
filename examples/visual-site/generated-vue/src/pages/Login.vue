<!-- spanstack:generated sha256=bcdec2c16a40564e14163a2f4e38b78c1d2d3419665b589a86ba07574b0bf67e — edit with care; regeneration refuses to overwrite manual edits without force -->
<script setup lang="ts">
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
  <section class="ss-section ss-node-n-033">
    <div class="ss-container ss-node-n-034">
      <form class="ss-form" @submit.prevent="submitForm($event, &quot;/api/auth/login&quot;, &quot;POST&quot;)">
        <h2 class="ss-heading">Sign in</h2>
        <div class="ss-field">
          <label for="field-email">Email</label>
          <input class="ss-input" id="field-email" name="email" type="email" required />
        </div>
        <div class="ss-field">
          <label for="field-password">Password</label>
          <input class="ss-input" id="field-password" name="password" type="password" required />
        </div>
        <button type="submit" class="ss-button">Sign in</button>
      </form>
    </div>
  </section>
</template>
