# Setting up CI for free

This repository's CI runs only on a **self-hosted runner**: a small GitHub
Actions agent that you install on your own computer. It costs nothing, because
the jobs run on your machine and use no GitHub Actions minutes. No job may ever
run on a GitHub-hosted runner.

## Why self-hosted

- The repository is private. On private repositories, GitHub-hosted runners
  (`ubuntu-latest`, `windows-latest`, `macos-latest`) draw from the account's
  metered Actions minutes. Windows minutes count double, and an exhausted quota
  means charges or blocked jobs.
- Self-hosted runners don't use those minutes. GitHub announced a per-minute
  platform fee for self-hosted runners on private repositories, then postponed
  it in December 2025. If that fee comes back, revisit this decision.
- The Docker jobs need Docker anyway, and Docker Desktop on the team's laptops
  already runs the apps.

## The rule

- Every job in `.github/workflows/` uses
  `runs-on: [self-hosted, bounded-response]`.
- No job targets a GitHub-hosted label (`ubuntu-*`, `windows-*`, `macos-*`), a
  runner expression such as `${{ matrix.os }}`, or a reusable workflow.
- [`tests/test_ci_workflows.py`](tests/test_ci_workflows.py) enforces this. It
  runs offline, in CI and locally:

  ```powershell
  py -3.14 -B -m unittest discover -s tests -v
  ```

## What CI runs

Each workflow in `.github/workflows/` covers the whole repository or one app.
All of them also run on demand.

| Workflow | Runs on | Jobs |
| --- | --- | --- |
| [`repo.yml`](.github/workflows/repo.yml) | Every push and pull request | `billing-guard`: the check above |
| [`warehouse.yml`](.github/workflows/warehouse.yml) | Changes under `warehouse/` | `offline` (no Docker): `verify.py --in-process` with Python 3.14. `docker` (after `offline`): checks that the Docker engine is up and ports 8765/8766 are free, then `docker compose` `config --quiet`, `build`, `up -d --wait`, `exec orders python demo.py ready` and `reset`, `exec orders python verify.py`, and always `down --volumes` |
| [`orders.yml`](.github/workflows/orders.yml) | Changes under `orders/` | `checks`: checks that the Docker engine is up, builds the image's `test` stage, and runs it with networking off (ruff and the unit tests). `stack` (after `checks`): creates throwaway secrets, then `docker compose` `config --quiet`, a check that published ports are loopback-only and avoid 8000, 8765 and 8766, `build`, `up -d --wait`, a health check through `exec api`, and always `down --volumes` |

The warehouse Docker job runs in `warehouse/` with its own Compose project,
`warehouse-ci`, so it never stops or deletes a lab you started by hand (project
`warehouse-demo`). The host ports are shared, though: if your lab is running,
the job fails at once with a message saying so, and leaves your lab alone.

The orders `stack` job likewise uses its own project, `orders-ci`, never
`orders-platform`. The orders stack publishes no host port, so it can run while
your own orders stack or the warehouse lab is up.

No job needs a repository secret. The orders `stack` job generates throwaway app
secrets in the runner's temporary folder and deletes them when it ends. The
checkout doesn't keep the GitHub token (`persist-credentials: false`).

## What the runner machine needs

- Windows 10 or 11, x64. The workflow runs its steps in Windows PowerShell 5.1,
  which Windows includes.
- Python 3.14 through the `py` launcher. Check with `py -3.14 --version`.
- Docker Desktop with Linux containers. It must be running while a Docker job
  runs.
- Host ports 127.0.0.1:8765 and 127.0.0.1:8766 free while the warehouse Docker
  job runs.

## Register the runner (one time)

Only a repository **admin** can register a runner. On a personal-account
repository, that is the owner. A runner serves exactly one repository, so this
repo needs its own runner, even on a machine that already runs one for the agent
repository. That one runner serves both apps' workflows; it runs one job at a
time.

1. On GitHub, open the repository's **Settings → Actions → Runners → New
   self-hosted runner** and choose **Windows**, **x64**. The page shows the
   current runner version, the SHA-256 of its download, and a registration token
   that expires after one hour.
2. In PowerShell, make an install directory outside every repository:

   ```powershell
   New-Item -ItemType Directory -Force C:\actions-runner\bounded-response-docker
   Set-Location C:\actions-runner\bounded-response-docker
   ```

3. Download the zip with the command the page shows. Before extracting it,
   compare its hash with the SHA-256 on the page (or in the
   [release notes](https://github.com/actions/runner/releases)):

   ```powershell
   (Get-FileHash .\actions-runner-win-x64-<version>.zip -Algorithm SHA256).Hash
   Expand-Archive .\actions-runner-win-x64-<version>.zip -DestinationPath .
   ```

4. Configure it with the `bounded-response` label. Don't install it as a
   service, so it runs as your own user, who can reach Docker Desktop. You can
   copy the token from the page, or fetch it with the GitHub CLI without
   printing it:

   ```powershell
   $token = gh api -X POST repos/andrewhe6/bounded-response-docker/actions/runners/registration-token --jq .token
   .\config.cmd --url https://github.com/andrewhe6/bounded-response-docker --token $token --name person-a-laptop --labels bounded-response --unattended
   Remove-Variable token
   ```

   Use a role name such as `person-a-laptop`, not your machine's name.
   `--unattended` accepts the default work folder (`_work`), and without
   `--runasservice` it doesn't install a service.
5. Start the runner and leave its window open (minimizing it is fine):

   ```powershell
   .\run.cmd
   ```

   The repository's **Settings → Actions → Runners** page should now list it as
   **Idle**, with the labels `self-hosted`, `Windows`, `X64` and
   `bounded-response`.
6. Push a branch, or use **Actions → Repo checks** and **Actions → Warehouse
   checks → Run workflow**, to check that every job passes.

The agent repository's runner uses `actions/runner` v2.338.2, installed the same
way in `C:\actions-runner\bounded-response-agent`.

## Day-to-day use

- Jobs run only while the runner is running. A job queued while it's stopped
  waits up to 24 hours and starts when the runner comes back.
- **Start:** `C:\actions-runner\bounded-response-docker\run.cmd`.
  **Stop:** Ctrl+C in its window.
- **Start at logon (optional):** put a shortcut to `run.cmd` in the Windows
  Startup folder (`shell:startup`), with its working directory set to the
  install directory and its window set to minimized.
- Start Docker Desktop before pushing, or a Docker job fails with "The Docker
  engine is not reachable".
- Stop a warehouse lab you started by hand (`docker compose down`, from
  `warehouse/`) before CI's warehouse Docker job runs.
- If a cancelled run leaves CI containers behind, remove only CI's project,
  from `warehouse/`: `docker compose -p warehouse-ci down --volumes`. For the
  orders stack, run `docker compose -p orders-ci down --volumes` from a folder
  with no `compose.yaml`, such as your home folder. Its throwaway secrets are in
  the runner's temporary folder, which the runner empties at the start and end
  of every job.

## A $0 backstop

The repository owner should also set the account's Actions budget to $0, under
GitHub **Settings → Billing and licensing → Budgets and alerts**, with "stop
usage when budget limit is reached" turned on. Then even a mistaken hosted job
can't create a charge. The budget covers every repository in the account.

## Security notes

- The runner executes whatever a workflow on a pushed branch or pull request
  says, with your user's permissions. Only collaborators can push. Pull requests
  from forks of a private repository don't run workflows unless that setting is
  turned on, so leave it off.
- Review workflow and test changes as you would any code that runs on your
  machine.
- The runner's own credentials live in its install directory, never in a
  repository.
- The Docker jobs start the apps' containers on your machine. The warehouse lab's
  publish only loopback ports, mount no Docker socket or host directory, and run
  unprivileged.

## Remove the runner

In the install directory, run `.\config.cmd remove --token <token>`, using the
token from **Settings → Actions → Runners → (the runner) → Remove**. Then delete
the directory.
