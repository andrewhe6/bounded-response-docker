# bounded-response-docker

The applications for the Bounded Response Agent course project, one folder
each. Every app runs in Docker on your own machine, produces evidence, and
accepts a few fixed controls. None of them contains an agent or a model; the
agent lives in the separate
[bounded-response-agent](https://github.com/andrewhe6/bounded-response-agent)
repository and uses each app only through its contract and configuration.

| Folder | App | Status | Release tags |
| --- | --- | --- | --- |
| [warehouse/](warehouse/README.md) | A warehouse order workflow that runs by itself: seven services, ambient business traffic, attacks to trigger and an operator console. The lab the agent works against | Ready to use | `warehouse-v*` |
| [portal/](portal/README.md) | A document portal that runs by itself: three services, API keys, a partner sync, ambient traffic, six attacks, a document quarantine and an operator console. It serves the agent's own contract, so the agent connects to it from a reviewed manifest with no code of its own | Ready to use | `portal-v*` |
| [signin/](signin/README.md) | A demo sign-in app with synthetic accounts and sessions: standard sign-in events, a temporary rate limit and a client block it lifts itself, ending one account's sessions, a password reset and an account disable, served natively over the agent contract 1.3.0 | Ready to use | `signin-v*` |
| [authlog/](authlog/README.md) | A synthetic SSH host's authentication log on its standard output, with no control: the agent's second event source, observed only through its generated adapter | Ready to use | `authlog-v*` |
| [range/](range/README.md) | An attack range: a synthetic company that serves the agent contract 1.3.0 natively, with nine targeted controls, four faults and a console that launches any of 67 catalogue entries (58 MITRE ATT&CK techniques, lookalikes and protected targets), several at once or at random | Ready to use | `range-v*` |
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
  contract, `CHANGELOG.md` and release tags. The apps share no code (an app that
  serves the agent contract vendors its own copy of the agent's `contract_kit`,
  with `SOURCE.json`), and their host ports never overlap, so any app could
  later move to its own repository.
- **Shared at the root:** [LICENSE](LICENSE), the git settings and the
  repository checks in `tests/`.
- **Releases are tagged per app**, such as `warehouse-v1.0.0` and
  `orders-v1.0.0`.

## Checks

There is no CI: every GitHub Actions run failed on the account's billing, so
the repository is checked locally before every commit. From the repository
root:

```powershell
py -3.14 -B -m unittest discover -s tests -v
```

That checks that no workflow exists and that every published host port is
loopback-only and belongs to one app. Each app's README gives its own checks;
for the warehouse lab and the document portal, that is each one's `verify.py`
in Docker, with `--local` and with `--in-process`.

## License

MIT; see [LICENSE](LICENSE).
