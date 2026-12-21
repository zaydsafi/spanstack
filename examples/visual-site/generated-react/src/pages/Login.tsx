// spanstack:generated sha256=d9367edd7db8eea5431f40eef4829907d2bb33b651178779356be63d5f1f365d — edit with care; regeneration refuses to overwrite manual edits without force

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

export default function LoginPage() {
  return (
    <section className="ss-section ss-node-n-033">
      <div className="ss-container ss-node-n-034">
        <form className="ss-form" onSubmit={(event) => submitForm(event, "/api/auth/login", "POST")}>
          <h2 className="ss-heading">Sign in</h2>
          <div className="ss-field">
            <label htmlFor="field-email">Email</label>
            <input className="ss-input" id="field-email" name="email" type="email" required={true} />
          </div>
          <div className="ss-field">
            <label htmlFor="field-password">Password</label>
            <input className="ss-input" id="field-password" name="password" type="password" required={true} />
          </div>
          <button type="submit" className="ss-button">Sign in</button>
        </form>
      </div>
    </section>
  );
}
