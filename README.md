# Exposure

Three BAND agents built this service for the Starfield Labs Dark Factory Hackathon. The Exposure service reads a fleet's software inventory and published advisories, then chooses upgrades for the maintenance slots available each day. A plan leaves the inventory unchanged. Only a scan can confirm the fix.

## Run the service

Start with [Stage 2](stage-2/RUN.md) for the dashboard and support for four package ecosystems. [Stage 1](stage-1/RUN.md) contains the earlier API. Run one version at a time because both examples use port 8080. Keep the service on loopback. This competition build has unauthenticated reset and state transfer endpoints, and exports include test tokens. Use synthetic data only.

For a first look at the dashboard, start Stage 2 with a fresh volume. The following example resets the running instance and loads one synthetic deployment. Use it only on a disposable copy.

```sh
base=http://127.0.0.1:8080
curl -fsS "$base/_test/reset" -H 'Content-Type: application/json' -d '{"teams":[{"team_id":"north","token":"north-demo"}],"deployments":[{"deployment_id":"checkout","team_id":"north","criticality":5,"windows":[1,2]}],"feed_token":"feed-demo","scanner_token":"scan-demo","ops_token":"demo"}'
curl -fsS "$base/releases" -H 'Content-Type: application/json' -H 'Authorization: Bearer feed-demo' -H 'Idempotency-Key: release' -d '{"day":0,"ecosystem":"heron","package":"river","version":"1.9"}'
curl -fsS "$base/deployments/checkout/scans" -H 'Content-Type: application/json' -H 'Authorization: Bearer scan-demo' -H 'Idempotency-Key: scan' -d '{"day":0,"packages":[{"ecosystem":"heron","package":"river","version":"1.9"}]}'
curl -fsS "$base/advisories" -H 'Content-Type: application/json' -H 'Authorization: Bearer feed-demo' -H 'Idempotency-Key: advisory' -d '{"day":1,"advisory_id":"ADV-100","ecosystem":"heron","package":"river","ranges":[{"introduced":null,"fixed":"2.0"}],"severity":96,"likelihood":860}'
```

Open [the local dashboard](http://127.0.0.1:8080/dashboard), enter `demo` as the ops token and select **Open dashboard**. Checkout has one open exposure with a fix due on day 8. Selecting `wren` hides that row while keeping the fleet totals. Select `heron` to bring it back.

## Check the work

- [Factory design](FACTORY.md) explains who wrote the code, how the reviewer checked it and what the run cost.
- [Seat instructions](mandates/) contain the three reusable mandates. The task itself went into BAND.
- [Room export](room.json) records the handoffs, commands and replies. Search for the full Git revisions to match them to the history.
- [Usage](usage.json) counts the three Codex sessions. The event harness estimates an equivalent API cost from those counts.

For the organizer's checks, clone the [challenge package](https://github.com/band-ai/starfield-buildathon-2026) alongside this repository under the name `official`. Set this repository's directory name to `result`. Install the [harness requirements](https://github.com/band-ai/starfield-buildathon-2026/blob/main/docs/participant-guide.md#prepare) and start Docker. From the challenge package directory, run the following with that Python environment active.

```sh
python3 -m harness check ../result --track exposure
python3 -m harness run --track exposure --repo ../result --all --mode isolated
```

Read the claim for each folder. The harness deliberately probes the next stage to detect an implementation filed under the wrong stage. The published tests cover only part of the judging suite.
