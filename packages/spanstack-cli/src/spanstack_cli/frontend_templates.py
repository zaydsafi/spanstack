# Frontend project generator templates (Milestone 5).
#
# Hand-written minimal real apps per framework with pinned versions.
# The @spanstack/* SDK packages are not published to npm yet, so they are
# wired as file: dependencies pointing at the framework repository
# (default ../../packages/spanstack-frontend/js/<pkg>, correct when the
# project lives two levels below the repo root, e.g. examples/<name>
# or <project>/frontend; pass --sdk-path otherwise). Generated
# READMEs explain this. Vanilla additionally vendor-copies the SDK
# sources when they can be found, so it runs with zero installs.
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from spanstack_frontend import add_styling, get_adapter

_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]*$")
DEFAULT_SDK_PATH = "../../packages/spanstack-frontend/js"

# Pinned to current stable majors (verified on npm 2026-12-21); bump
# together with a real install+build of every generated template.
PINNED = {
    "react": "19.3.1",
    "react-dom": "19.3.1",
    "vite": "8.4.5",
    "@vitejs/plugin-react": "6.3.1",
    "@vitejs/plugin-vue": "6.1.2",
    "vue": "3.5.48",
    "next": "16.5.3",
    "nuxt": "4.7.1",
    # vue-tsc/@volar require typescript <7 (7.1.2 breaks vue-tsc);
    # 6.0.3 is the newest compatible stable.
    "typescript": "6.0.3",
    "vue-tsc": "3.4.4",
    "@types/react": "19.3.4",
    "@types/react-dom": "19.3.0",
    "@types/node": "26.6.12",
}

# Extra classes so a chosen styling framework is actually exercised by
# the generated markup (Tailwind only emits utilities it sees used).
_STYLING_CLASSES = {
    "tailwind": {
        "shell": "spanstack-shell mx-auto max-w-2xl px-4 py-12",
        "title": "spanstack-title text-4xl font-bold",
        "card": "spanstack-card flex flex-col gap-3 rounded-xl p-5",
        "input": "spanstack-input rounded-lg px-3 py-2",
        "button": "spanstack-button rounded-lg px-4 py-2 font-semibold",
        "error": "spanstack-error text-sm",
    },
    "bootstrap": {
        "shell": "spanstack-shell container py-5",
        "title": "spanstack-title display-6 fw-bold",
        "card": "spanstack-card card d-grid gap-3 p-4",
        "input": "spanstack-input form-control",
        "button": "spanstack-button btn btn-primary",
        "error": "spanstack-error text-danger",
    },
    "none": {
        "shell": "spanstack-shell",
        "title": "spanstack-title",
        "card": "spanstack-card",
        "input": "spanstack-input",
        "button": "spanstack-button",
        "error": "spanstack-error",
    },
}


def _classes(styling: str) -> dict[str, str]:
    return _STYLING_CLASSES.get(styling, _STYLING_CLASSES["none"])


BRAND_CSS = """:root {
  --spanstack-indigo: #6366F1;
  --spanstack-violet: #8B5CF6;
  --spanstack-cyan: #06B6D4;
  --spanstack-ink: #101426;
}
body {
  margin: 0;
  font-family: Inter, system-ui, sans-serif;
  background: var(--spanstack-ink);
  color: #f8fafc;
}
.spanstack-shell { max-width: 640px; margin: 3rem auto; padding: 0 1rem; }
.spanstack-title {
  font-family: 'Space Grotesk', Inter, sans-serif;
  background: linear-gradient(
    90deg, var(--spanstack-indigo), var(--spanstack-violet), var(--spanstack-cyan));
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.spanstack-card {
  background: #141a33;
  border: 1px solid #2b3358;
  border-radius: 12px;
  padding: 1.25rem;
  display: grid;
  gap: 0.75rem;
}
.spanstack-input {
  padding: 0.6rem 0.75rem;
  border-radius: 8px;
  border: 1px solid #2b3358;
  background: #0b0f1f;
  color: #f8fafc;
}
.spanstack-button {
  padding: 0.6rem 1rem;
  border: 0;
  border-radius: 8px;
  color: white;
  background: linear-gradient(90deg, var(--spanstack-indigo), var(--spanstack-violet));
  cursor: pointer;
}
.spanstack-error { color: #f87171; }
"""


def _package_json(
    name: str,
    *,
    scripts: dict[str, str],
    dependencies: dict[str, str],
    dev_dependencies: dict[str, str] | None = None,
) -> str:
    data: dict[str, Any] = {
        "name": name,
        "version": "0.1.0",
        "private": True,
        "type": "module",
        "scripts": scripts,
        "dependencies": dict(sorted(dependencies.items())),
    }
    if dev_dependencies:
        data["devDependencies"] = dict(sorted(dev_dependencies.items()))
    return json.dumps(data, indent=2) + "\n"


def _sdk_deps(sdk_path: str, *packages: str) -> dict[str, str]:
    base = sdk_path.rstrip("/")
    return {f"@spanstack/{pkg}": f"file:{base}/{pkg}" for pkg in packages}


def _readme(name: str, framework: str, styling: str, sdk_path: str, extra: str = "") -> str:
    adapter = get_adapter(framework)
    port = adapter.default_port if adapter else 5173
    return f"""# {name} — Spanstack {framework} frontend

Built with **Spanstack** — *Build Anything. Connect Everything.*
Styling: **{styling}**.

## Run (with the backend)

From the project root (where `spanstack.toml` lives):

```bash
spanstack dev
```

That starts the backend and this frontend together. Or run the
frontend alone:

```bash
npm install
npm run dev   # http://127.0.0.1:{port}
```

## SDK packages

`@spanstack/client` and `@spanstack/auth` are not published to npm yet, so
`package.json` points them at the framework repository with `file:`
dependencies (`{sdk_path}/client`, `{sdk_path}/auth`). If you move
this project, update those paths (or regenerate with `--sdk-path`).
Once published they become plain version dependencies.

## API URL

Copy `.env.example` to `.env` and set the API base URL for your
backend (default `http://127.0.0.1:8000`). The example page logs in
via `@spanstack/auth` and calls the protected `GET /api/posts` endpoint
via `@spanstack/client`.
{extra}"""


def _env_example(framework: str) -> str:
    if framework == "next":
        return "NEXT_PUBLIC_API_URL=http://127.0.0.1:8000\n"
    if framework == "nuxt":
        return (
            "NUXT_PUBLIC_API_URL=http://127.0.0.1:8000\n"
            "NUXT_PUBLIC_SPANSTACK_API_URL=http://127.0.0.1:8000\n"
        )
    if framework == "vanilla":
        return (
            "# Vanilla reads window.SPANSTACK_API_URL (see index.html) "
            "or defaults to same origin.\n"
        )
    return "VITE_API_URL=http://127.0.0.1:8000\n"


def _tsconfig(extra: dict[str, Any] | None = None) -> str:
    data: dict[str, Any] = {
        "compilerOptions": {
            "target": "ES2022",
            "module": "ESNext",
            "moduleResolution": "bundler",
            "strict": True,
            "esModuleInterop": True,
            "skipLibCheck": True,
            "forceConsistentCasingInFileNames": True,
            "isolatedModules": True,
            "noEmit": True,
            "jsx": "react-jsx",
            # @spanstack/* are file: symlinks until published; keep their
            # imports resolving through this app's node_modules.
            "preserveSymlinks": True,
            "types": ["vite/client"],
        },
        "include": ["src", "vite.config.ts"],
    }
    if extra:
        data.update(extra)
    return json.dumps(data, indent=2) + "\n"


# -- React -------------------------------------------------------------------


def _react_files(
    name: str, typescript: bool, sdk_path: str, styling: str = "none"
) -> dict[str, str]:
    ext = "tsx" if typescript else "jsx"
    script_ext = "ts" if typescript else "js"
    deps = {
        "react": PINNED["react"],
        "react-dom": PINNED["react-dom"],
        **_sdk_deps(sdk_path, "client", "auth", "react"),
    }
    dev = {"vite": PINNED["vite"], "@vitejs/plugin-react": PINNED["@vitejs/plugin-react"]}
    if typescript:
        dev.update(
            {
                "typescript": PINNED["typescript"],
                "@types/react": PINNED["@types/react"],
                "@types/react-dom": PINNED["@types/react-dom"],
            }
        )
    files = {
        "package.json": _package_json(
            name,
            scripts={
                "dev": "vite",
                "build": "vite build",
                "preview": "vite preview",
                **({"typecheck": "tsc --noEmit"} if typescript else {}),
            },
            dependencies=deps,
            dev_dependencies=dev,
        ),
        f"vite.config.{script_ext}": (
            "import { defineConfig } from 'vite';\n"
            "import react from '@vitejs/plugin-react';\n\n"
            "export default defineConfig({\n"
            "  plugins: [react()],\n"
            "  // @spanstack/* are file: symlinks until published.\n"
            "  resolve: { preserveSymlinks: true },\n"
            "  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8000' } },\n"
            "});\n"
        ),
        "index.html": (
            '<!doctype html>\n<html lang="en" dir="ltr">\n  <head>\n'
            '    <meta charset="UTF-8" />\n'
            '    <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f"    <title>{name} — Spanstack</title>\n  </head>\n  <body>\n"
            '    <div id="root"></div>\n'
            f'    <script type="module" src="/src/main.{ext}"></script>\n'
            "  </body>\n</html>\n"
        ),
        f"src/spanstack.{script_ext}": (
            "import { createClient, localStorageTokenStore } from '@spanstack/client';\n"
            "import { createAuth } from '@spanstack/auth';\n\n"
            "export const client = createClient({\n"
            "  baseUrl: import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000',\n"
            "  tokenStore: localStorageTokenStore(),\n"
            "});\n"
            "export const auth = createAuth(client);\n"
        ),
        f"src/main.{ext}": (
            "import React from 'react';\n"
            "import { createRoot } from 'react-dom/client';\n"
            "import { AuthProvider } from '@spanstack/react';\n"
            "import App from './App';\n"
            "import { auth, client } from './spanstack';\n"
            "import './index.css';\n\n"
            "createRoot(document.getElementById('root')"
            + ("!" if typescript else "")
            + ").render(\n"
            "  <React.StrictMode>\n"
            "    <AuthProvider auth={auth} client={client}>\n"
            "      <App />\n"
            "    </AuthProvider>\n"
            "  </React.StrictMode>,\n"
            ");\n"
        ),
        f"src/App.{ext}": _react_app(typescript, styling),
        "src/index.css": BRAND_CSS,
        "src/vite-env.d.ts": '/// <reference types="vite/client" />\n' if typescript else "",
    }
    if typescript:
        files["tsconfig.json"] = _tsconfig()
    return {k: v for k, v in files.items() if v}


def _react_app(typescript: bool, styling: str = "none") -> str:
    cls = _classes(styling)
    post_type = "\ninterface Post { id: number; title: string }\n" if typescript else ""
    posts_state = "useState<Post[]>([])" if typescript else "useState([])"
    return f"""import {{ useState }} from 'react';
import {{ useAuth }} from '@spanstack/react';
import {{ client }} from './spanstack';
{post_type}
export default function App() {{
  const {{ user, isAuthenticated, login, logout }} = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [posts, setPosts] = {posts_state};
  const [error, setError] = useState('');

  async function onLogin(event{": React.FormEvent" if typescript else ""}) {{
    event.preventDefault();
    setError('');
    try {{
      await login({{ email, password }});
      const data = await client.get{"<{ posts?: Post[] }>" if typescript else ""}('/api/posts');
      setPosts(data.posts ?? {"[]" if typescript else "data"});
    }} catch (err) {{
      setError(err instanceof Error ? err.message : 'Login failed');
    }}
  }}

  return (
    <main className="{cls["shell"]}">
      <h1 className="{cls["title"]}">Spanstack</h1>
      <p>Build Anything. Connect Everything.</p>
      {{isAuthenticated ? (
        <section className="{cls["card"]}">
          <p>Signed in as {{user?.email}}</p>
          <ul>{{posts.map((post) => <li key={{post.id}}>{{post.title}}</li>)}}</ul>
          <button className="{cls["button"]}" onClick={{() => logout()}}>Log out</button>
        </section>
      ) : (
        <form className="{cls["card"]}" onSubmit={{onLogin}}>
          <input className="{cls["input"]}" type="email" placeholder="Email"
            value={{email}} onChange={{(e) => setEmail(e.target.value)}} required />
          <input className="{cls["input"]}" type="password" placeholder="Password"
            value={{password}} onChange={{(e) => setPassword(e.target.value)}} required />
          {{error && <p className="{cls["error"]}">{{error}}</p>}}
          <button className="{cls["button"]}" type="submit">Log in</button>
        </form>
      )}}
    </main>
  );
}}
"""


# -- Vue ---------------------------------------------------------------------


def _vue_files(name: str, typescript: bool, sdk_path: str, styling: str = "none") -> dict[str, str]:
    cls = _classes(styling)
    script_ext = "ts" if typescript else "js"
    lang = ' lang="ts"' if typescript else ""
    deps = {"vue": PINNED["vue"], **_sdk_deps(sdk_path, "client", "auth", "vue")}
    dev = {"vite": PINNED["vite"], "@vitejs/plugin-vue": PINNED["@vitejs/plugin-vue"]}
    if typescript:
        dev["typescript"] = PINNED["typescript"]
        dev["vue-tsc"] = PINNED["vue-tsc"]
    files = {
        "package.json": _package_json(
            name,
            scripts={
                "dev": "vite",
                "build": "vite build",
                "preview": "vite preview",
                **({"typecheck": "vue-tsc --noEmit"} if typescript else {}),
            },
            dependencies=deps,
            dev_dependencies=dev,
        ),
        f"vite.config.{script_ext}": (
            "import { defineConfig } from 'vite';\n"
            "import vue from '@vitejs/plugin-vue';\n\n"
            "export default defineConfig({\n"
            "  plugins: [vue()],\n"
            "  // @spanstack/* are file: symlinks until published.\n"
            "  resolve: { preserveSymlinks: true },\n"
            "  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8000' } },\n"
            "});\n"
        ),
        "index.html": (
            '<!doctype html>\n<html lang="en" dir="ltr">\n  <head>\n'
            '    <meta charset="UTF-8" />\n'
            '    <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f"    <title>{name} — Spanstack</title>\n  </head>\n  <body>\n"
            '    <div id="app"></div>\n'
            f'    <script type="module" src="/src/main.{script_ext}"></script>\n'
            "  </body>\n</html>\n"
        ),
        f"src/spanstack.{script_ext}": (
            "import { createClient, localStorageTokenStore } from '@spanstack/client';\n"
            "import { createAuth } from '@spanstack/auth';\n\n"
            "export const client = createClient({\n"
            "  baseUrl: import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000',\n"
            "  tokenStore: localStorageTokenStore(),\n"
            "});\n"
            "export const auth = createAuth(client);\n"
        ),
        f"src/main.{script_ext}": (
            "import { createApp } from 'vue';\n"
            "import { SpanstackVue } from '@spanstack/vue';\n"
            "import App from './App.vue';\n"
            "import { auth, client } from './spanstack';\n"
            "import './index.css';\n\n"
            "createApp(App).use(SpanstackVue, { auth, client }).mount('#app');\n"
        ),
        "src/App.vue": f"""<script setup{lang}>
import {{ ref }} from 'vue';
import {{ useAuth, useSpanstackClient }} from '@spanstack/vue';
{"interface Post { id: number; title: string }" if typescript else ""}

const {{ user, isAuthenticated, login, logout }} = useAuth();
const client = useSpanstackClient();
const email = ref('');
const password = ref('');
const posts = ref{"<Post[]>" if typescript else ""}([]);
const error = ref('');

async function onLogin() {{
  error.value = '';
  try {{
    await login({{ email: email.value, password: password.value }});
    const data = await client.get{"<{ posts?: Post[] }>" if typescript else ""}('/api/posts');
    posts.value = data.posts ?? {"[]" if typescript else "data"};
  }} catch (err) {{
    error.value = err instanceof Error ? err.message : 'Login failed';
  }}
}}
</script>

<template>
  <main class="{cls["shell"]}">
    <h1 class="{cls["title"]}">Spanstack</h1>
    <p>Build Anything. Connect Everything.</p>
    <section v-if="isAuthenticated" class="{cls["card"]}">
      <p>Signed in as {{{{ user?.email }}}}</p>
      <ul><li v-for="post in posts" :key="post.id">{{{{ post.title }}}}</li></ul>
      <button class="{cls["button"]}" @click="logout">Log out</button>
    </section>
    <form v-else class="{cls["card"]}" @submit.prevent="onLogin">
      <input v-model="email" class="{cls["input"]}" type="email" placeholder="Email" required />
      <input v-model="password" class="{cls["input"]}" type="password"
        placeholder="Password" required />
      <p v-if="error" class="{cls["error"]}">{{{{ error }}}}</p>
      <button class="{cls["button"]}" type="submit">Log in</button>
    </form>
  </main>
</template>
""",
        "src/index.css": BRAND_CSS,
    }
    if typescript:
        files["tsconfig.json"] = _tsconfig()
        files["src/vite-env.d.ts"] = '/// <reference types="vite/client" />\n'
    return files


# -- Next.js -----------------------------------------------------------------


def _next_files(
    name: str, typescript: bool, sdk_path: str, styling: str = "none"
) -> dict[str, str]:
    ext = "tsx" if typescript else "jsx"
    script_ext = "ts" if typescript else "js"
    deps = {
        "next": PINNED["next"],
        "react": PINNED["react"],
        "react-dom": PINNED["react-dom"],
        **_sdk_deps(sdk_path, "client", "auth", "next"),
    }
    dev = {}
    if typescript:
        dev = {
            "typescript": PINNED["typescript"],
            "@types/react": PINNED["@types/react"],
            "@types/react-dom": PINNED["@types/react-dom"],
            "@types/node": PINNED["@types/node"],
        }
    files = {
        "package.json": _package_json(
            name,
            scripts={
                "dev": "next dev",
                "build": "next build",
                "start": "next start",
                **({"typecheck": "tsc --noEmit"} if typescript else {}),
            },
            dependencies=deps,
            dev_dependencies=dev or None,
        ),
        "next.config.mjs": (
            "import path from 'node:path';\n"
            "import { fileURLToPath } from 'node:url';\n\n"
            "// @spanstack/* are file: symlinks into the framework repo until\n"
            "// published; Turbopack must resolve outside this app directory,\n"
            "// so its root is the common ancestor of the app and the SDK.\n"
            "const appDir = path.dirname(fileURLToPath(import.meta.url));\n"
            f"const sdkDir = path.resolve(appDir, {sdk_path!r});\n"
            "const rootParts = [];\n"
            "const sdkParts = sdkDir.split(path.sep);\n"
            "for (const [index, part] of appDir.split(path.sep).entries()) {\n"
            "  if (sdkParts[index] !== part) break;\n"
            "  rootParts.push(part);\n"
            "}\n"
            "const turbopackRoot = rootParts.join(path.sep) || path.sep;\n\n"
            "/** @type {import('next').NextConfig} */\n"
            "const nextConfig = {\n"
            "  turbopack: { root: turbopackRoot },\n"
            "  transpilePackages: ['@spanstack/client', '@spanstack/auth', '@spanstack/next'],\n"
            "  async rewrites() {\n"
            "    return [{ source: '/api/:path*', "
            "destination: 'http://127.0.0.1:8000/api/:path*' }];\n"
            "  },\n"
            "};\n\nexport default nextConfig;\n"
        ),
        f"lib/spanstack.{script_ext}": (
            "import { createClient, localStorageTokenStore } from '@spanstack/client';\n"
            "import { createAuth } from '@spanstack/auth';\n"
            "// @spanstack/next also provides createBrowserClient/createServerClient\n"
            "// and route-guard middleware helpers for server components.\n\n"
            "export const client = createClient({\n"
            "  baseUrl: process.env.NEXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8000',\n"
            "  tokenStore: localStorageTokenStore(),\n"
            "});\n"
            "export const auth = createAuth(client);\n"
        ),
        f"app/layout.{ext}": (
            "import './globals.css';\n\n"
            + ("import type { ReactNode } from 'react';\n\n" if typescript else "")
            + f"export const metadata = {{ title: '{name} — Spanstack' }};\n\n"
            + "export default function RootLayout({ children }"
            + (": { children: ReactNode }" if typescript else "")
            + ") {\n"
            "  return (\n"
            '    <html lang="en" dir="ltr">\n'
            "      <body>{children}</body>\n"
            "    </html>\n"
            "  );\n"
            "}\n"
        ),
        f"app/page.{ext}": _react_app(typescript, styling)
        .replace(
            "import { useAuth } from '@spanstack/react';\nimport { client } from './spanstack';",
            "import { useEffect, useState as useAuthState } from 'react';\n"
            "import { auth, client } from '../lib/spanstack';",
        )
        .replace(
            "  const { user, isAuthenticated, login, logout } = useAuth();",
            "  const [authState, setAuthState] = useAuthState(auth.getState());\n"
            "  useEffect(() => auth.subscribe(setAuthState), []);\n"
            "  const { user, isAuthenticated } = authState;\n"
            "  const login = auth.login.bind(auth);\n"
            "  const logout = auth.logout.bind(auth);",
        ),
        "app/globals.css": BRAND_CSS,
    }
    files[f"app/page.{ext}"] = "'use client';\n\n" + files[f"app/page.{ext}"]
    if typescript:
        # So `npm run typecheck` works before the first build/dev run;
        # Next regenerates/extends this file itself afterwards.
        files["next-env.d.ts"] = (
            '/// <reference types="next" />\n/// <reference types="next/image-types/global" />\n'
        )
        files["tsconfig.json"] = (
            json.dumps(
                {
                    "compilerOptions": {
                        "target": "ES2022",
                        "lib": ["dom", "dom.iterable", "esnext"],
                        "allowJs": True,
                        "skipLibCheck": True,
                        "strict": True,
                        "noEmit": True,
                        "esModuleInterop": True,
                        "module": "esnext",
                        "moduleResolution": "bundler",
                        "resolveJsonModule": True,
                        "isolatedModules": True,
                        "jsx": "react-jsx",
                        "preserveSymlinks": True,
                        "incremental": True,
                        "plugins": [{"name": "next"}],
                        "paths": {"@/*": ["./*"]},
                    },
                    "include": [
                        "next-env.d.ts",
                        "**/*.ts",
                        "**/*.tsx",
                        ".next/types/**/*.ts",
                        ".next/dev/types/**/*.ts",
                    ],
                    "exclude": ["node_modules"],
                },
                indent=2,
            )
            + "\n"
        )
    return files


# -- Nuxt --------------------------------------------------------------------


def _nuxt_files(
    name: str, typescript: bool, sdk_path: str, styling: str = "none"
) -> dict[str, str]:
    cls = _classes(styling)
    auth_line = (
        'const auth = $spanstackAuth as import("@spanstack/auth").SpanstackAuth;'
        if typescript
        else "const auth = $spanstackAuth;"
    )
    client_line = (
        'const client = $spanstackClient as import("@spanstack/client").SpanstackClient;'
        if typescript
        else "const client = $spanstackClient;"
    )
    script_ext = "ts" if typescript else "js"
    lang = ' lang="ts"' if typescript else ""
    deps = {
        "nuxt": PINNED["nuxt"],
        "vue": PINNED["vue"],
        **_sdk_deps(sdk_path, "client", "auth", "nuxt"),
    }
    dev = (
        {
            "typescript": PINNED["typescript"],
            "vue-tsc": PINNED["vue-tsc"],
            "@types/node": PINNED["@types/node"],
        }
        if typescript
        else None
    )
    return {
        "package.json": _package_json(
            name,
            scripts={
                "dev": "nuxt dev",
                "build": "nuxt build",
                "generate": "nuxt generate",
                "preview": "nuxt preview",
                "postinstall": "nuxt prepare",
                **({"typecheck": "nuxt typecheck"} if typescript else {}),
            },
            dependencies=deps,
            dev_dependencies=dev,
        ),
        f"nuxt.config.{script_ext}": (
            "export default defineNuxtConfig({\n"
            "  compatibilityDate: '2025-07-15',\n"
            + (
                "  // @spanstack/* are file: symlinks until published.\n"
                "  typescript: { tsConfig: { compilerOptions: { preserveSymlinks: true } } },\n"
                "  vite: { resolve: { preserveSymlinks: true } },\n"
                if typescript
                else "  vite: { resolve: { preserveSymlinks: true } },\n"
            )
            + "  css: ['~/assets/css/main.css'],\n"
            "  runtimeConfig: {\n"
            "    public: {\n"
            "      apiUrl: process.env.NUXT_PUBLIC_API_URL ?? 'http://127.0.0.1:8000',\n"
            "      spanstackApiUrl:\n"
            "        process.env.NUXT_PUBLIC_SPANSTACK_API_URL ??\n"
            "        process.env.NUXT_PUBLIC_API_URL ??\n"
            "        'http://127.0.0.1:8000',\n"
            "    },\n"
            "  },\n"
            "});\n"
        ),
        f"app/plugins/spanstack.{script_ext}": (
            "import { createClient, localStorageTokenStore } from '@spanstack/client';\n"
            "import { createAuth } from '@spanstack/auth';\n\n"
            "export default defineNuxtPlugin(() => {\n"
            "  const config = useRuntimeConfig();\n"
            "  const client = createClient({\n"
            "    baseUrl: config.public.apiUrl,\n"
            "    tokenStore: localStorageTokenStore(),\n"
            "  });\n"
            "  const auth = createAuth(client);\n"
            "  return { provide: { spanstackClient: client, spanstackAuth: auth } };\n"
            "});\n"
        ),
        "app/app.vue": f"""<script setup{lang}>
import {{ ref }} from 'vue';

const {{ $spanstackAuth, $spanstackClient }} = useNuxtApp();
{auth_line}
{client_line}
const user = ref{"<{ email: string } | null>" if typescript else ""}(null);
const email = ref('');
const password = ref('');
const posts = ref{"<Post[]>" if typescript else ""}([]);
{"interface Post { id: number; title: string }" if typescript else ""}
const error = ref('');
auth.subscribe((state) => {{ user.value = state.user; }});

async function onLogin() {{
  error.value = '';
  try {{
    await auth.login({{ email: email.value, password: password.value }});
    const data = await client.get{"<{ posts?: Post[] }>" if typescript else ""}('/api/posts');
    posts.value = data.posts ?? {"[]" if typescript else "data"};
  }} catch (err) {{
    error.value = err instanceof Error ? err.message : 'Login failed';
  }}
}}
</script>

<template>
  <main class="{cls["shell"]}">
    <h1 class="{cls["title"]}">Spanstack</h1>
    <p>Build Anything. Connect Everything.</p>
    <section v-if="user" class="{cls["card"]}">
      <p>Signed in as {{{{ user.email }}}}</p>
      <ul><li v-for="post in posts" :key="post.id">{{{{ post.title }}}}</li></ul>
      <button class="{cls["button"]}" @click="auth.logout()">Log out</button>
    </section>
    <form v-else class="{cls["card"]}" @submit.prevent="onLogin">
      <input v-model="email" class="{cls["input"]}" type="email" placeholder="Email" required />
      <input v-model="password" class="{cls["input"]}" type="password"
        placeholder="Password" required />
      <p v-if="error" class="{cls["error"]}">{{{{ error }}}}</p>
      <button class="{cls["button"]}" type="submit">Log in</button>
    </form>
  </main>
</template>
""",
        "app/assets/css/main.css": BRAND_CSS,
        **(
            {
                # Nuxt generates the real configs in .nuxt/ (postinstall);
                # this root file references them for `nuxt typecheck`.
                "tsconfig.json": json.dumps(
                    {
                        "files": [],
                        "references": [
                            {"path": "./.nuxt/tsconfig.app.json"},
                            {"path": "./.nuxt/tsconfig.server.json"},
                            {"path": "./.nuxt/tsconfig.shared.json"},
                            {"path": "./.nuxt/tsconfig.node.json"},
                        ],
                    },
                    indent=2,
                )
                + "\n"
            }
            if typescript
            else {}
        ),
    }


# -- Vanilla -----------------------------------------------------------------


def _find_sdk_js_dir() -> Path | None:
    """Locate packages/spanstack-frontend/js from this file or the cwd."""
    candidates: list[Path] = []
    here = Path(__file__).resolve()
    candidates.extend(parent / "packages" / "spanstack-frontend" / "js" for parent in here.parents)
    candidates.extend(
        parent / "packages" / "spanstack-frontend" / "js"
        for parent in (Path.cwd().resolve(), *Path.cwd().resolve().parents)
    )
    for candidate in candidates:
        if (candidate / "client" / "src" / "index.js").is_file():
            return candidate
    return None


def _vanilla_files(name: str, sdk_path: str, vendor: bool, styling: str = "none") -> dict[str, str]:
    cls = _classes(styling)
    if vendor:
        imports = {
            "@spanstack/client": "./vendor/spanstack-client/src/index.js",
            "@spanstack/auth": "./vendor/spanstack-auth/src/index.js",
        }
    else:
        base = sdk_path.rstrip("/")
        imports = {
            "@spanstack/client": f"{base}/client/src/index.js",
            "@spanstack/auth": f"{base}/auth/src/index.js",
        }
    importmap = json.dumps({"imports": imports}, indent=2)
    return {
        "package.json": _package_json(
            name,
            scripts={
                "dev": "echo 'Run spanstack dev from the project root'",
            },
            dependencies=_sdk_deps(sdk_path, "client", "auth"),
        ),
        "index.html": f"""<!doctype html>
<html lang="en" dir="ltr">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>{name} — Spanstack</title>
    <link rel="stylesheet" href="./src/style.css" />
    <script type="importmap">
{importmap}
    </script>
  </head>
  <body>
    <main class="{cls["shell"]}">
      <h1 class="{cls["title"]}">Spanstack</h1>
      <p id="tagline">Build Anything. Connect Everything.</p>
      <label>Language
        <select id="locale-switcher">
          <option value="en" selected>English</option>
          <option value="es">Español</option>
          <option value="ar">العربية</option>
          <option value="fa">فارسی</option>
        </select>
      </label>
      <script>
        const taglines = {{
          en: 'Build Anything. Connect Everything.',
          es: 'Construye cualquier cosa. Conecta todo.',
          ar: 'ابنِ أي شيء. صِل كل شيء.',
          fa: 'هر چیزی بسازید. همه چیز را متصل کنید.',
        }};
        document.querySelector('#locale-switcher').addEventListener('change', (e) => {{
          const locale = e.target.value;
          document.documentElement.lang = locale;
          document.documentElement.dir = ['ar','fa'].includes(locale) ? 'rtl' : 'ltr';
          document.querySelector('#tagline').textContent = taglines[locale];
        }});
      </script>
      <section id="signed-in" class="{cls["card"]}" hidden>
        <p>Signed in as <span id="user-email"></span></p>
        <ul id="posts"></ul>
        <button id="logout" class="{cls["button"]}" type="button">Log out</button>
      </section>
      <form id="login-form" class="{cls["card"]}">
        <input id="email" class="{cls["input"]}" type="email" placeholder="Email" required />
        <input id="password" class="{cls["input"]}" type="password"
               placeholder="Password" required />
        <p id="error" class="{cls["error"]}" hidden></p>
        <button class="{cls["button"]}" type="submit">Log in</button>
      </form>
    </main>
    <script type="module" src="./src/main.js"></script>
  </body>
</html>
""",
        "src/main.js": """import { createClient, localStorageTokenStore } from '@spanstack/client';
import { createAuth } from '@spanstack/auth';

const client = createClient({
  baseUrl: window.SPANSTACK_API_URL ?? 'http://127.0.0.1:8000',
  tokenStore: localStorageTokenStore(),
});
const auth = createAuth(client);

const form = document.querySelector('#login-form');
const signedIn = document.querySelector('#signed-in');
const errorBox = document.querySelector('#error');

auth.subscribe((state) => {
  form.hidden = state.isAuthenticated;
  signedIn.hidden = !state.isAuthenticated;
  if (state.user) document.querySelector('#user-email').textContent = state.user.email;
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  errorBox.hidden = true;
  try {
    await auth.login({
      email: document.querySelector('#email').value,
      password: document.querySelector('#password').value,
    });
    const data = await client.get('/api/posts');
    const posts = data.posts ?? data;
    document.querySelector('#posts').innerHTML =
      posts.map((post) => `<li>${post.title}</li>`).join('');
  } catch (err) {
    errorBox.textContent = err instanceof Error ? err.message : 'Login failed';
    errorBox.hidden = false;
  }
});

document.querySelector('#logout').addEventListener('click', () => auth.logout());
auth.init();
""",
        "src/style.css": BRAND_CSS,
    }


_BUILDERS = {
    "react": _react_files,
    "vue": _vue_files,
    "next": _next_files,
    "nuxt": _nuxt_files,
}


def write_frontend(
    root: Path,
    name: str,
    *,
    framework: str = "react",
    styling: str = "none",
    typescript: bool = True,
    sdk_path: str = DEFAULT_SDK_PATH,
) -> Path:
    """Write a frontend app into ``root`` (must not be non-empty)."""
    adapter = get_adapter(framework)
    if adapter is None or adapter.name not in ("react", "next", "vue", "nuxt", "vanilla"):
        raise ValueError(
            f"Unsupported frontend framework {framework!r}; "
            "generator supports react, next, vue, nuxt, vanilla"
        )
    framework = adapter.name
    if styling not in ("tailwind", "bootstrap", "none"):
        raise ValueError(f"Unsupported styling {styling!r}; use tailwind, bootstrap, or none")
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"Directory {root} already exists and is not empty.")
    vendor = False
    sdk_dir = _find_sdk_js_dir() if framework == "vanilla" else None
    if framework == "vanilla":
        vendor = sdk_dir is not None
        files = _vanilla_files(name, sdk_path, vendor, styling)
    else:
        files = _BUILDERS[framework](name, typescript, sdk_path, styling)
    files[".env.example"] = _env_example(framework)
    files[".gitignore"] = "node_modules/\ndist/\n.next/\n.nuxt/\n.output/\n.env\n"
    extra = ""
    if framework == "vanilla":
        extra = (
            "\nVanilla runs with zero installs: the SDK sources are "
            "vendor-copied into `vendor/` and wired through an import map"
            if vendor
            else "\nVanilla import map points at the SDK in the framework "
            "repository (not found at generation time, so nothing was "
            "vendor-copied); adjust the import map in index.html if needed."
        ) + ". `spanstack dev` serves this directory from the backend.\n"
        if styling == "tailwind":
            extra += (
                "\nNote: the Tailwind v4 CSS import is in src/style.css but "
                "vanilla has no build step, so it is not compiled; run the "
                "Tailwind CLI or switch to a Vite framework for utilities.\n"
            )
    files["README.md"] = _readme(name, framework, styling, sdk_path, extra)
    for relative, content in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if vendor and sdk_dir is not None:
        for package in ("client", "auth"):
            shutil.copytree(
                sdk_dir / package / "src",
                root / "vendor" / f"spanstack-{package}" / "src",
            )
    if styling != "none":
        add_styling(root, styling)
    return root


def create_frontend(
    name: str,
    destination: Path | None = None,
    *,
    framework: str = "react",
    styling: str = "none",
    typescript: bool = True,
    sdk_path: str = DEFAULT_SDK_PATH,
) -> Path:
    if not _NAME_RE.match(name):
        raise ValueError(
            f"Invalid project name {name!r}: letters, digits, '-', '_' only; "
            "must start with a letter."
        )
    root = (destination or Path.cwd()) / name
    return write_frontend(
        root,
        name,
        framework=framework,
        styling=styling,
        typescript=typescript,
        sdk_path=sdk_path,
    )
