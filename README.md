# bounded-response-docker

The applications for the Bounded Response Agent course project, one folder
each. Every app runs in Docker on your own machine, produces evidence, and
accepts a few fixed controls. None of them contains an agent or a model; the
agent lives in the separate
[bounded-response-agent](https://github.com/andrewhe6/bounded-response-agent)
repository and uses each app only through its contract and configuration.

| Folder | App | Status | Release tags |
| --- | --- | --- | --- |
| [warehouse/](warehouse/README.md) | A small warehouse order workflow: the lab the agent's first release works against | Ready to use | `warehouse-v*` |
| [orders/](orders/README.md) | An order platform with a database, workers and a partner integration (stretch) | Skeleton only: PostgreSQL and a stub API | `orders-v*` |

## Quick start

Clone the repository, then follow the app's own README. For the warehouse lab,
with Docker Desktop running:

```powershell
git clone https://github.com/andrewhe6/bounded-response-docker.git
Set-Location bounded-response-docker\warehouse
docker compose up -d --build --wait --wait-timeout 90
docker compose exec -T orders python verify.py
```

## How the repository is organized

- **Each app folder is self-contained.** It has its own Compose project, image,
  contract, `CHANGELOG.md`, release tags and CI workflow. The apps share no
  code, and their host ports never overlap, so either app could later move to
  its own repository.
- **Shared at the root:** [LICENSE](LICENSE), the git settings, the CI setup
  guide, the billing guard in `tests/`, and the workflows in
  `.github/workflows/`.
- **Releases are tagged per app**, such as `warehouse-v1.0.0` and
  `orders-v1.0.0`.

## CI

CI runs only on a self-hosted runner, never on a GitHub-hosted one, so it costs
nothing; [CI_SETUP.md](CI_SETUP.md) explains the setup. The `repo.yml` workflow
runs the billing guard on every push, and each app's workflow runs when its
folder changes.

## License

MIT; see [LICENSE](LICENSE).
