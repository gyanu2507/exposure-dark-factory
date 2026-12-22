# How the three agents work

Lead and Builder each own part of the implementation. Reviewer writes independent probes before reading the implementation. Keeping the test author out of the service code gives the team a second interpretation of the requirements.

## Recreate the setup

1. Use BAND Desktop 0.6.3 with Codex CLI 0.179.0, Git, Docker and a Python environment with the official harness dependencies. Start with a fresh room, empty memory and no unrelated workspace instructions. Keep the challenge checkout read-only.
2. Create a separate working directory with a local Git repository named `result` and a sibling `checks` directory. All seats use this same working directory. Start without a remote. Give each seat a distinct Git author so reviewers can trace each change.
3. Create three Codex seats named Lead, Builder and Reviewer. Use gpt-6.2-astra at high effort for each. Load the corresponding file under `mandates/` as its instructions. Use the standard input/output connection and test authentication before dispatch. The seats need access to local Git, BAND and Docker without interactive prompts. Use an isolated machine with no unrelated credentials when reproducing the run.
4. Confirm the roster. Dispatch the current task to Lead, including the absolute paths of the specification, working directories and Python interpreter, the required output and a stop time. Send no further input during the stage. Only open the next specification after the preceding revision is final.
5. Lead sends the complete task and requirements in numbered parts to the other seats. Each acknowledges receipt and names its scope. After integration, Lead sends the complete brief and exact commit to Reviewer. Reviewer runs one harness check at a time and records independent reproductions outside the repository. A failure goes back to its owner. Only a new review can clear the corrected revision.

## What went wrong during Stage 1

Lead generated a fleet with 300 deployments and 600 advisories. With all 180,000 exposures open, all 50 concurrent summary requests exceeded one second. The median was 2.071 seconds and the slowest took 2.153 seconds.

Lead changed the service to reuse one summary for requests reading the same SQLite revision. The next run had a median of 0.231 seconds and a maximum of 0.235 seconds. The room records both runs. The change is in commit `8eaf43f`. These timings describe one local workload.

Builder's planner compares the risk of keeping each installed version until the next maintenance window with the risk of upgrading now. It accounts for advisories that a candidate would introduce as well as those it would close. This makes the time until the next opportunity matter.

Reviewer tested retries across token changes and a forced container stop. Its first restart check timed out because Docker changed the host port. Reviewer looked up the new port after restart and repeated the check. The service retained the earlier responses, including a refused request.

## A retry that changed an advisory

The public checks passed at `ac06715`. Reviewer then tried to mark a missing advisory as exploited. The server returned 404. After the feed published that advisory, replaying the identical request returned 200 and changed the flag. In a second case the server rejected an invalid release with 422, then accepted a different request that reused the same key.

Reviewer rejected the build. Lead reproduced both failures and committed `34daa73`, which records the first refusal. Reviewer repeated the requests. The first replay returned 404 and the advisory stayed unflagged. The changed request returned 409. Saving only successful writes would have missed both cases.

## One slot for two deployments

After Lead froze Stage 1, the second dispatch introduced the dashboard and four package ecosystems. Lead extended request validation, version ordering and state transfer and built the dashboard. Builder changed the inventory and patch planner. Reviewer checked that the first folder stayed byte-identical and imported a real Stage 1 export. All nine completed requests replayed with the same answers.

For a plain package each deployment costs a slot. In the other ecosystems multiple deployments can share one slot for the same package and target version. In a synthetic fleet, Checkout and Payments both had Heron River 1.9. The planner chose River 2.0 for both in one slot. Risk fell from 49,308 to 1,308 only once scans confirmed the upgrades. The dashboard kept its Heron filter on refresh and showed four open exposures across the whole fleet.

Reviewer checked the first 50 of 116 rows in Chromium, including every displayed cell. An invalid token after a successful login hid the fleet. No dashboard request went to an external host. The independent Stage 2 checks also covered equivalent version spellings, withdrawn releases, inclusive freeze dates and a forced restart.

## Delivery and cost

The first and last agent messages were 29 minutes 29 seconds apart, including the gap between the two stage dispatches. Each dispatch was the only human message for its stage. All three seats ran on the existing subscription. The organizer's usage tool estimates $19.24 at API rates for 418,416 uncached input tokens, 30,659,620 cached input tokens and 90,838 output tokens. Repeating the full specification increases input volume but gives each recipient the same requirements as the sender.

Stage 1 at `34daa739ed` passed its eight published checks. Stage 2 at `048aac9e43` passed all eight earlier checks and twelve more. The Stage 1 Git tree stayed unchanged. The run ended after the dashboard to leave time for independent verification and review.

In a separate local check, the organizer's simulator played three generated 90-day quarters per stage with seeds 47, 103 and 212. Its audits passed across 14,490 Stage 1 requests and 18,021 Stage 2 requests. Two earlier Stage 1 attempts timed out on a release request while two unrelated test jobs ran on the same Mac. The successful runs used the same one-second limit with those jobs paused. These inputs differ from the held quarters. The hidden checks and contest score are unknown.
