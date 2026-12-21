import { useState } from 'react';
import { mapValidationErrors } from '@spanstack/client';
import { useAuth, useMutation, useQuery } from '@spanstack/react';

function Logo() {
  return (
    <svg className="logo" viewBox="0 0 120 120" role="img" aria-label="Spanstack Connected S logo">
      <rect width="120" height="120" rx="24" fill="#101426" />
      <g fill="none" stroke="#8B5CF6" strokeWidth="11" strokeLinecap="round" strokeLinejoin="round">
        <path d="M32 88 V34" /><path d="M32 34 L88 88" /><path d="M88 88 V34" />
      </g>
      <g fill="#06B6D4">
        <circle cx="32" cy="34" r="7" /><circle cx="60" cy="61" r="7" /><circle cx="88" cy="88" r="7" />
      </g>
    </svg>
  );
}

function AuthForm() {
  const { login, register } = useAuth();
  const [mode, setMode] = useState('login');
  const [values, setValues] = useState({ name: '', email: '', password: '' });
  const [errors, setErrors] = useState({});
  const [formError, setFormError] = useState('');
  const change = (event) => setValues({ ...values, [event.target.name]: event.target.value });

  async function submit(event) {
    event.preventDefault();
    setErrors({});
    setFormError('');
    try {
      if (mode === 'register') await register(values);
      else await login({ email: values.email, password: values.password });
    } catch (error) {
      const fieldErrors = mapValidationErrors(error);
      if (Object.keys(fieldErrors).length) setErrors(fieldErrors);
      else setFormError(error.message ?? 'Something went wrong');
    }
  }

  return (
    <section className="card">
      <h2>{mode === 'login' ? 'Log in' : 'Register'}</h2>
      <form onSubmit={submit} noValidate>
        {mode === 'register' && (
          <label>Name
            <input name="name" value={values.name} onChange={change} autoComplete="name" />
            {errors.name && <span className="field-error">{errors.name}</span>}
          </label>
        )}
        <label>Email
          <input name="email" type="email" value={values.email} onChange={change} autoComplete="email" />
          {errors.email && <span className="field-error">{errors.email}</span>}
        </label>
        <label>Password
          <input name="password" type="password" value={values.password} onChange={change} autoComplete="current-password" />
          {errors.password && <span className="field-error">{errors.password}</span>}
        </label>
        {formError && <p className="form-error" role="alert">{formError}</p>}
        <button type="submit" className="primary">
          {mode === 'login' ? 'Log in' : 'Create account'}
        </button>
      </form>
      <p className="muted">
        {mode === 'login' ? 'No account yet?' : 'Already have an account?'}{' '}
        <button type="button" className="link" onClick={() => setMode(mode === 'login' ? 'register' : 'login')}>
          {mode === 'login' ? 'Register' : 'Log in'}
        </button>
      </p>
    </section>
  );
}

function Notes({ client }) {
  const { data, isLoading, error } = useQuery(['notes'], () => client.get('/api/notes'));
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const createNote = useMutation({
    mutationFn: (payload) => client.post('/api/notes', payload),
    invalidate: ['notes'],
    onSuccess: () => { setTitle(''); setBody(''); },
  });
  const deleteNote = useMutation({
    mutationFn: (id) => client.delete(`/api/notes/${id}`),
    invalidate: ['notes'],
  });

  if (isLoading) return <section className="card"><p className="muted">Loading notes…</p></section>;
  if (error) return <section className="card"><p className="form-error">{error.message}</p></section>;
  const notes = data?.notes ?? [];
  return (
    <section className="card">
      <h2>Your notes</h2>
      <form onSubmit={(event) => { event.preventDefault(); createNote.mutate({ title, body }); }}>
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Note title" required />
        <textarea value={body} onChange={(e) => setBody(e.target.value)} placeholder="Note body (optional)" rows="3" />
        {createNote.error && <p className="form-error">{createNote.error.message}</p>}
        <button type="submit" className="primary" disabled={createNote.isPending}>Add note</button>
      </form>
      <ul className="notes">
        {notes.map((note) => (
          <li key={note.id}>
            <div>
              <strong>{note.title}</strong>
              <p className="note-body">{note.body}</p>
            </div>
            <span className="spacer" />
            <button type="button" className="danger" onClick={() => deleteNote.mutate(note.id)}>Delete</button>
          </li>
        ))}
      </ul>
      {notes.length === 0 && <p className="muted">No notes yet — add your first one above.</p>}
    </section>
  );
}

export default function App({ client }) {
  const { user, isAuthenticated, loading, logout } = useAuth();
  return (
    <>
      <header className="topbar">
        <Logo />
        <div>
          <h1>Spanstack</h1>
          <p className="tagline">Build Anything. Connect Everything. — React fullstack example</p>
        </div>
        {isAuthenticated && user && (
          <div className="session">
            <span>{user.name} ({user.email})</span>
            <button type="button" onClick={() => logout()}>Log out</button>
          </div>
        )}
      </header>
      <main>
        {loading && !isAuthenticated
          ? <section className="card"><p className="muted">Restoring session…</p></section>
          : isAuthenticated ? <Notes client={client} /> : <AuthForm />}
      </main>
    </>
  );
}
