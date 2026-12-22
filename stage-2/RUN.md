# Run Exposure stage 2

From the result repository root, run:

```sh
docker build -t exposure-stage-2 ./stage-2 && docker run -d --name exposure-stage-2 -e PORT=8080 -p 127.0.0.1:8080:8080 -v exposure-stage2-data:/data exposure-stage-2
```

`curl http://127.0.0.1:8080/health` returns HTTP 200 when SQLite is ready. Initialize teams, deployments, and caller tokens with `POST /_test/reset`. The test endpoints accept requests without credentials, so the example binds the service to localhost.

`docker restart exposure-stage-2` restarts the same container. Its database and write-ahead log live in the named volume. To move the application state, save the JSON response from `GET /_test/export` and send that document to `POST /_test/import`. Treat saved exports as credentials because they include caller tokens.

Open http://127.0.0.1:8080/dashboard and enter the ops token to read the fleet. The import endpoint also accepts a stage 1 export. It treats every imported package as plain and keeps completed responses for retries.
