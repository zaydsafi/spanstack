<script setup>
import { reactive, ref, watch } from 'vue';
import { mapValidationErrors } from '@spanstack/client';
import { useAuth, useMutation, useSpanstackClient, useQuery } from '@spanstack/vue';

const client = useSpanstackClient();
const { user, isAuthenticated, loading, login, register, logout } = useAuth();

// --- auth form ---
const mode = ref('login');
const credentials = reactive({ name: '', email: '', password: '' });
const fieldErrors = ref({});
const formError = ref('');

async function submitAuth() {
  fieldErrors.value = {};
  formError.value = '';
  try {
    if (mode.value === 'register') await register({ ...credentials });
    else await login({ email: credentials.email, password: credentials.password });
  } catch (error) {
    const mapped = mapValidationErrors(error);
    if (Object.keys(mapped).length) fieldErrors.value = mapped;
    else formError.value = error.message ?? 'Something went wrong';
  }
}

// --- notes ---
const { data, isLoading, error, refetch } = useQuery(['notes'], () => client.get('/api/notes'));
// The query mounts before login; refetch once a session exists.
watch(isAuthenticated, (authed) => { if (authed) refetch().catch(() => {}); });
const draft = reactive({ title: '', body: '' });
const createNote = useMutation({
  mutationFn: (payload) => client.post('/api/notes', payload),
  invalidate: ['notes'],
  onSuccess: () => { draft.title = ''; draft.body = ''; },
});
const deleteNote = useMutation({
  mutationFn: (id) => client.delete(`/api/notes/${id}`),
  invalidate: ['notes'],
});
</script>

<template>
  <header class="topbar">
    <svg class="logo" viewBox="0 0 120 120" role="img" aria-label="Spanstack Connected S logo">
      <rect width="120" height="120" rx="24" fill="#101426" />
      <g fill="none" stroke="#8B5CF6" stroke-width="11" stroke-linecap="round" stroke-linejoin="round">
        <path d="M32 88 V34" /><path d="M32 34 L88 88" /><path d="M88 88 V34" />
      </g>
      <g fill="#06B6D4">
        <circle cx="32" cy="34" r="7" /><circle cx="60" cy="61" r="7" /><circle cx="88" cy="88" r="7" />
      </g>
    </svg>
    <div>
      <h1>Spanstack</h1>
      <p class="tagline">Build Anything. Connect Everything. — Vue fullstack example</p>
    </div>
    <div v-if="isAuthenticated && user" class="session">
      <span>{{ user.name }} ({{ user.email }})</span>
      <button type="button" @click="logout">Log out</button>
    </div>
  </header>

  <main>
    <section v-if="loading && !isAuthenticated" class="card">
      <p class="muted">Restoring session…</p>
    </section>

    <section v-else-if="!isAuthenticated" class="card">
      <h2>{{ mode === 'login' ? 'Log in' : 'Register' }}</h2>
      <form novalidate @submit.prevent="submitAuth">
        <label v-if="mode === 'register'">
          Name
          <input v-model="credentials.name" autocomplete="name" />
          <span v-if="fieldErrors.name" class="field-error">{{ fieldErrors.name }}</span>
        </label>
        <label>
          Email
          <input v-model="credentials.email" type="email" autocomplete="email" />
          <span v-if="fieldErrors.email" class="field-error">{{ fieldErrors.email }}</span>
        </label>
        <label>
          Password
          <input v-model="credentials.password" type="password" autocomplete="current-password" />
          <span v-if="fieldErrors.password" class="field-error">{{ fieldErrors.password }}</span>
        </label>
        <p v-if="formError" class="form-error" role="alert">{{ formError }}</p>
        <button type="submit" class="primary">
          {{ mode === 'login' ? 'Log in' : 'Create account' }}
        </button>
      </form>
      <p class="muted">
        {{ mode === 'login' ? 'No account yet?' : 'Already have an account?' }}
        <button type="button" class="link" @click="mode = mode === 'login' ? 'register' : 'login'">
          {{ mode === 'login' ? 'Register' : 'Log in' }}
        </button>
      </p>
    </section>

    <section v-else class="card">
      <h2>Your notes</h2>
      <p v-if="isLoading" class="muted">Loading notes…</p>
      <p v-else-if="error" class="form-error">{{ error.message }}</p>
      <template v-else>
        <form @submit.prevent="createNote.mutate({ ...draft })">
          <input v-model="draft.title" placeholder="Note title" required />
          <textarea v-model="draft.body" placeholder="Note body (optional)" rows="3" />
          <p v-if="createNote.error.value" class="form-error">{{ createNote.error.value.message }}</p>
          <button type="submit" class="primary" :disabled="createNote.isPending.value">Add note</button>
        </form>
        <ul class="notes">
          <li v-for="note in data?.notes ?? []" :key="note.id">
            <div>
              <strong>{{ note.title }}</strong>
              <p class="note-body">{{ note.body }}</p>
            </div>
            <span class="spacer" />
            <button type="button" class="danger" @click="deleteNote.mutate(note.id)">Delete</button>
          </li>
        </ul>
        <p v-if="(data?.notes ?? []).length === 0" class="muted">
          No notes yet — add your first one above.
        </p>
      </template>
    </section>
  </main>
</template>
