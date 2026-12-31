//! Spanstack Studio desktop shell (Tauri 2).
//!
//! Architecture: this shell is a thin native wrapper. All IDE features
//! live in the React/Monaco frontend and the `spanstack studio` backend
//! (the same backend that serves Studio in web mode). On launch the
//! frontend calls `studio_start`, which spawns that backend as a
//! sidecar process on a free loopback port with a generated per-launch
//! token and returns its URL; the frontend then talks to the exact same
//! `/api/*` and `/ws/*` contract as web mode.
//!
//! Least privilege:
//! - The webview is granted no filesystem/dialog/http permissions
//!   (see `capabilities/default.json`); file, git, terminal and debug
//!   access all go through the token-authenticated loopback backend.
//! - The only process this shell ever spawns is the fixed command
//!   `spanstack studio --port <n> --workspace <path> --token <token>`.
//!   No shell string is constructed, so workspace paths cannot inject
//!   extra commands.
//! - The backend binds 127.0.0.1 only and requires the per-launch token
//!   (`?token=` / `X-Studio-Token`) on every request.
//!
//! Desktop bundles are built in CI for Windows/macOS/Linux
//! (.github/workflows/studio-desktop.yml); see apps/studio/README.md.

use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{Manager, State};

#[derive(Clone, Serialize)]
pub struct StudioBackendInfo {
    /// Base URL of the backend, e.g. `http://127.0.0.1:54321`.
    pub url: String,
    pub port: u16,
    /// Per-launch token the frontend sends as `X-Studio-Token`.
    pub token: String,
    pub workspace: String,
}

struct RunningBackend {
    child: Child,
    info: StudioBackendInfo,
}

#[derive(Default)]
pub struct BackendState {
    inner: Mutex<Option<RunningBackend>>,
}

/// Pick a currently-free loopback port. There is an inherent race
/// between releasing the probe socket and the backend binding the port;
/// acceptable for a local dev tool, and a lost race surfaces as the
/// backend failing its health check below.
fn free_loopback_port() -> Result<u16, String> {
    let listener = TcpListener::bind(("127.0.0.1", 0))
        .map_err(|e| format!("could not probe a free loopback port: {e}"))?;
    let port = listener
        .local_addr()
        .map_err(|e| format!("could not read probed port: {e}"))?
        .port();
    drop(listener);
    Ok(port)
}

/// Generate the per-launch backend token (32 hex chars) from the OS
/// CSPRNG on every platform (getrandom: BCryptGenRandom on Windows,
/// getentropy/SecRandomCopyBytes on macOS, getrandom(2) on Linux).
fn generate_token() -> Result<String, String> {
    let mut bytes = [0u8; 16];
    getrandom::fill(&mut bytes)
        .map_err(|e| format!("could not generate a secure backend token: {e}"))?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

/// Wait until the backend accepts TCP connections (or exits / times out).
fn wait_until_listening(child: &mut Child, port: u16) -> Result<(), String> {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        if let Some(status) = child
            .try_wait()
            .map_err(|e| format!("could not poll the Studio backend: {e}"))?
        {
            return Err(format!(
                "`spanstack studio` exited before listening (status: {status}). \
                 Check that the installed spanstack supports `spanstack studio`."
            ));
        }
        if TcpStream::connect_timeout(&addr, Duration::from_millis(200)).is_ok() {
            return Ok(());
        }
        if Instant::now() >= deadline {
            return Err(format!(
                "timed out waiting for `spanstack studio` on 127.0.0.1:{port}"
            ));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

/// One way to launch the backend: program + leading args (before
/// `studio --port ...`).
#[derive(Clone, Debug)]
struct LaunchCandidate {
    program: PathBuf,
    prefix_args: Vec<String>,
    label: String,
}

fn exe_names() -> Vec<&'static str> {
    if cfg!(windows) {
        vec![
            "spanstack.exe",
            "spanstack.cmd",
            "spanstack.bat",
            "spanstack",
        ]
    } else {
        vec!["spanstack"]
    }
}

/// Directories a GUI launch may miss: on Windows the Explorer-launched
/// app inherits a PATH without per-user Python Scripts folders; macOS
/// GUI apps get a minimal PATH too.
fn extra_search_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    let home = std::env::var_os("HOME")
        .or_else(|| std::env::var_os("USERPROFILE"))
        .map(PathBuf::from);
    if let Some(home) = &home {
        dirs.push(home.join(".local").join("bin"));
        dirs.push(home.join(".cargo").join("bin"));
    }
    if cfg!(windows) {
        if let Some(appdata) = std::env::var_os("APPDATA") {
            let py = PathBuf::from(&appdata).join("Python");
            dirs.push(py.join("Scripts"));
            if let Ok(entries) = std::fs::read_dir(&py) {
                for e in entries.flatten() {
                    dirs.push(e.path().join("Scripts")); // Python312\Scripts
                }
            }
            dirs.push(
                PathBuf::from(&appdata)
                    .join("uv")
                    .join("tools")
                    .join("spanstack")
                    .join("Scripts"),
            );
        }
        if let Some(local) = std::env::var_os("LOCALAPPDATA") {
            let programs = PathBuf::from(&local).join("Programs").join("Python");
            if let Ok(entries) = std::fs::read_dir(&programs) {
                for e in entries.flatten() {
                    dirs.push(e.path().join("Scripts"));
                }
            }
            dirs.push(
                PathBuf::from(&local)
                    .join("pipx")
                    .join("venvs")
                    .join("spanstack")
                    .join("Scripts"),
            );
        }
    } else {
        dirs.push(PathBuf::from("/opt/homebrew/bin"));
        dirs.push(PathBuf::from("/usr/local/bin"));
    }
    dirs
}

fn find_in_dirs(dirs: &[PathBuf], names: &[&str]) -> Option<PathBuf> {
    for dir in dirs {
        for name in names {
            let candidate = dir.join(name);
            if candidate.is_file() {
                return Some(candidate);
            }
        }
    }
    None
}

/// Ordered launch candidates: explicit override, console script on
/// PATH / in per-user install dirs, then `python -m spanstack_cli`
/// (works when the framework is pip-installed but its Scripts folder
/// is not on the GUI PATH — the common Windows case).
fn launch_candidates() -> Vec<LaunchCandidate> {
    let mut out = Vec::new();
    if let Some(explicit) = std::env::var_os("SPANSTACK_CLI") {
        out.push(LaunchCandidate {
            program: PathBuf::from(explicit),
            prefix_args: vec![],
            label: "SPANSTACK_CLI".into(),
        });
    }
    let mut dirs: Vec<PathBuf> = std::env::var_os("PATH")
        .map(|p| std::env::split_paths(&p).collect())
        .unwrap_or_default();
    dirs.extend(extra_search_dirs());
    if let Some(found) = find_in_dirs(&dirs, &exe_names()) {
        out.push(LaunchCandidate {
            label: found.display().to_string(),
            program: found,
            prefix_args: vec![],
        });
    }
    let pythons: &[&str] = if cfg!(windows) {
        &["py.exe", "python.exe", "python3.exe"]
    } else {
        &["python3", "python"]
    };
    if let Some(python) = find_in_dirs(&dirs, pythons) {
        out.push(LaunchCandidate {
            label: format!("{} -m spanstack_cli", python.display()),
            program: python,
            prefix_args: vec!["-m".into(), "spanstack_cli".into()],
        });
    }
    out
}

const INSTALL_HINT: &str = "Spanstack CLI was not found. Python alone is not enough: \
install the framework from the Spanstack zip (unzip it, open a terminal in that folder, \
run `py -m pip install -e .` on Windows or `python3 -m pip install -e .` elsewhere), \
check `spanstack --version` works, then restart Spanstack Studio.";

/// Start the Studio backend sidecar (or return the running one).
///
/// Spawns exactly:
///   `spanstack studio --port <free-port> --workspace <path> --token <token>`
/// with the token also in `SPANSTACK_STUDIO_TOKEN`, so the backend can take
/// it from either place. `spanstack` must be on PATH (install the framework
/// CLI first); a missing binary is reported, not hidden.
#[tauri::command]
fn studio_start(
    state: State<'_, BackendState>,
    workspace: Option<String>,
) -> Result<StudioBackendInfo, String> {
    let mut guard = state
        .inner
        .lock()
        .map_err(|_| "backend state lock poisoned".to_string())?;

    // Reuse the running backend unless a different workspace was asked
    // for (folder picker), in which case restart against the new root.
    let requested = workspace
        .as_deref()
        .map(str::trim)
        .filter(|w| !w.is_empty())
        .map(str::to_string);
    if let Some(running) = guard.as_mut() {
        match running.child.try_wait() {
            Ok(None)
                if requested
                    .as_deref()
                    .is_none_or(|w| w == running.info.workspace) =>
            {
                return Ok(running.info.clone())
            }
            Ok(None) => {
                let _ = running.child.kill();
                let _ = running.child.wait();
                *guard = None;
            }
            _ => *guard = None, // exited or unpollable: start fresh below
        }
    }

    let workspace_path: PathBuf = match workspace {
        Some(path) if !path.trim().is_empty() => PathBuf::from(path),
        _ => std::env::current_dir()
            .map_err(|e| format!("could not determine the current directory: {e}"))?,
    };
    if !workspace_path.is_dir() {
        return Err(format!(
            "workspace is not a directory: {}",
            workspace_path.display()
        ));
    }

    let port = free_loopback_port()?;
    let token = generate_token()?;
    let workspace_str = workspace_path.to_string_lossy().into_owned();

    // Try each launch candidate; capture stderr so a backend that
    // exits immediately reports why instead of a generic failure.
    let candidates = launch_candidates();
    if candidates.is_empty() {
        return Err(INSTALL_HINT.to_string());
    }
    let mut failures: Vec<String> = Vec::new();
    let mut started: Option<Child> = None;
    for candidate in &candidates {
        let stderr_file = std::env::temp_dir().join(format!("spanstack-studio-backend-{port}.log"));
        let stderr = std::fs::File::create(&stderr_file)
            .map(Stdio::from)
            .unwrap_or_else(|_| Stdio::null());
        let spawn = Command::new(&candidate.program)
            .args(&candidate.prefix_args)
            .args([
                "studio",
                "--port",
                &port.to_string(),
                "--workspace",
                &workspace_str,
                "--token",
                &token,
                "--no-open",
            ])
            .env("SPANSTACK_STUDIO_TOKEN", &token)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(stderr)
            .spawn();
        match spawn {
            Ok(mut child) => match wait_until_listening(&mut child, port) {
                Ok(()) => {
                    started = Some(child);
                    break;
                }
                Err(error) => {
                    let _ = child.kill();
                    let _ = child.wait();
                    let tail = std::fs::read_to_string(&stderr_file).unwrap_or_default();
                    let tail: String = tail
                        .lines()
                        .rev()
                        .take(3)
                        .collect::<Vec<_>>()
                        .into_iter()
                        .rev()
                        .collect::<Vec<_>>()
                        .join(" ");
                    failures.push(format!(
                        "{}: {error}{}",
                        candidate.label,
                        if tail.trim().is_empty() {
                            String::new()
                        } else {
                            format!(" ({})", tail.trim())
                        }
                    ));
                }
            },
            Err(e) => failures.push(format!("{}: {e}", candidate.label)),
        }
    }
    let child = match started {
        Some(child) => child,
        None => {
            return Err(format!(
                "Could not start the Studio backend. Tried: {}. {INSTALL_HINT}",
                failures.join("; ")
            ))
        }
    };

    let info = StudioBackendInfo {
        url: format!("http://127.0.0.1:{port}"),
        port,
        token,
        workspace: workspace_str,
    };
    *guard = Some(RunningBackend {
        child,
        info: info.clone(),
    });
    Ok(info)
}

/// Stop the backend sidecar if it is running.
#[tauri::command]
fn studio_stop(state: State<'_, BackendState>) -> Result<(), String> {
    let mut guard = state
        .inner
        .lock()
        .map_err(|_| "backend state lock poisoned".to_string())?;
    if let Some(mut running) = guard.take() {
        let _ = running.child.kill();
        let _ = running.child.wait();
    }
    Ok(())
}

/// Current backend info, or `None` if it is not running.
#[tauri::command]
fn studio_status(state: State<'_, BackendState>) -> Result<Option<StudioBackendInfo>, String> {
    let mut guard = state
        .inner
        .lock()
        .map_err(|_| "backend state lock poisoned".to_string())?;
    if let Some(running) = guard.as_mut() {
        if matches!(running.child.try_wait(), Ok(None)) {
            return Ok(Some(running.info.clone()));
        }
        *guard = None;
    }
    Ok(None)
}

/// Native folder picker (desktop only). Returns the chosen workspace
/// path, or None if the user cancelled. The webview only holds the
/// `dialog:allow-open` capability; the path is then passed to
/// `studio_start`, which restarts the backend against the new root.
#[tauri::command]
fn open_workspace(app: tauri::AppHandle) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let picked = app
        .dialog()
        .file()
        .set_title("Open Workspace Folder")
        .blocking_pick_folder();
    Ok(picked.map(|path| path.to_string()))
}

pub fn run() {
    let app = tauri::Builder::default()
        // Registered for the capability-scoped shell grant in
        // capabilities/default.json. The foundation frontend does not
        // execute anything through the plugin: `studio_start` above is
        // the only spawn path.
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(BackendState::default())
        .invoke_handler(tauri::generate_handler![
            studio_start,
            studio_stop,
            studio_status,
            open_workspace
        ])
        .build(tauri::generate_context!())
        .expect("error while building Spanstack Studio");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            // Never leave the backend sidecar behind.
            if let Some(state) = app_handle.try_state::<BackendState>() {
                if let Ok(mut guard) = state.inner.lock() {
                    if let Some(mut running) = guard.take() {
                        let _ = running.child.kill();
                        let _ = running.child.wait();
                    }
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_is_32_hex_chars_and_unique() {
        let a = generate_token().expect("token");
        let b = generate_token().expect("token");
        assert_eq!(a.len(), 32);
        assert!(a.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(a, b);
    }

    #[test]
    fn find_in_dirs_prefers_exe_and_skips_missing() {
        let dir = std::env::temp_dir().join("spanstack-studio-test-find");
        let _ = std::fs::create_dir_all(&dir);
        let exe = dir.join("spanstack.exe");
        std::fs::write(&exe, b"x").unwrap();
        let found = find_in_dirs(
            &[PathBuf::from("/nonexistent-xyz"), dir.clone()],
            &["spanstack.exe", "spanstack"],
        );
        assert_eq!(found, Some(exe.clone()));
        assert!(find_in_dirs(&[dir.clone()], &["nope.exe"]).is_none());
        let _ = std::fs::remove_file(exe);
    }

    #[test]
    fn install_hint_mentions_pip_install() {
        assert!(INSTALL_HINT.contains("pip install -e ."));
    }

    #[test]
    fn free_port_is_nonzero() {
        assert!(free_loopback_port().expect("port") > 0);
    }
}
