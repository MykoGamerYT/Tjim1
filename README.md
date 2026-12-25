# Tjim1 Music AI

Tjim1 is a browser-based instrumental music studio. GitHub Pages serves the interface, while the MusicGen Small model runs on the host PC and generates audio locally.

## Make Tjim1 accessible over the Internet

1. Keep the existing Python environment in `.venv`.
2. Run `start_public.ps1` from PowerShell 7:
   `pwsh -NoProfile -ExecutionPolicy Bypass -File .\start_public.ps1`
3. The script starts the local engine if needed, creates a Cloudflare Quick Tunnel, writes its public address to `api-config.json`, and pushes that configuration to GitHub.
4. Visitors can then open `https://mykogameryt.github.io/Tjim1/` in an ordinary browser. They do not need to install Tjim1, Python, or Cloudflare software.
5. Keep the host PC powered on, connected to the Internet, and keep the tunnel process running. If the PC shuts down or the tunnel stops, remote requests will not reach the engine.

Run `stop_public.ps1` to stop the public tunnel. This closes remote access to the Tjim1 web app; it does not stop the local MusicGen server.

Quick Tunnels use a temporary hostname. The hostname changes when a new tunnel is started, and the launcher updates `api-config.json` automatically. Quick Tunnels are intended for testing and development, not guaranteed production hosting. A stable custom hostname requires a named Cloudflare Tunnel and a domain.

The tunnel forwards requests only to the Tjim1 web application on `127.0.0.1:8765`. It does not publish the Windows desktop or other folders, and no inbound router port needs to be opened.

## Hardware and model

- NVIDIA CUDA build: PyTorch 2.5.1 + CUDA 12.1 (cu121)
- Model: Facebook/Meta MusicGen Small
- Instrumental generation only, with a maximum requested duration of 60 seconds
- The model and generated WAV files stay on the host PC.

## Accounts and local data

User accounts, password hashes, sessions, and track metadata are stored in the local `tjim1_accounts.sqlite3` database. Generated WAV files are stored in `generated/`. Both are intentionally excluded from Git. Back up these local files separately if you need to preserve accounts and tracks.

The public site allows account registration. Anyone with the website address can reach the sign-in and registration page. Review access and account activity before sharing the site widely.

## Troubleshooting

- If the page says the host is offline, check that the host PC is on and the Cloudflare tunnel is running.
- Run `start_public.ps1` again to create a fresh tunnel and update the endpoint configuration.
- `/api/health` reports whether the engine is reachable and which GPU it detects.
