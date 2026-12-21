<!-- spanstack:generated sha256=57f606c4e77f039648eb03cfc5b43ecd8cf6529544176d9b2537bf6deae42fe2 — edit with care; regeneration refuses to overwrite manual edits without force -->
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
async function submitForm(
    event: { preventDefault(): void; currentTarget: EventTarget | null },
    endpoint: string, method: string): Promise<any> {
  event.preventDefault();
  const form = event.currentTarget as HTMLFormElement;
  const payload = Object.fromEntries(new FormData(form));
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
