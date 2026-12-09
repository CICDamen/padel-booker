# The app owns the Schedule, not a Kubernetes CronJob

The **Schedule** moved out of a Kubernetes CronJob in `homelab-k3s` and into the app itself, stored in SQLite next to the **Booking Preferences**. That makes it editable in the UI, and scheduled and manual **Runs** land in the same history. The cost is that the app must run as exactly one replica with the `Recreate` rollout strategy, because two schedulers would mean two **Runs** and a possible double **Booking**. A scheduled time that passes while the pod is restarting still runs if the app is back within 15 minutes; after that it is recorded as missed.

## Considered Options

- **CronJob calling the API** (the previous setup, with `padel_booker.scheduler --once`): Kubernetes handled timing and retries, but the schedule and request body lived in Git and Secrets, so changing them meant kubectl or a PR, and Run history was only the last 7 Job logs.
- **CronJob reading the schedule from the app**: CronJob schedules can't be changed from inside the cluster without giving the app Kubernetes API credentials. The booker runs with `automountServiceAccountToken: false` and should stay that way.
