# Local frontend

Install dependencies with `npm.cmd ci` in `frontend`, and install backend dependencies from `requirements-backend.txt`. From the repository root run `powershell -ExecutionPolicy Bypass -File .\start-local.ps1`; open `http://127.0.0.1:4200/`. The script reuses a running backend on port 8765 or starts it locally, then runs the Angular development server. Stop the frontend with Ctrl+C; the backend is a separate local process. The backend uses the existing `.venv-lora` environment and existing provider configuration.

Alternatively, run `npm run start` from the repository root to start the frontend alone; start the backend separately.

Frontend tests: `npm.cmd test`. Production build: `npm.cmd run build`. Read `../specs/frontend.md` and `../specs/frontend-design.md` before changing the application. New video requests can invoke configured providers and generation; acceptance testing must use existing media only. A requested cancellation does not guarantee an external request has stopped.
