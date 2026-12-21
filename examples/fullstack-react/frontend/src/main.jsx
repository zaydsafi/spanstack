import React from 'react';
import { createRoot } from 'react-dom/client';
import { createClient, localStorageTokenStore } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';
import { AuthProvider } from '@spanstack/react';
import App from './App.jsx';
import './styles.css';

const client = createClient({
  baseUrl: import.meta.env.VITE_SPANSTACK_API_URL ?? '',
  tokenStore: localStorageTokenStore(),
});
const auth = createAuth(client);

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <AuthProvider auth={auth} client={client}>
      <App client={client} />
    </AuthProvider>
  </React.StrictMode>,
);
