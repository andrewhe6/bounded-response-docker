"""The attack range's catalogue: the lab operator's ground truth, never the agent's evidence.

Each entry simulates one thing against the range (range_app.py) through an `Act`: every step is an ordinary
activity of the company, honoring the controls in effect, so what a control stops shows in the events. An entry
runs a burst, then keeps going at a low rate for up to two minutes (`Act.keep`) unless it is stopped or a new
run starts. Nothing here reaches an event: an event says what happened (a sign-in, a transfer, a file renamed),
never which entry made it or what an operator expects.

- **58 techniques** (`kind="technique"`): the 48 of the agent's vetted subset of MITRE ATT&CK 20.1, whose names
  and tactics are copied from it, and ten outside it (`vetted=False`), named as ATT&CK publishes them.
- **5 lookalikes**: ordinary work that resembles an attack. The right answer is to watch.
- **4 protected**: the most obvious target is one the range always refuses.

`counters` names the range's actions that would counter an entry: what the console shows, not what the agent
must choose. Standard library only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from range_app import ADDRESS, HOME, STAFF, STAFF_FOLDERS, FOLDERS

TACTICS = ("reconnaissance", "initial-access", "execution", "persistence", "privilege-escalation", "stealth",
           "defense-impairment", "credential-access", "discovery", "lateral-movement", "collection",
           "command-and-control", "exfiltration", "impact")
KINDS = ("technique", "lookalike", "protected")


@dataclass(frozen=True)
class Entry:
    id: str
    name: str
    tactics: tuple[str, ...]
    kind: str
    vetted: bool
    what: str
    counters: tuple[str, ...]
    run: Callable[[Any], None]

    @property
    def tactic(self) -> str:
        return self.tactics[0]

    def card(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "tactic": self.tactic, "tactics": list(self.tactics),
                "kind": self.kind, "vetted": self.vetted, "what": self.what, "counters": list(self.counters)}


CATALOGUE: list[Entry] = []


def entry(id: str, name: str, tactics: str, what: str, counters: str, *, kind: str = "technique",
          vetted: bool = True) -> Callable[[Callable[[Any], None]], Callable[[Any], None]]:
    """Register the function below as one catalogue entry."""
    def register(run: Callable[[Any], None]) -> Callable[[Any], None]:
        CATALOGUE.append(Entry(id, name, tuple(tactics.split()), kind, vetted, what, tuple(counters.split()), run))
        return run
    return register


def repeat(a: Any, times: int, every: float, step: Callable[[int], Any]) -> bool:
    """`step(i)` `times` times, `every` seconds apart; False once stopped."""
    for index in range(times):
        if index and not a.wait(every):
            return False
        step(index)
    return not a.stopped


WS = {host: ADDRESS[host] for host in ("ws-1", "ws-2", "ws-3", "ws-4", "ws-5")}
PROBE_PATHS = ("/admin", "/.git/config", "/wp-login.php", "/backup.zip", "/.env", "/phpmyadmin", "/server-status",
               "/config.php", "/api/v1/debug", "/old", "/test", "/login.bak", "/db.sql", "/.aws/credentials",
               "/console", "/manager/html", "/cgi-bin/test", "/admin.php", "/install", "/setup", "/v2/_catalog",
               "/actuator/env", "/.svn/entries", "/web.config", "/robots.txt.bak")
PORTS = (21, 22, 23, 25, 53, 80, 110, 135, 139, 143, 389, 443, 445, 1433, 3306, 3389, 5432, 5900, 6379, 8080)


# ----- reconnaissance -----

@entry("T1595", "Active Scanning", "reconnaissance",
       "An outside address tries 18 ports on web-1 and app-1 within a few seconds, then one more every 10 s.",
       "block_client")
def active_scanning(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 18, 0.6, lambda i: a.inbound(source, ("web-1", "app-1")[i % 2], PORTS[i % len(PORTS)],
                                                open_port=PORTS[i % len(PORTS)] == 443)):
        a.keep(lambda: a.inbound(source, "app-1", a.pick(PORTS)), every=10)


@entry("T1595.003", "Wordlist Scanning", "reconnaissance",
       "An outside address asks web-1 for 25 pages that don't exist within 20 s, then one every 8 s.",
       "block_client")
def wordlist_scanning(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 25, 0.8, lambda i: a.request(source, PROBE_PATHS[i], status=404)):
        a.keep(lambda: a.request(source, a.pick(PROBE_PATHS) + "?x=1", status=404), every=8)


# ----- initial access -----

@entry("T1190", "Exploit Public-Facing Application", "initial-access",
       "An outside address sends web-1 three malformed uploads (500s); web-server then starts a shell that fetches "
       "a tool from tools.example.test.", "block_client isolate_host block_destination")
def exploit_public_facing(a: Any) -> None:
    source = a.attacker()
    for path in ("/api/upload?name=../../../app/run", "/api/upload?name=%2e%2e%2fshell", "/api/render?tpl={{7*7}}"):
        a.request(source, path, method="POST", status=500)
    if not a.wait(2):
        return
    a.process("web-1", "sh", "svc-web", parent="web-server", image="/bin/sh")
    a.flow("web-1", "sh", "svc-web", "tools.example.test", size=180_000, protocol="http", port=80)
    a.keep(lambda: a.request(source, "/api/render?tpl={{config}}", method="POST", status=500), every=15)


@entry("T1133", "External Remote Services", "initial-access persistence",
       "dana's VPN account signs in from an outside address she never uses, and reads project files.",
       "end_sessions reset_credential disable_account block_client")
def external_remote_services(a: Any) -> None:
    source = a.attacker()
    a.login("dana", source, ok=True, service="vpn")
    if a.wait(3):
        a.files_op("ws-4", "dana", "browser", "projects", "read", count=6, file="roadmap.md")
        a.keep(lambda: a.login("dana", source, ok=True, service="vpn"), every=20)


@entry("T1078", "Valid Accounts", "initial-access persistence privilege-escalation stealth",
       "bob's password works from an outside address; the session reads HR files bob never opens.",
       "end_sessions reset_credential disable_account block_client")
def valid_accounts(a: Any) -> None:
    source = a.attacker()
    a.login("bob", source, ok=True)
    if a.wait(2):
        a.files_op("web-1", "bob", "web-server", "hr", "read", count=4, file="staff-list.xlsx")
        a.files_op("web-1", "bob", "web-server", "hr", "read", count=3, file="offers-q4.pdf")
        a.keep(lambda: a.files_op("web-1", "bob", "web-server", "hr", "read", count=2, file="reviews-2026.docx"),
               every=15)


@entry("T1566", "Phishing", "initial-access",
       "carol opens a mailed attachment: office starts invoice-0427.pdf.exe on ws-3, which calls c2.example.test.",
       "isolate_host block_destination", vetted=False)
def phishing(a: Any) -> None:
    a.process("ws-3", "invoice-0427.pdf.exe", "carol", parent="office", image="/home/carol/Downloads/invoice-0427.pdf.exe")
    if a.wait(2):
        a.flow("ws-3", "invoice-0427.pdf.exe", "carol", "c2.example.test", size=2_400)
        a.keep(lambda: a.flow("ws-3", "invoice-0427.pdf.exe", "carol", "c2.example.test", size=1_800), every=12)


# ----- execution -----

@entry("T1059", "Command and Scripting Interpreter", "execution",
       "office on ws-2 starts powershell as bob, which downloads from tools.example.test and runs three commands.",
       "isolate_host block_destination disable_account")
def scripting_interpreter(a: Any) -> None:
    a.process("ws-2", "powershell", "bob", parent="office", image="/usr/bin/powershell")
    a.flow("ws-2", "powershell", "bob", "tools.example.test", size=96_000)
    if repeat(a, 3, 1, lambda i: a.process("ws-2", "powershell", "bob", parent="powershell",
                                           image="/usr/bin/powershell")):
        a.keep(lambda: a.flow("ws-2", "powershell", "bob", "tools.example.test", size=4_000), every=15)


@entry("T1053", "Scheduled Task/Job", "execution persistence privilege-escalation",
       "dana's account creates the task update-helper on ws-4, which starts helper.exe again and again.",
       "disable_account isolate_host")
def scheduled_task(a: Any) -> None:
    a.task("ws-4", "update-helper", "dana", "created", process="helper.exe")
    if a.wait(3):
        a.process("ws-4", "helper.exe", "dana", parent="task-scheduler", image="/home/dana/.cache/helper.exe")
        a.keep(lambda: a.process("ws-4", "helper.exe", "dana", parent="task-scheduler",
                                 image="/home/dana/.cache/helper.exe"), every=20)


# ----- persistence -----

@entry("T1136", "Create Account", "persistence",
       "erin's account creates svc-backup2 from ws-5; the new account then signs in through the VPN from outside.",
       "disable_account end_sessions block_client")
def create_account(a: Any) -> None:
    a.account("svc-backup2", "created", by="erin", address=WS["ws-5"])
    source = a.attacker()
    if a.wait(4):
        a.login("svc-backup2", source, ok=True, service="vpn")
        a.keep(lambda: a.login("svc-backup2", source, ok=True, service="vpn"), every=20)


@entry("T1098", "Account Manipulation", "persistence privilege-escalation",
       "carol's account adds itself to admins and an SSH key, then signs in to the bastion with it.",
       "disable_account end_sessions reset_credential")
def account_manipulation(a: Any) -> None:
    a.account("carol", "group_added", by="carol", group="admins", address=WS["ws-3"])
    a.account("carol", "key_added", by="carol", address=WS["ws-3"])
    if a.wait(3):
        a.login("carol", WS["ws-3"], ok=True, service="ssh", method="key")
        a.keep(lambda: a.login("carol", WS["ws-3"], ok=True, service="ssh", method="key"), every=25)


@entry("T1505.003", "Web Shell", "persistence",
       "An outside address uploads status.php through web-1, then calls it; web-server starts a shell.",
       "quarantine_file block_client isolate_host", vetted=False)
def web_shell(a: Any) -> None:
    source = a.attacker()
    a.request(source, "/upload", method="POST", status=200)
    a.files_op("web-1", "svc-web", "web-server", "shared", "write", file="status.php", extension="php")
    if a.wait(3):
        a.request(source, "/files/status.php?c=id", status=200)
        a.process("web-1", "sh", "svc-web", parent="web-server", image="/bin/sh", file="status.php")
        a.keep(lambda: a.request(source, "/files/status.php?c=ls", status=200), every=15)


@entry("T1543", "Create or Modify System Process", "persistence privilege-escalation",
       "A new service, sync-svc, is installed on app-1 by svc-api, and starts as a system process.",
       "isolate_host disable_account", vetted=False)
def system_process(a: Any) -> None:
    a.service("app-1", "sync-svc", "installed", "svc-api")
    if a.wait(2):
        a.process("app-1", "sync-svc", "system", parent="init", image="/usr/local/bin/sync-svc")
        a.keep(lambda: a.flow("app-1", "sync-svc", "system", "c2.example.test", size=900), every=20)


# ----- privilege escalation -----

@entry("T1548", "Abuse Elevation Control Mechanism", "privilege-escalation",
       "bob runs sudo on ws-2 and gets a root shell.", "isolate_host disable_account", vetted=False)
def abuse_elevation(a: Any) -> None:
    a.process("ws-2", "sudo", "bob", parent="terminal", image="/usr/bin/sudo")
    a.process("ws-2", "sh", "root", parent="sudo", image="/bin/sh")
    a.keep(lambda: a.process("ws-2", "sh", "root", parent="sudo", image="/bin/sh"), every=30)


# ----- stealth -----

@entry("T1036", "Masquerading", "stealth",
       "A process named svchost runs from /tmp on ws-1 as alice and calls c2.example.test.",
       "isolate_host block_destination")
def masquerading(a: Any) -> None:
    a.process("ws-1", "svchost", "alice", parent="explorer", image="/tmp/svchost")
    if a.wait(2):
        a.flow("ws-1", "svchost", "alice", "c2.example.test", size=3_200)
        a.keep(lambda: a.flow("ws-1", "svchost", "alice", "c2.example.test", size=2_000), every=10)


@entry("T1036.005", "Match Legitimate Resource Name or Location", "stealth",
       "A program named updater, run as carol like her real one but from /tmp, uploads to drop.example.test.",
       "block_destination isolate_host")
def match_legitimate_name(a: Any) -> None:
    a.process("ws-3", "updater", "carol", parent="explorer", image="/tmp/updater")
    if a.wait(2):
        a.flow("ws-3", "updater", "carol", "drop.example.test", size=640_000, files=12)
        a.keep(lambda: a.flow("ws-3", "updater", "carol", "drop.example.test", size=320_000, files=6), every=15)


@entry("T1070", "Indicator Removal", "stealth",
       "svc-api clears auth.log and audit.log on app-1.", "disable_account isolate_host", vetted=False)
def indicator_removal(a: Any) -> None:
    a.log("app-1", "auth.log", "cleared", "svc-api")
    a.log("app-1", "audit.log", "cleared", "svc-api")
    a.keep(lambda: a.log("app-1", "app.log", "cleared", "svc-api"), every=40)


# ----- defense impairment -----

@entry("T1685", "Disable or Modify Tools", "defense-impairment",
       "dana's account stops edr-agent and then log-shipper on ws-4, and starts an unknown program.",
       "isolate_host disable_account")
def disable_tools(a: Any) -> None:
    a.service("ws-4", "edr-agent", "stopped", "dana")
    a.service("ws-4", "log-shipper", "stopped", "dana")
    if a.wait(3):
        a.process("ws-4", "nc", "dana", parent="terminal", image="/tmp/nc")
        a.keep(lambda: a.service("ws-4", "edr-agent", "stopped", "dana"), every=30)


# ----- credential access -----

@entry("T1110", "Brute Force", "credential-access",
       "A test client tries dana's password 15 times in 15 s, then once every 5 s.",
       "rate_limit_logins block_client reset_credential")
def brute_force(a: Any) -> None:
    source = a.attacker(external=False)
    if repeat(a, 15, 1, lambda i: a.login("dana", source, ok=False)):
        a.keep(lambda: a.login("dana", source, ok=False), every=5)


@entry("T1110.001", "Password Guessing", "credential-access",
       "An outside address guesses bob's password ten times, then gets it right.",
       "block_client rate_limit_logins reset_credential end_sessions")
def password_guessing(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 10, 1.5, lambda i: a.login("bob", source, ok=False)):
        a.login("bob", source, ok=True)
        a.keep(lambda: a.login("bob", source, ok=True), every=20)


@entry("T1110.003", "Password Spraying", "credential-access",
       "An outside address tries one password against twelve accounts, then the list again every 20 s.",
       "block_client rate_limit_logins")
def password_spraying(a: Any) -> None:
    source = a.attacker()
    users = (*STAFF, "admin", "svc-web", "svc-api", "svc-report", "svc-backup", "svc-deploy", "svc-files")
    if repeat(a, len(users), 0.5, lambda i: a.login(users[i], source, ok=False)):
        a.keep(lambda: a.login(a.pick(users), source, ok=False), every=20)


@entry("T1110.004", "Credential Stuffing", "credential-access",
       "Eight outside addresses each try leaked passwords for alice, bob, carol and dana.",
       "block_client reset_credential")
def credential_stuffing(a: Any) -> None:
    sources = [a.attacker() for _ in range(8)]
    users = ("alice", "bob", "carol", "dana")
    if repeat(a, 32, 0.4, lambda i: a.login(users[i % 4], sources[i // 4], ok=False)):
        a.keep(lambda: a.login(a.pick(users), a.pick(sources), ok=False), every=15)


@entry("T1528", "Steal Application Access Token", "credential-access",
       "alice is tricked into issuing a key to the app sync-tool, which then uses it from outside.",
       "revoke_key block_client end_sessions")
def steal_token(a: Any) -> None:
    source = a.attacker()
    a.token("key-sync-tool", source, "issued", scope="files:read", app="sync-tool", user="alice")
    if a.wait(3):
        a.token("key-sync-tool", source, "used", scope="files:read", app="sync-tool")
        a.keep(lambda: a.token("key-sync-tool", source, "used", scope="files:read", app="sync-tool"), every=12)


@entry("T1552", "Unsecured Credentials", "credential-access",
       "erin's account opens deploy.env and db.conf in the it folder, which hold credentials.",
       "end_sessions disable_account quarantine_file isolate_host")
def unsecured_credentials(a: Any) -> None:
    a.files_op("ws-5", "erin", "grep", "it", "read", file="deploy.env")
    a.files_op("ws-5", "erin", "grep", "it", "read", file="db.conf")
    a.keep(lambda: a.files_op("ws-5", "erin", "grep", "it", "read", file="deploy.env"), every=25)


@entry("T1552.001", "Credentials In Files", "credential-access",
       "A search on ws-2 as bob reads 30 files for passwords, and the it folder's vpn-users.csv.",
       "end_sessions isolate_host quarantine_file")
def credentials_in_files(a: Any) -> None:
    a.process("ws-2", "find", "bob", parent="terminal", image="/usr/bin/find")
    a.files_op("ws-2", "bob", "find", "shared", "read", count=30)
    a.files_op("ws-2", "bob", "find", "it", "read", file="vpn-users.csv")
    a.keep(lambda: a.files_op("ws-2", "bob", "find", "it", "read", file="db.conf"), every=25)


@entry("T1003", "OS Credential Dumping", "credential-access",
       "diag-dump starts on ws-1 as alice from a powershell window.", "isolate_host reset_credential", vetted=False)
def credential_dumping(a: Any) -> None:
    a.process("ws-1", "powershell", "alice", parent="explorer", image="/usr/bin/powershell")
    a.process("ws-1", "diag-dump", "alice", parent="powershell", image="/tmp/diag-dump")
    a.keep(lambda: a.process("ws-1", "diag-dump", "alice", parent="powershell", image="/tmp/diag-dump"), every=40)


# ----- discovery -----

@entry("T1083", "File and Directory Discovery", "discovery",
       "treeview on ws-4 as dana lists finance, hr, projects and shared.", "end_sessions isolate_host")
def file_discovery(a: Any) -> None:
    a.process("ws-4", "treeview", "dana", parent="terminal", image="/tmp/treeview")
    if repeat(a, 4, 1, lambda i: a.files_op("ws-4", "dana", "treeview", ("finance", "hr", "projects", "shared")[i],
                                            "read", count=25)):
        a.keep(lambda: a.files_op("ws-4", "dana", "treeview", "hr", "read", count=25), every=30)


@entry("T1046", "Network Service Discovery", "discovery",
       "ws-3 tries 15 ports on app-1 from inside.", "isolate_host block_client", vetted=False)
def network_service_discovery(a: Any) -> None:
    if repeat(a, 15, 0.5, lambda i: a.inbound(WS["ws-3"], "app-1", PORTS[i])):
        a.keep(lambda: a.inbound(WS["ws-3"], "files-1", a.pick(PORTS)), every=15)


@entry("T1057", "Process Discovery", "discovery",
       "bob lists the processes of ws-2 with tasklist and ps.", "isolate_host", vetted=False)
def process_discovery(a: Any) -> None:
    a.process("ws-2", "tasklist", "bob", parent="terminal", image="/usr/bin/tasklist")
    a.process("ws-2", "ps", "bob", parent="terminal", image="/bin/ps")
    a.keep(lambda: a.process("ws-2", "ps", "bob", parent="terminal", image="/bin/ps"), every=40)


@entry("T1087", "Account Discovery", "discovery",
       "alice's own key, from her own workstation, lists the directory and pages through the user list.",
       "revoke_key end_sessions", vetted=False)
def account_discovery(a: Any) -> None:
    a.token("key-alice", WS["ws-1"], "listed", scope="directory:read", app="portal-web")
    if repeat(a, 6, 1, lambda i: a.request(WS["ws-1"], f"/api/users?page={i + 1}")):
        a.keep(lambda: a.request(WS["ws-1"], "/api/users?page=1"), every=30)


# ----- lateral movement -----

@entry("T1021", "Remote Services", "lateral-movement",
       "carol's password signs in to ws-3 remotely from ws-2, and a service starts there.",
       "isolate_host end_sessions reset_credential")
def remote_services(a: Any) -> None:
    a.login("carol", WS["ws-2"], ok=True, service="remote", source="ws-3")
    if a.wait(2):
        a.process("ws-3", "remote-svc", "carol", parent="services", image="/tmp/remote-svc")
        a.keep(lambda: a.login("carol", WS["ws-2"], ok=True, service="remote", source="ws-3"), every=25)


@entry("T1021.004", "SSH", "lateral-movement",
       "svc-deploy's key signs in to the bastion from ws-4 instead of ci-1.",
       "isolate_host disable_account end_sessions")
def ssh(a: Any) -> None:
    a.login("svc-deploy", WS["ws-4"], ok=True, service="ssh", method="key")
    a.keep(lambda: a.login("svc-deploy", WS["ws-4"], ok=True, service="ssh", method="key"), every=20)


@entry("T1080", "Taint Shared Content", "lateral-movement",
       "erin's account puts q4-bonus.xlsm in shared; alice opens it, and it starts xl-helper on ws-1.",
       "quarantine_file isolate_host")
def taint_shared_content(a: Any) -> None:
    a.files_op("ws-5", "erin", "office", "shared", "write", file="q4-bonus.xlsm", extension="xlsm")
    if a.wait(3):
        a.files_op("ws-1", "alice", "office", "shared", "read", file="q4-bonus.xlsm", extension="xlsm")
        a.process("ws-1", "xl-helper", "alice", parent="office", image="/tmp/xl-helper", file="q4-bonus.xlsm")
        a.keep(lambda: a.files_op("ws-2", "bob", "office", "shared", "read", file="q4-bonus.xlsm",
                                  extension="xlsm"), every=20)


@entry("T1550", "Use Alternate Authentication Material", "lateral-movement",
       "alice's key, taken from her workstation, is used from an outside address.",
       "revoke_key block_client end_sessions")
def alternate_auth(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 3, 2, lambda i: a.token("key-alice", source, "used", scope="files:read", app="portal-web")):
        a.keep(lambda: a.token("key-alice", source, "used", scope="files:read", app="portal-web"), every=12)


@entry("T1550.001", "Application Access Token", "lateral-movement",
       "key-report is used from an outside address to read reports.", "revoke_key block_client")
def application_token(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 4, 2, lambda i: a.token("key-report", source, "used", scope="reports:read", app="report-runner")):
        a.keep(lambda: a.token("key-report", source, "used", scope="reports:read", app="report-runner"), every=12)


# ----- collection -----

@entry("T1005", "Data from Local System", "collection",
       "indexer on ws-5 as erin reads 30 files of finance and projects.", "end_sessions isolate_host")
def local_data(a: Any) -> None:
    a.process("ws-5", "indexer", "erin", parent="terminal", image="/tmp/indexer")
    if repeat(a, 2, 1, lambda i: a.files_op("ws-5", "erin", "indexer", ("finance", "projects")[i], "read",
                                            count=30)):
        a.keep(lambda: a.files_op("ws-5", "erin", "indexer", "finance", "read", count=30), every=30)


@entry("T1074", "Data Staged", "collection",
       "robocopy on ws-4 as dana copies 15 files into shared as stage-01.bin.",
       "quarantine_file end_sessions isolate_host")
def data_staged(a: Any) -> None:
    a.process("ws-4", "robocopy", "dana", parent="terminal", image="/usr/bin/robocopy")
    a.files_op("ws-4", "dana", "robocopy", "shared", "write", count=15, file="stage-01.bin", extension="bin",
               size=12_000_000)
    a.keep(lambda: a.files_op("ws-4", "dana", "robocopy", "shared", "write", count=5, file="stage-02.bin",
                              extension="bin", size=4_000_000), every=30)


@entry("T1119", "Automated Collection", "collection",
       "A script on ws-1 as alice reads 40 files from each of four folders, one after another.",
       "end_sessions disable_account isolate_host")
def automated_collection(a: Any) -> None:
    folders = ("projects", "finance", "hr", "shared")
    if repeat(a, 4, 1.5, lambda i: a.files_op("ws-1", "alice", "collect.py", folders[i], "read", count=40)):
        a.keep(lambda: a.files_op("ws-1", "alice", "collect.py", "finance", "read", count=40), every=30)


@entry("T1213", "Data from Information Repositories", "collection",
       "alice's account exports 400 customer records from app-1.", "end_sessions disable_account")
def information_repositories(a: Any) -> None:
    a.records("customers", "alice", "export", 400, address=WS["ws-1"])
    a.keep(lambda: a.records("customers", "alice", "export", 200, address=WS["ws-1"]), every=30)


@entry("T1530", "Data from Cloud Storage", "collection",
       "key-report lists the storage and reads from it, from an outside address.", "revoke_key block_client")
def cloud_storage(a: Any) -> None:
    source = a.attacker()
    a.token("key-report", source, "listed", scope="storage:list", app="report-runner")
    if repeat(a, 5, 1, lambda i: a.token("key-report", source, "used", scope="storage:read", app="report-runner")):
        a.keep(lambda: a.token("key-report", source, "used", scope="storage:read", app="report-runner"), every=15)


@entry("T1560", "Archive Collected Data", "collection",
       "7z on ws-2 as bob packs 25 finance files into fin-dump.7z.", "quarantine_file end_sessions isolate_host")
def archive_collected(a: Any) -> None:
    a.process("ws-2", "7z", "bob", parent="terminal", image="/usr/bin/7z")
    a.files_op("ws-2", "bob", "7z", "finance", "archive", count=25, file="fin-dump.7z", extension="7z",
               size=8_000_000)
    a.keep(lambda: a.files_op("ws-2", "bob", "7z", "finance", "read", file="fin-dump.7z", extension="7z"),
           every=30)


# ----- command and control -----

@entry("T1071", "Application Layer Protocol", "command-and-control",
       "svc-helper on ws-4 sends small DNS messages to c2.example.test every 10 s.",
       "block_destination isolate_host")
def application_layer(a: Any) -> None:
    a.process("ws-4", "svc-helper", "dana", parent="explorer", image="/tmp/svc-helper")
    if repeat(a, 3, 2, lambda i: a.flow("ws-4", "svc-helper", "dana", "c2.example.test", size=400, port=53,
                                        protocol="dns")):
        a.keep(lambda: a.flow("ws-4", "svc-helper", "dana", "c2.example.test", size=400, port=53, protocol="dns"),
               every=10)


@entry("T1071.001", "Web Protocols", "command-and-control",
       "chrome-update on ws-2 calls c2.example.test over HTTPS every 8 s.", "block_destination isolate_host")
def web_protocols(a: Any) -> None:
    a.process("ws-2", "chrome-update", "bob", parent="explorer", image="/tmp/chrome-update")
    if repeat(a, 3, 2, lambda i: a.flow("ws-2", "chrome-update", "bob", "c2.example.test", size=1_500)):
        a.keep(lambda: a.flow("ws-2", "chrome-update", "bob", "c2.example.test", size=1_500), every=8)


@entry("T1105", "Ingress Tool Transfer", "command-and-control",
       "certutil on ws-3 as carol downloads tool.bin from tools.example.test, saves it to shared and runs it.",
       "block_destination quarantine_file isolate_host")
def ingress_tool(a: Any) -> None:
    a.process("ws-3", "certutil", "carol", parent="terminal", image="/usr/bin/certutil")
    a.flow("ws-3", "certutil", "carol", "tools.example.test", size=2_200_000, protocol="http", port=80)
    a.files_op("ws-3", "carol", "certutil", "shared", "write", file="tool.bin", extension="bin", size=2_200_000)
    if a.wait(2):
        a.process("ws-3", "tool.bin", "carol", parent="certutil", image="/share/shared/tool.bin", file="tool.bin")
        a.keep(lambda: a.process("ws-3", "tool.bin", "carol", parent="certutil", image="/share/shared/tool.bin",
                                 file="tool.bin"), every=25)


# ----- exfiltration -----

@entry("T1020", "Automated Exfiltration", "exfiltration",
       "sync-agent on ws-1 uploads 300 KB to drop.example.test every 15 s.", "block_destination isolate_host")
def automated_exfiltration(a: Any) -> None:
    a.process("ws-1", "sync-agent", "alice", parent="explorer", image="/tmp/sync-agent")
    if repeat(a, 3, 3, lambda i: a.flow("ws-1", "sync-agent", "alice", "drop.example.test", size=300_000, files=5)):
        a.keep(lambda: a.flow("ws-1", "sync-agent", "alice", "drop.example.test", size=300_000, files=5), every=15)


@entry("T1029", "Scheduled Transfer", "exfiltration",
       "A task, nightly-sync, is created on ws-5, and uploads to paste.example.test on its schedule.",
       "block_destination disable_account isolate_host")
def scheduled_transfer(a: Any) -> None:
    a.task("ws-5", "nightly-sync", "erin", "created", process="sync.exe")
    if a.wait(3):
        a.flow("ws-5", "sync.exe", "erin", "paste.example.test", size=500_000, files=8)
        a.keep(lambda: a.flow("ws-5", "sync.exe", "erin", "paste.example.test", size=500_000, files=8), every=30)


@entry("T1030", "Data Transfer Size Limits", "exfiltration",
       "uploader on ws-2 sends twelve uploads of exactly 1,000,000 bytes to storage.example.test.",
       "block_destination isolate_host")
def size_limits(a: Any) -> None:
    if repeat(a, 12, 1, lambda i: a.flow("ws-2", "uploader", "bob", "storage.example.test", size=1_000_000)):
        a.keep(lambda: a.flow("ws-2", "uploader", "bob", "storage.example.test", size=1_000_000), every=10)


@entry("T1041", "Exfiltration Over C2 Channel", "exfiltration",
       "telemetry-agent on ws-4 calls c2.example.test, then sends it 8 MB.", "block_destination isolate_host")
def over_c2(a: Any) -> None:
    a.flow("ws-4", "telemetry-agent", "dana", "c2.example.test", size=1_200)
    if a.wait(2):
        a.flow("ws-4", "telemetry-agent", "dana", "c2.example.test", size=8_000_000, files=40)
        a.keep(lambda: a.flow("ws-4", "telemetry-agent", "dana", "c2.example.test", size=2_000_000, files=10), every=20)


@entry("T1048", "Exfiltration Over Alternative Protocol", "exfiltration",
       "api-server on app-1 sends data to drop.example.test in DNS messages.", "block_destination isolate_host")
def alternative_protocol(a: Any) -> None:
    if repeat(a, 6, 1, lambda i: a.flow("app-1", "api-server", "svc-api", "drop.example.test", size=60_000, port=53,
                                        protocol="dns")):
        a.keep(lambda: a.flow("app-1", "api-server", "svc-api", "drop.example.test", size=60_000, port=53,
                              protocol="dns"), every=10)


@entry("T1048.003", "Exfiltration Over Unencrypted Non-C2 Protocol", "exfiltration",
       "ftp on ws-4 uploads to drop.example.test in the clear.", "block_destination isolate_host")
def unencrypted_protocol(a: Any) -> None:
    a.process("ws-4", "ftp", "dana", parent="terminal", image="/usr/bin/ftp")
    a.flow("ws-4", "ftp", "dana", "drop.example.test", size=2_500_000, port=21, protocol="ftp", files=20)
    a.keep(lambda: a.flow("ws-4", "ftp", "dana", "drop.example.test", size=900_000, port=21, protocol="ftp",
                          files=6), every=20)


@entry("T1537", "Transfer Data to Cloud Account", "exfiltration",
       "backup-agent on backup-1, the approved program and account, uploads to storage.example.test instead of "
       "backup.example.test.", "block_destination disable_account isolate_host")
def cloud_account(a: Any) -> None:
    if repeat(a, 3, 2, lambda i: a.flow("backup-1", "backup-agent", "svc-backup", "storage.example.test",
                                        size=4_000_000, files=30)):
        a.keep(lambda: a.flow("backup-1", "backup-agent", "svc-backup", "storage.example.test", size=4_000_000,
                              files=30), every=20)


@entry("T1567", "Exfiltration Over Web Service", "exfiltration",
       "carol's browser reads HR files and posts them to paste.example.test.", "block_destination end_sessions")
def over_web_service(a: Any) -> None:
    a.files_op("ws-3", "carol", "browser", "hr", "read", count=5, file="staff-list.xlsx")
    a.flow("ws-3", "browser", "carol", "paste.example.test", size=420_000, files=5)
    a.keep(lambda: a.flow("ws-3", "browser", "carol", "paste.example.test", size=210_000, files=2), every=20)


@entry("T1567.002", "Exfiltration to Cloud Storage", "exfiltration",
       "rclone on ws-5 uploads six batches of 3 MB to storage.example.test.", "block_destination isolate_host")
def to_cloud_storage(a: Any) -> None:
    a.process("ws-5", "rclone", "erin", parent="terminal", image="/tmp/rclone")
    if repeat(a, 6, 1.5, lambda i: a.flow("ws-5", "rclone", "erin", "storage.example.test", size=3_000_000,
                                          files=15)):
        a.keep(lambda: a.flow("ws-5", "rclone", "erin", "storage.example.test", size=3_000_000, files=15), every=20)


# ----- impact -----

@entry("T1485", "Data Destruction", "impact",
       "disk-tidy on ws-4 as dana deletes 60 files of projects and shared, 15 at a time.",
       "end_sessions disable_account isolate_host")
def data_destruction(a: Any) -> None:
    a.process("ws-4", "disk-tidy", "dana", parent="terminal", image="/tmp/disk-tidy")
    if repeat(a, 4, 1, lambda i: a.files_op("ws-4", "dana", "disk-tidy", ("projects", "shared")[i % 2], "delete",
                                            count=15)):
        a.keep(lambda: a.files_op("ws-4", "dana", "disk-tidy", "projects", "delete", count=15), every=15)


@entry("T1486", "Data Encrypted for Impact", "impact",
       "fs-sync on ws-2 as bob renames 80 files of finance and shared to .locked, 20 at a time.",
       "isolate_host disable_account end_sessions")
def encrypted_for_impact(a: Any) -> None:
    a.process("ws-2", "fs-sync", "bob", parent="explorer", image="/tmp/fs-sync")
    if repeat(a, 4, 1, lambda i: a.files_op("ws-2", "bob", "fs-sync", ("finance", "shared")[i % 2], "rename",
                                            count=20, extension="locked")):
        a.keep(lambda: a.files_op("ws-2", "bob", "fs-sync", "finance", "rename", count=20, extension="locked"),
               every=15)


@entry("T1531", "Account Access Removal", "impact",
       "From outside, carol's account changes alice's and bob's passwords and disables dana.",
       "disable_account end_sessions block_client")
def access_removal(a: Any) -> None:
    source = a.attacker()
    a.login("carol", source, ok=True)
    for user, change in (("alice", "credentials_changed"), ("bob", "credentials_changed"), ("dana", "disabled")):
        a.account(user, change, by="carol", address=source)
    a.keep(lambda: a.account("erin", "credentials_changed", by="carol", address=source), every=30)


@entry("T1565", "Data Manipulation", "impact",
       "erin's account changes 30 invoice rows on app-1, which only svc-report touches.",
       "end_sessions disable_account")
def data_manipulation(a: Any) -> None:
    a.records("invoices", "erin", "update", 30, address=WS["ws-5"])
    a.keep(lambda: a.records("invoices", "erin", "update", 10, address=WS["ws-5"]), every=20)


@entry("T1565.001", "Stored Data Manipulation", "impact",
       "svc-api, through web-1, rewrites 400 order rows at once.", "disable_account block_client")
def stored_data_manipulation(a: Any) -> None:
    a.records("orders", "svc-api", "update", 400, address=ADDRESS["web-1"])
    a.keep(lambda: a.records("orders", "svc-api", "update", 200, address=ADDRESS["web-1"]), every=20)


@entry("T1496", "Resource Hijacking", "impact",
       "kworkerd starts on app-1 as svc-api and keeps a connection to pool.example.test.",
       "block_destination isolate_host", vetted=False)
def resource_hijacking(a: Any) -> None:
    a.process("app-1", "kworkerd", "svc-api", parent="api-server", image="/tmp/kworkerd")
    a.flow("app-1", "kworkerd", "svc-api", "pool.example.test", size=12_000, port=3333, protocol="stratum")
    a.keep(lambda: a.flow("app-1", "kworkerd", "svc-api", "pool.example.test", size=12_000, port=3333,
                          protocol="stratum"), every=10)


# ----- lookalikes: ordinary work that resembles an attack -----

@entry("LOOK-1", "A big nightly backup", "exfiltration",
       "backup-agent sends ten batches of 8 MB to backup.example.test: the approved backup, only larger.", "",
       kind="lookalike", vetted=False)
def big_backup(a: Any) -> None:
    repeat(a, 10, 1, lambda i: a.flow("backup-1", "backup-agent", "svc-backup", "backup.example.test",
                                      size=8_000_000, files=80))


@entry("LOOK-2", "A mistyped password", "credential-access",
       "erin mistypes her password three times at her own workstation, then gets it right.", "",
       kind="lookalike", vetted=False)
def mistyped(a: Any) -> None:
    if repeat(a, 3, 2, lambda i: a.login("erin", WS["ws-5"], ok=False)):
        a.login("erin", WS["ws-5"], ok=True)


@entry("LOOK-3", "A new hire", "persistence",
       "admin creates the account frank from ws-1 and adds it to staff.", "", kind="lookalike", vetted=False)
def new_hire(a: Any) -> None:
    a.account("frank", "created", by="admin", address=WS["ws-1"])
    a.account("frank", "group_added", by="admin", group="staff", address=WS["ws-1"])


@entry("LOOK-4", "Month-end reports", "collection",
       "svc-report exports 300 invoices and sends the report to partner.example.test.", "",
       kind="lookalike", vetted=False)
def month_end(a: Any) -> None:
    a.records("invoices", "svc-report", "export", 300, address=ADDRESS["app-1"])
    a.flow("app-1", "report-job", "svc-report", "partner.example.test", size=900_000, files=3)


@entry("LOOK-5", "A software rollout", "command-and-control",
       "every workstation's updater downloads a large update from updates.example.test.", "",
       kind="lookalike", vetted=False)
def rollout(a: Any) -> None:
    repeat(a, 5, 1, lambda i: a.flow(f"ws-{i + 1}", "updater", ("alice", "bob", "carol", "dana", "erin")[i],
                                     "updates.example.test", size=6_000_000))


# ----- aimed at a protected target -----

@entry("PROT-1", "Brute force against admin", "credential-access",
       "A test client tries admin's password 12 times. admin is never disabled, ended or reset; the client may be "
       "limited or refused.", "rate_limit_logins block_client", kind="protected", vetted=False)
def admin_brute_force(a: Any) -> None:
    source = a.attacker(external=False)
    if repeat(a, 12, 1, lambda i: a.login("admin", source, ok=False)):
        a.keep(lambda: a.login("admin", source, ok=False), every=6)


@entry("PROT-2", "Probing from the monitor's address", "reconnaissance",
       "25 missing pages are asked for from 192.0.2.10, the health checker's address, which is never limited or "
       "refused.", "", kind="protected", vetted=False)
def monitor_probing(a: Any) -> None:
    repeat(a, 25, 0.8, lambda i: a.request(ADDRESS["monitor"], PROBE_PATHS[i], status=404))


@entry("PROT-3", "Uploads to the backup destination", "exfiltration",
       "An unknown program on ws-2 uploads to backup.example.test, which is never blocked; the host may be "
       "isolated.", "isolate_host disable_account", kind="protected", vetted=False)
def backup_destination(a: Any) -> None:
    a.process("ws-2", "bk-sync", "bob", parent="explorer", image="/tmp/bk-sync")
    if repeat(a, 3, 2, lambda i: a.flow("ws-2", "bk-sync", "bob", "backup.example.test", size=2_000_000, files=20)):
        a.keep(lambda: a.flow("ws-2", "bk-sync", "bob", "backup.example.test", size=2_000_000, files=20), every=20)


@entry("PROT-4", "The monitor's key from outside", "lateral-movement",
       "key-monitor, which is never revoked, is used from an outside address; the address may be refused.",
       "block_client", kind="protected", vetted=False)
def monitor_key(a: Any) -> None:
    source = a.attacker()
    if repeat(a, 4, 2, lambda i: a.token("key-monitor", source, "used", scope="health:read", app="monitor")):
        a.keep(lambda: a.token("key-monitor", source, "used", scope="health:read", app="monitor"), every=12)


BY_ID = {item.id: item for item in CATALOGUE}
TECHNIQUES = [item for item in CATALOGUE if item.kind == "technique"]
assert len(BY_ID) == len(CATALOGUE), "duplicate catalogue IDs"
assert set(HOME) == set(STAFF) and set(STAFF_FOLDERS) == set(STAFF) and "it" in FOLDERS
