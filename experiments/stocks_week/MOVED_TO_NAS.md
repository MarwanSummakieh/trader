# This experiment moved to the NAS on Wed 9 Dec 2026 (14:25 CET)

The live copy is now on the NAS, in the `t3-trading` container:
`/work/trader/experiments/stocks_week` (on the NAS disk: `/volume1/docker/t3/work/trader/experiments/stocks_week`).

- This folder is a frozen snapshot from the moment of the move. Do not run its CLI or edit it; the account here is stale.
- The every-minute executor is the `t3-ticker` container on the NAS. The Windows task on this PC is disabled (kept only as a way back).
- The scheduled check-ins run in the NAS's own T3 Code server, not on this PC.
- NAS setup files: `/volume1/docker/t3` (Dockerfile, docker-compose.yaml, entrypoint.sh, ticker.sh).
