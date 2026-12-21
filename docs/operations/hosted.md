# Pair a browser with the Windows engine

Use [fully local mode](../../README.md#run-from-source) for sensitive documents. Hosting changes who supplies the software that can read your library. Installation, indexing and model execution still happen on your computer.

1. Install the Python dependencies and local models as in the quick start. Stop the local app before switching modes. Keep Ollama on loopback and use only local models.
2. Run `.\start-hosted.cmd` in PowerShell from the checkout. The launcher uses rag-env and opens [the production origin](https://rag-pdf-rakshak.vercel.app/). Keep the terminal open.
3. Check the address before typing the one-use code. It expires in five minutes. Clicking **Connect** initiates the local request. Permit local network access in the browser. A denial leaves the interface disconnected.
4. Use **Local engine · Disconnect** to revoke the session. Pair again with the new terminal code. Stop the engine with Ctrl+C to invalidate all credentials, including after network failure. A reload clears the browser session. Browsers may cancel the disconnect request during navigation. A hard reload requests a code again without automatically pairing. If the terminal has no new code, select **Show code in terminal** on the pairing page. Enter the code from the local console within five minutes. The browser cannot read it. A successful exchange invalidates the earlier session. Requesting a code alone leaves that session intact.

## Trust and limits

Only the exact production origin can pair. The server checks the Host header, validates preflights and requires a custom header and authorization on requests. It binds to 127.0.0.1 on port 5173. Development origins, research APIs and alternate ports are disabled in paired mode. The single bearer token lives in page memory for up to two hours. Reload or closing a tab loses the token and attempts revocation. Revocation blocks new requests. It cannot recall previously read data or guarantee cancellation of work already running.

The browser requests static assets from Vercel and calls loopback directly. In-memory navigation keeps document identifiers out of hosted routes. The site has no analytics, proxy or hosted inference. Vercel can see normal page request metadata. A compromised deployment, malicious extension or local account could access private data. Pairing grants read and write access, including deletion. The policy limiting network requests is defense in depth. A future deployment could change that policy. Trust only reviewed releases and your own machine. Never publish a pairing code or expose either service to the network.

Tested in Edge on Windows with automated site permission. Browser versions and managed network policies can block HTTPS-to-loopback access. If permission is denied, review the site's local network setting or return to local mode. Never disable browser security. If the engine stops responding, the connection check runs every 30 seconds. For model errors, check Ollama and the selected local model in Settings. Avoid cloud-backed tags. The paired client checks model metadata before sending text or images but still trusts the local Ollama installation.

## Deployment and rollback

Build the reviewed Git revision with Node 24 in `frontend/` using `npm ci` and `npm run build`. Use the Vite preset, output `dist`, and the headers in `frontend/vercel.json`. Deploy only the frontend. No server secrets, environment variables, rewrites or functions are needed. Hosted navigation starts at the root. Preview hosts cannot pair. A fork must replace the exact production origin in both backend/product/pairing.py and frontend/src/product/engine.ts and review the tests before enabling pairing.

After deployment, compare the production assets to the build, check the response policy, confirm zero loopback requests before the first explicit Connect or Show code in terminal action, pair with disposable storage, run the [sample](../../examples/demo/README.md), hard reload, request a replacement code, reconnect, disconnect and verify the old token returns 401. Roll back the static deployment to the previous reviewed build if these checks fail. Stop the paired process and use the ordinary local launcher independently.
