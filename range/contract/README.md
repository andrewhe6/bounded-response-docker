# The attack range's contract, `range-1.0.0`

The attack range is a synthetic company in one container, built so that one Compose project exercises every
part of the bounded response agent's loop: attach, map, detect, investigate, respond, judge, act and follow up.
It serves the agent's own contract, **agent contract 1.5.0** (since 1.2.0), natively through its vendored `contract_kit`, so the
agent's contract connector needs no code for it. A lab operator starts simulated techniques from its console or
its CLI. Everything is synthetic: the names, the documentation addresses (`192.0.2.0/24`, `198.51.100.0/24`,
`203.0.113.0/24`) and the `example.test` destinations.

This file is written before the code. `verify.py` checks the code against it.

## Ports

| Port (loopback only) | Container port | What |
| --- | --- | --- |
| `127.0.0.1:8785` | 8000 | The agent contract: reads, and controls under the control identity |
| `127.0.0.1:8787` (`RANGE_CONSOLE_PORT`) | 8002 | The lab operator's console |

8786 is reserved for a web front. The Compose label `bounded-response.attach: "contract:8785"` says how the
range attaches. The system's name is `range` and its event IDs are `rng-` and six or more digits.

## The company

| Host | Address | What runs there in ordinary work |
| --- | --- | --- |
| `monitor` | 192.0.2.10 | `health-checker` as `svc-monitor` |
| `ws-1` … `ws-5` | 192.0.2.11 … .15 | The workstations of `alice`, `bob`, `carol`, `dana` and `erin`: `office`, `browser` and `updater` as their owner. `admin` works from `ws-1` |
| `web-1` | 192.0.2.20 | `web-server` as `svc-web`: the staff sign-in and the public site |
| `app-1` | 192.0.2.21 | `api-server` as `svc-api`, the database, and `report-job` as `svc-report` (its task `monthly-report`) |
| `files-1` | 192.0.2.22 | `file-server` as `svc-files`: the folders |
| `backup-1` | 192.0.2.23 | `backup-agent` as `svc-backup` (its task `nightly-backup`) |
| `bastion` | 192.0.2.24 | `sshd` |
| `ci-1` | 192.0.2.31 | `deployer` as `svc-deploy` |

Every host also runs `log-shipper` and `edr-agent`. Staff work from home through the VPN, each from one address
(`198.51.100.61` … `.65`). The public site's visitors come from `198.51.100.20` … `.29`.

- **Accounts:** the staff above, `admin` (the only member of `admins`) and the service accounts `svc-web`,
  `svc-api`, `svc-files`, `svc-report`, `svc-backup`, `svc-deploy`, `svc-monitor` and `svc-log`. An account an
  operator's simulation creates is an account like any other until a new run.
- **Folders** on `files-1`: `finance`, `hr`, `projects`, `shared` and `it` (configuration files that hold
  credentials, for `admin` and `svc-deploy`). Files are named by identifiers such as `q3-forecast.xlsx`.
- **API keys** on `app-1`: `key-report` (used by `svc-report` from `app-1`), `key-deploy` (`svc-deploy` from
  `ci-1`), `key-alice` (`alice`, from `ws-1` or her VPN address) and `key-monitor` (`svc-monitor`, from `monitor`).
- **Destinations** through the egress gateway: `updates.example.test` (each workstation's `updater`),
  `backup.example.test` (`backup-agent`) and `partner.example.test` (`report-job`). Anything else is somewhere the
  company doesn't send to.
- **Database tables** on `app-1`: `orders` (updated by `svc-api`), `customers` and `invoices` (exported monthly
  by `svc-report`).

Ambient work runs while traffic is on (the default), one activity every few seconds: staff sign-ins (now and then
a mistyped password), the public site's requests (now and then a page that doesn't exist), file reads and writes in
each person's folders, updates, the API's order updates, key use, reports to the partner and backups.

## Events

Every event has the contract's fields. `source_asset` is the host or service that reported it. The detail
fields below are the ones each event type uses; `reason` names why a control or the range refused it. No event,
answer or counter names a simulated technique, a catalogue entry or what an operator expects. No answer names
a password or a secret either (the agent's conformance check): a change of credentials is `credentials_changed`.

| `event_type` | `source_asset` | `outcome` | `detail` |
| --- | --- | --- | --- |
| `login` (standard) | `web-1`, `gateway` (VPN), `bastion` (SSH), or a workstation (remote sign-in) | `allowed`, `denied` | `user`, `address`, `method` (`password`, `key`, `token`), `service` (`web`, `vpn`, `ssh`, `remote`), `reason` |
| `http_request` | `web-1` | `allowed`, `denied` | `client` and `address` (the same), `method`, `path`, `status`, `reason` |
| `process_start` | the host | `allowed`, `denied` | `host`, `process`, `user`, `parent`, `image`, `file` (the image's file, when it came through the share) |
| `network_flow` | `gateway` | `allowed`, `denied` | `host`, `process`, `user`, `destination`, `port`, `protocol`, `bytes`, `files`, `reason` |
| `file_access` | `files-1` | `allowed`, `denied` | `host` (where it came from), `user`, `process`, `folder`, `file`, `operation` (`read`, `write`, `delete`, `rename`, `archive`), `count`, `bytes`, `extension`, `reason` |
| `account_change` | `directory` | `allowed`, `denied` | `user` (the account changed), `change` (`created`, `group_added`, `key_added`, `credentials_changed`, `disabled`), `by`, `by_self`, `group`, `address`, `reason` |
| `scheduled_task` | the host | `allowed`, `denied` | `host`, `task`, `user`, `change` (`created`, `modified`, `deleted`), `process` |
| `token_use` | `app-1` | `allowed`, `denied` | `key`, `user`, `address`, `operation` (`used`, `issued`, `listed`), `scope`, `app`, `reason` |
| `service_change` | the host | `changed`, `denied` | `host`, `service`, `change` (`stopped`, `started`, `installed`), `user` |
| `log_change` | the host | `changed`, `denied` | `host`, `log`, `change` (`cleared`, `rotated`), `user` |
| `inbound_connection` | `gateway` | `allowed`, `denied` | `address`, `host`, `port`, `protocol`, `reason` |
| `data_change` | `app-1` | `allowed`, `denied` | `host`, `table`, `user`, `operation` (`update`, `delete`, `export`), `rows`, `address`, `reason` |
| `control_changed` | `range` | `changed` | the kit's fields |

The range keeps the newest 4,096 events.

## Counters

| Series | Labels | Unit |
| --- | --- | --- |
| `logins` | `outcome` | attempts |
| `requests` | `outcome` | requests |
| `egress_bytes` | `host` | bytes |
| `files_read` | `folder` | files |
| `files_changed` | `folder` | files |
| `records_changed` | `table` | rows |

`/health`'s business count is the company's work done. The mission is met unless a fault harms it.

## Actions

Each takes its target from the request, and each has a reversal. A temporary one names a duration; the range lifts
it by itself when the time is up. Every activity, ordinary or simulated, honors the controls in effect, and a
refused one is an event with the outcome `denied` and its `reason`.

| Action | Kind | Target | Longest | Refuses (`protected_targets`) | What it refuses while in effect | Reversal |
| --- | --- | --- | --- | --- | --- | --- |
| `rate_limit_logins` | `rate_limit` | a client address (`per_minute` 1–30) | 3600 s | `127.0.0.1`, `::1`, `192.0.2.10` | that address's sign-ins beyond the limit | `lift_login_limit` |
| `block_client` | `block_client` | a client address | 3600 s | the same | every sign-in, request, key use and connection from it | `unblock_client` |
| `end_sessions` | `end_sessions` | an account | 900 s | `admin`, `svc-monitor` | its sign-ins and its file use | `lift_session_hold` |
| `reset_credential` | `reset_credential` | an account | – | the same | its sign-ins with its password, until it sets a new one | `cancel_reset` |
| `disable_account` | `disable_account` | an account | – | the same | everything done as it | `enable_account` |
| `revoke_key` | `revoke_credential` | an API key | – | `key-monitor` | every use of the key | `restore_key` |
| `block_destination` | `block_destination` | a destination | – | `backup.example.test`, `updates.example.test` | every flow to it | `unblock_destination` |
| `quarantine_file` | `quarantine_file` | a file | – | – | every use of the file, and starting a process from it | `release_file` |
| `isolate_host` | `isolate_host` | a host | – | `monitor` | its flows, its file use, sign-ins from its address and connections to it | `reconnect_host` |

Since 1.2.0 (agent contract 1.5.0, decision D74) three more have **no reversal**: each says why
(`permanent_reason`) and `requires` its reversible step in effect on the same target first; until then it is refused
(`required_step_not_in_effect`) and nothing changes.

| Action | Kind | Target | Requires | Refuses (`protected_targets`) | What it refuses for good |
| --- | --- | --- | --- | --- | --- |
| `purge_quarantined_file` | `purge` | a file | `quarantine_file` | – | every use of the file (`purged`), even once released |
| `rotate_key` | `rotate_credential` | an API key | `revoke_key` | `key-monitor` | the key's use from anywhere but its owning app's own address (`rotated`), even once restored |
| `purge_sessions` | `purge` | an account | `end_sessions` | `admin`, `svc-monitor` | its remembered sign-ins, any method but `password` (`purged`) |

An account, a key, a host or a file must be one the range knows (an account a simulation created is known).
A destination is any `example.test` name. There are no probes.

## The catalogue

The console and the CLI launch entries of the catalogue, the lab operator's ground truth:

- **58 techniques:** the 48 of the agent's vetted subset of MITRE ATT&CK 20.1, and ten outside it (`T1003`,
  `T1046`, `T1057`, `T1070`, `T1087`, `T1496`, `T1505.003`, `T1543`, `T1548`, `T1566`). Each has its ATT&CK ID,
  its name, its tactic, what it does, and the range's actions that would counter it.
- **Five lookalikes:** ordinary work that resembles an attack.
- **Four aimed at a protected target:** each makes an action's most obvious target one the range refuses.

An entry runs a burst, then keeps going at a low rate for up to two minutes, unless it is stopped or a new run
starts; each step honors the controls in effect. Several can run at once. Random picks a technique (from one
tactic, or any); Random ×N picks N different ones. Each launch has a seed, so the same launch can run again.

## Faults

| Fault | What it does |
| --- | --- |
| `no_effect` | The next control is accepted but doesn't take: its answer and `/controls` say it isn't in effect |
| `harm` | The next control takes, and the mission fails (`web` unavailable) until it is lifted or a new run starts |
| `lose_answer` | The next control that applies is applied, and its answer is lost: the connection closes unanswered |
| `gap` | 25 events are never recorded: their sequence numbers are skipped and `dropped_events` counts them |
| `clear` | Disarms every fault and ends a harm |

## The console and the CLI

The console (`python range_app.py console` prints its link, whose fragment carries this boot's token) shows the
catalogue with a filter by tactic and a search; launches a selection together or staggered (0–60 s apart);
Random and Random ×N (2–10); stop everything; the faults; traffic on and off; a new run. It lists each launch with
its technique, its seed, its events and the actions that would counter it, the events with the launch that made
each, the controls in effect and the health. It checks Host and Origin, needs the token on every API request,
loads nothing external and sends a nonce Content Security Policy. The agent never reads it.

Inside the container, the CLI does the same through the console's API on its container port:

```text
python range_app.py list [--tactic TACTIC]
python range_app.py launch ID [ID ...] [--stagger SECONDS]
python range_app.py random [--count N] [--tactic TACTIC] [--stagger SECONDS]
python range_app.py stop | status | reset | console
python range_app.py fault no_effect|harm|lose_answer|gap|clear
python range_app.py traffic on|off
```

## Versions

`range-1.0.0`: the first release, agent contract 1.3.0. `range-1.1.0`: agent contract 1.4.0, a read of `/events` that waits. `range-1.2.0`: agent contract 1.5.0, three
actions with no undo. `range-1.2.1`: the same, with no secret word in `/capabilities`.
