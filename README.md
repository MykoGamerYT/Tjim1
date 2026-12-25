# Tjim1 Music AI

Tjim1 is a GitHub Pages browser studio connected to a local MusicGen Small engine. The model generates instrumental audio on the host PC; GitHub Pages serves only the interface.

## Start the local AI engine

1. Install the NVIDIA driver for your GPU.
2. Keep the existing project virtual environment in .venv.
3. Run start_local.ps1 in PowerShell.
4. Keep that PowerShell window open. It displays the model-loading, CUDA, and generation logs.
5. Open https://mykogameryt.github.io/Tjim1/.

The GitHub Pages interface connects directly to http://127.0.0.1:8765 on the same PC. This avoids temporary Cloudflare Tunnel addresses and does not require changing a URL after a reboot.

## Hardware and model

- NVIDIA CUDA build: PyTorch 2.5.1 + CUDA 12.1 (cu121)
- Model: Facebook/Meta MusicGen Small
- Instrumental generation only, with a maximum requested duration of 60 seconds
- The model and generated WAV files stay on the host PC.

## Accounts and local data

User accounts, password hashes, sessions, and track metadata are stored in the local tjim1_accounts.sqlite3 database. Generated WAV files are stored in generated/. Both are intentionally excluded from Git. Back up these local files separately if you need to preserve accounts and tracks.

## Troubleshooting

- If the page says the host is offline, start start_local.ps1 and refresh the page.
- The host must be running on the same PC as the browser.
- /api/health reports whether the local engine is reachable and which GPU it detects.
