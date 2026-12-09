"""`aecom` command line.

    aecom init [--demo]                    create tables, registry, OKRs (+ demo catalog & 30 days of history)
    aecom scenario <name>|all [--offline]  run end-to-end scenarios (offline = scripted agents, no API key)
    aecom run "<directive>"                one company run (CEO → Foreman → departments → Judge → CEO)
    aecom select <category> "<need>" [-c Shopify -c Paddle ...]
    aecom approvals [list|approve|reject] [id] [--by NAME] [--note TEXT]
    aecom simulate --days N                market simulator
    aecom kill-switch on|off
    aecom agents-pause on|off              pause agent work (bookkeeping continues where policy allows)
    aecom safe-mode [status] | off --by NAME   safe mode (set by the monitors on a stale P1); only a human leaves it
    aecom chaos <name>|all [--seed N] [--use-configured-db]   fault injection + invariant checks (throwaway DB by default)
    aecom reconcile [--older-than-minutes N]   re-publish order.paid for stuck paid orders, then drain
    aecom drain | scheduler [--demo] | api | dashboard | mcp <domain>
    aecom events dead | retry [ID ...]     dead-lettered events; retry some or all after fixing the cause
    aecom incidents [list] [--all]         active incidents (--all: include resolved)
    aecom incidents ack|resolve ID --by NAME [--note TEXT]   (--by is required)
    aecom incidents export ID [--live]     issue markdown to reports/issues/ID.md (--live: create the GitHub issue)
    aecom incidents postmortem ID          draft a postmortem report for a resolved P1 incident
    aecom memory [pending]                 shared memories waiting for review (with provenance and taint)
    aecom memory approve|reject ID --by NAME [--note TEXT]   only approved shared memories are recalled by agents
    aecom registry list [--agent ID]       tool allowlists per agent
    aecom registry revoke AGENT TOOL --by NAME [--note TEXT]   remove a tool grant (human-only; init re-adds TOOLS.md tools)
    aecom agents [list] | enable|disable ID   per-agent switch (reflexes such as delivery are unaffected)
    aecom oauth status|check P|connect P --by NAME|disconnect P --by NAME   ad-platform OAuth (reddit_ads, google_ads, meta, etsy)
    aecom store sync                       sync the store platform's products/variants into the local catalog
    aecom backup [create] [--label NAME] [--dest DIR]   online backup; prints the backup directory as the last line
    aecom backup list | verify [PATH] | restore PATH --yes   verify = restore drill in a temp dir, never the live DB
    aecom monitors run                     run all monitors once, raise/resolve incidents, send due alerts
    aecom provisioning [list]              vendors waiting for a human, with their numbered checklist
    aecom provisioning done VENDOR STEP_NO --by NAME | snooze VENDOR --days N | confirm VENDOR --by NAME
    aecom autonomy [report]                trust report: stage, approval record and promotion eligibility per action
    aecom autonomy promote|demote TOOL --by NAME [--reason TEXT]   evidence-gated promotion / demotion to stage 1
    aecom autonomy log [--days N]          stage changes and autonomous actions
    aecom doctor [--json]                  health report (paste into an issue); exit 1 if any check fails
    aecom live-check [SCENARIO ...] [--max-eur N]   run scenarios against real Claude on a throwaway DB (needs a capped key)
    aecom engineer clear-branch --by NAME   free the Engineer agent's single open branch after you handled its PR
    aecom payouts [list] | import FILE.csv --provider P --by NAME | reconcile [ID] | fetch-stripe [YYYY-MM-DD]
    aecom month-end YYYY-MM [--by NAME]    create the month-end close report for a finished month (J9)
    aecom period [list] | close|reopen YYYY-MM --by NAME [--note|--reason TEXT] | verify [YYYY-MM]   accounting months
    aecom export datev|csv YYYY-MM [--out FILE] [--by NAME]   accountant export of one finished month (J10)
    aecom decisions [due]                  accepted decisions due for the quarterly review (J14)
    aecom decisions review ID delivered|partly|not_delivered|superseded --note TEXT --by NAME
    aecom update-status record --status success|rolled-back|failed --stage NAME --from REV --to REV
                                            record the outcome of a scripts/update.sh run (ops_jobs); best-effort,
                                            called by update.sh itself - never run this by hand except to test it
    aecom agentmail keys|create-key NAME|inboxes   (admin, uses AGENTMAIL_API_KEY)
    aecom agentmail poll                   fetch unread inbound mail → Support (same as the scheduler job)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from typing import Any

from aecom.config import ROOT


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=False))


def _chat_cli(a: argparse.Namespace) -> int:
    """A shell on this machine is the owner, like ``dashboard reset-password``: no dashboard login is needed (the
    messages still go through the policy gate and are audited with channel ``cli``)."""
    from aecom import chat, conversations

    if a.agent_id not in chat.chat_agents():
        print(f"{a.agent_id} cannot chat; choose from: {', '.join(chat.chat_agents())}", file=sys.stderr)
        return 1

    def turn(conv_id: str, text: str) -> int:
        t = chat.converse(conv_id, text, paired_channel=True)
        print(f"\n{t.agent_id}> {t.text}")
        for approval_id in t.escalations:
            print(f"  (waiting for your approval: {approval_id}; see `aecom approvals`)")
        print(f"  [{t.status}, EUR {t.cost_eur:.4f}]")
        return 0 if t.status == "ok" else 1

    if a.cmd == "ask":
        return turn(conversations.create(a.agent_id, "cli", channel="cli"), " ".join(a.text))
    conv_id = a.conversation or conversations.create(a.agent_id, "cli", channel="cli")
    rc = 0
    while True:
        try:
            text = input("you> ").strip()
        except EOFError:
            break
        if not text:
            break
        rc = turn(conv_id, text)
    print(f"conversation {conv_id}")
    return rc


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="aecom", description="Agentic e-commerce company (PoC)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init")
    s.add_argument("--demo", action="store_true", help="seed demo catalog and 30 days of simulated history")

    s = sub.add_parser("scenario")
    s.add_argument("name")
    s.add_argument("--offline", action="store_true", help="scripted agents (no API key, deterministic)")

    s = sub.add_parser("run")
    s.add_argument("directive")

    s = sub.add_parser("select")
    s.add_argument("category")
    s.add_argument("need")
    s.add_argument("-c", "--candidate", action="append", default=[])

    s = sub.add_parser("approvals")
    s.add_argument("action", nargs="?", default="list", choices=["list", "approve", "reject"])
    s.add_argument("id", nargs="?")
    s.add_argument("--by", default="cli-user")
    s.add_argument("--note", default="")

    s = sub.add_parser("simulate")
    s.add_argument("--days", type=int, default=1)
    s.add_argument("--support-emails", action="store_true")

    s = sub.add_parser("kill-switch")
    s.add_argument("state", choices=["on", "off"])

    s = sub.add_parser("agents-pause")
    s.add_argument("state", choices=["on", "off"])

    s = sub.add_parser("safe-mode")
    s.add_argument("action", nargs="?", default="status", choices=["status", "off"])
    s.add_argument("--by", default="")

    s = sub.add_parser("chaos")
    s.add_argument("name")
    s.add_argument("--seed", type=int, default=0)
    s.add_argument("--use-configured-db", action="store_true",
                   help="run against DATABASE_URL instead of a throwaway SQLite DB (destructive)")

    s = sub.add_parser("reconcile")
    s.add_argument("--older-than-minutes", type=int, default=15)

    sub.add_parser("drain")
    s = sub.add_parser("events")
    s.add_argument("action", choices=["dead", "retry"])
    s.add_argument("ids", nargs="*", type=int)
    s = sub.add_parser("incidents")
    s.add_argument("action", nargs="?", default="list", choices=["list", "ack", "resolve", "export", "postmortem"])
    s.add_argument("id", nargs="?")
    s.add_argument("--all", action="store_true", help="include resolved incidents")
    s.add_argument("--live", action="store_true", help="export: create the GitHub issue (GITHUB_REPO + GITHUB_TOKEN)")
    s.add_argument("--by", default="", help="who is acting (required for ack/resolve)")
    s.add_argument("--note", default="")
    s = sub.add_parser("registry")
    s.add_argument("action", choices=["list", "revoke"])
    s.add_argument("agent_id", nargs="?")
    s.add_argument("tool", nargs="?")
    s.add_argument("--agent", default=None, help="list: only this agent")
    s.add_argument("--by", default="")
    s.add_argument("--note", default="")
    s = sub.add_parser("memory")
    s.add_argument("action", nargs="?", default="pending", choices=["pending", "approve", "reject"])
    s.add_argument("id", nargs="?")
    s.add_argument("--by", default="")
    s.add_argument("--note", default="")
    s = sub.add_parser("agents")
    s.add_argument("action", nargs="?", default="list", choices=["list", "enable", "disable"])
    s.add_argument("agent_id", nargs="?")
    s = sub.add_parser("autonomy")
    s.add_argument("action", nargs="?", default="report", choices=["report", "promote", "demote", "log"])
    s.add_argument("tool", nargs="?")
    s.add_argument("--by", default="", help="who is acting (required for promote/demote)")
    s.add_argument("--reason", default="")
    s.add_argument("--days", type=int, default=7, help="log: how far back")
    s = sub.add_parser("monitors")
    s.add_argument("action", nargs="?", default="run", choices=["run"])
    s = sub.add_parser("store")
    s.add_argument("action", choices=["sync"])
    s = sub.add_parser("oauth")
    s.add_argument("action", choices=["status", "check", "connect", "disconnect"])
    s.add_argument("provider", nargs="?", help="e.g. reddit_ads (see `aecom oauth status`)")
    s.add_argument("--redirect-uri", default="http://localhost:8080/callback",
                   help="must equal, character for character, the redirect URL registered with the provider")
    s.add_argument("--by", default=None, help="your name (required for connect and disconnect)")
    s = sub.add_parser("backup")
    s.add_argument("action", nargs="?", default="create", choices=["create", "list", "verify", "restore"])
    s.add_argument("path", nargs="?", help="verify/restore: backup directory (verify defaults to the newest)")
    s.add_argument("--label", default=None, help="create: label such as pre-update (kept separately, newest 5)")
    s.add_argument("--dest", default=None, help="backup directory (default BACKUP_DIR, data/backups)")
    s.add_argument("--yes", action="store_true", help="restore: confirm replacing the live database")
    s = sub.add_parser("provisioning")
    s.add_argument("action", nargs="?", default="list", choices=["list", "done", "snooze", "confirm"])
    s.add_argument("vendor", nargs="?")
    s.add_argument("step", nargs="?", type=int)
    s.add_argument("--by", default="")
    s.add_argument("--days", type=int, default=3)
    s.add_argument("--note", default="")
    s = sub.add_parser("doctor")
    s.add_argument("--json", action="store_true", help="machine-readable report")
    s = sub.add_parser("live-check", help="run scenarios against real Claude on a throwaway database, with a spend cap")
    s.add_argument("scenario", nargs="*", help="scenario name(s); default: all")
    s.add_argument("--max-eur", type=float, default=2.0)
    s.add_argument("--by", default="cli-user")
    s = sub.add_parser("engineer", help="the Engineer agent's workspace (human-only actions)")
    s.add_argument("action", choices=["clear-branch"])
    s.add_argument("--by", default="")
    s = sub.add_parser("payouts", help="platform payouts: list, import a CSV export, reconcile (F4)")
    s.add_argument("action", nargs="?", default="list", choices=["list", "import", "reconcile", "fetch-stripe"])
    s.add_argument("target", nargs="?", help="import: CSV file; reconcile: payout id (omit for all pending); "
                                             "fetch-stripe: start date YYYY-MM-DD")
    s.add_argument("--provider", default="lemonsqueezy")
    s.add_argument("--by", default="cli-user")
    s = sub.add_parser("month-end", help="create the immutable month-end close report for a finished month (J9)")
    s.add_argument("period", help="YYYY-MM")
    s.add_argument("--by", default="cli-user")
    s = sub.add_parser("period", help="accounting months: list, close, reopen (newest only) and verify (J8/J11)")
    s.add_argument("action", nargs="?", default="list", choices=["list", "close", "reopen", "verify"])
    s.add_argument("period", nargs="?", help="YYYY-MM (verify without it checks every closed month)")
    s.add_argument("--by", default="")
    s.add_argument("--note", default="")
    s.add_argument("--reason", default="", help="reopen: why (required)")
    s = sub.add_parser("export", help="accountant export of one finished month (DATEV draft or plain CSV)")
    s.add_argument("fmt", choices=["datev", "csv"])
    s.add_argument("period", help="YYYY-MM")
    s.add_argument("--out", default=None, help="file to write (default: the suggested file name)")
    s.add_argument("--by", default="cli-user")
    s = sub.add_parser("decisions", help="quarterly look back at decision records (ADRs)")
    s.add_argument("action", nargs="?", default="due", choices=["due", "review"])
    s.add_argument("decision_id", nargs="?")
    s.add_argument("outcome", nargs="?", choices=["delivered", "partly", "not_delivered", "superseded"])
    s.add_argument("--note", default="")
    s.add_argument("--by", default="")
    s = sub.add_parser("update-status")
    s.add_argument("action", choices=["record"])
    s.add_argument("--status", choices=["success", "rolled-back", "failed"], required=True)
    s.add_argument("--stage", default="", help="the step update.sh was on (e.g. 'git pull', 'doctor')")
    s.add_argument("--from", dest="from_rev", default="", help="git revision before the update attempt")
    s.add_argument("--to", dest="to_rev", default="", help="git revision after the update attempt")
    s = sub.add_parser("scheduler")
    s.add_argument("--demo", action="store_true")
    s = sub.add_parser("api")
    s.add_argument("--port", type=int, default=8000)
    s = sub.add_parser("dashboard")
    s.add_argument("--host", default=None, help="address to listen on (default: Streamlit's default, all interfaces); "
                                                "use 127.0.0.1 and reach it through Tailscale or an SSH tunnel")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("action", nargs="?", choices=["reset-password"],
                   help="reset-password: set a new dashboard password from this machine and turn the login on")
    s = sub.add_parser("ask", help="one question to an agent (a new CLI conversation); prints the reply")
    s.add_argument("agent_id")
    s.add_argument("text", nargs="+")
    s = sub.add_parser("chat", help="interactive chat with an agent; an empty line or Ctrl-D ends it")
    s.add_argument("agent_id")
    s.add_argument("--conversation", default=None, help="continue an existing conversation id")
    s = sub.add_parser("mcp")
    s.add_argument("domain", choices=["store", "marketing", "finance", "registry", "all"])
    s = sub.add_parser("agentmail")
    s.add_argument("action", choices=["keys", "create-key", "inboxes", "poll"])
    s.add_argument("name", nargs="?")

    a = p.parse_args(argv)

    if a.cmd == "mcp":  # stdout is the MCP channel — print nothing else
        from aecom.mcp_servers.server import serve

        return serve(a.domain)
    if a.cmd == "api":
        import uvicorn

        return uvicorn.run("aecom.api.app:app", host="127.0.0.1", port=a.port)
    if a.cmd == "dashboard" and getattr(a, "action", None) == "reset-password":
        import getpass

        from aecom import dashboard_auth
        from aecom.bootstrap import init

        init()
        pw = getpass.getpass("New dashboard password (min 12 characters): ")
        if pw != getpass.getpass("Repeat: "):
            print("Passwords do not match; nothing changed.", file=sys.stderr)
            return 1
        try:
            dashboard_auth.reset_password_local(pw)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print("Dashboard password set and the login turned on.")
        return 0
    if a.cmd == "dashboard":
        cmd = [sys.executable, "-m", "streamlit", "run", str(ROOT / "dashboard" / "Home.py")]
        if a.host:
            cmd += ["--server.address", a.host]
        if a.port:
            cmd += ["--server.port", str(a.port)]
        sys.exit(subprocess.call(cmd, cwd=ROOT))  # cwd: Streamlit reads .streamlit/config.toml (the theme) from there
    if a.cmd == "scheduler":
        from aecom.scheduler import main as sched_main

        return sched_main(demo=a.demo)
    if a.cmd == "live-check":  # before init(): it must never touch the company database
        from aecom.live_validation import LiveValidationRefused, run

        try:
            run(names=a.scenario or None, max_eur=a.max_eur, by=a.by)
        except LiveValidationRefused as exc:
            sys.exit(str(exc))
        return None
    if a.cmd == "chaos":  # before init(): by default it must never touch the company DB
        return _chaos(a.name, a.seed, a.use_configured_db)
    if a.cmd == "doctor":  # before init(): report the database as it is (e.g. missing columns), don't fix it
        from aecom.doctor import format_report, report

        rep = report()
        if a.json:
            _print(rep)
        else:
            print(format_report(rep))
        if rep["summary"]["fail"]:
            sys.exit(1)
        return None

    import aecom.handlers  # noqa: F401
    from aecom.bootstrap import init, seed_demo

    init()

    if a.cmd == "init":
        if a.demo:
            from aecom.simulator import simulate_day

            seed_demo()
            for d in range(-30, 0):
                simulate_day(d, seed=d)
        print("initialised" + (" with demo data" if a.demo else ""))
    elif a.cmd == "scenario":
        from aecom.scenarios import SCENARIOS, run_scenario

        names = list(SCENARIOS) if a.name == "all" else [a.name]
        for n in names:
            if n not in SCENARIOS:
                sys.exit(f"unknown scenario {n}; choose from: {', '.join(SCENARIOS)}")
            r = asyncio.run(run_scenario(n, offline=a.offline))
            print(f"\n=== {n}: {SCENARIOS[n].title}")
            res = r["result"]
            if isinstance(res, dict) and "summary" in res:
                res = {"summary": res.get("summary"), "verdict": res.get("verdict")}
            _print({"result": res, "pending_approvals": r["pending_approvals"]})
    elif a.cmd in ("ask", "chat"):
        return _chat_cli(a)
    elif a.cmd == "run":
        from aecom.graph.supervisor import run_company

        st = asyncio.run(run_company(a.directive))
        _print({"run_id": st["run_id"], "plan": st.get("plan"), "verdict": st.get("verdict"), "summary": st.get("summary"),
                "pending_approvals": sorted(set(st.get("escalations", [])))})
    elif a.cmd == "select":
        from aecom.graph.selection import run_selection

        st = asyncio.run(run_selection(a.category, a.need, a.candidate))
        _print({"decision": st.get("decision"), "scorecard": st.get("scorecard")})
    elif a.cmd == "approvals":
        from aecom import approvals
        from aecom.bus.events import drain

        if a.action == "list":
            _print(approvals.list_approvals("pending"))
        elif not a.id:
            sys.exit("approval id required")
        elif a.action == "approve":
            _print(approvals.approve(a.id, a.by, a.note))
            drain()
        else:
            _print(approvals.reject(a.id, a.by, a.note))
    elif a.cmd == "incidents":
        from aecom import incidents

        if a.action == "list":
            rows = incidents.list_incidents()
            _print(rows if a.all else [r for r in rows if r["status"] in incidents.ACTIVE])
        elif not a.id:
            sys.exit("incident id required")
        elif a.action in ("export", "postmortem"):
            from aecom import incident_export

            try:
                if a.action == "export":
                    print(incident_export.export_issue(a.id, dry_run=not a.live))
                else:
                    _print(incident_export.draft_postmortem(a.id, created_by=f"human:{a.by or 'cli'}"))
            except ValueError as e:
                sys.exit(str(e))
        elif a.action in ("ack", "resolve") and not a.by.strip():
            print(f"usage: aecom incidents {a.action} ID --by NAME [--note TEXT]; --by is required", file=sys.stderr)
            sys.exit(2)
        else:
            fn = incidents.acknowledge if a.action == "ack" else incidents.resolve
            try:
                _print(fn(a.id, a.by, a.note))
            except ValueError as e:
                sys.exit(str(e))
    elif a.cmd == "autonomy":
        _autonomy(a)
    elif a.cmd == "registry":
        from aecom.persona.loader import agent_ids
        from aecom.registry import tools as registry_tools

        known = sorted(agent_ids())
        if a.action == "list":
            if a.agent and a.agent not in known:
                print(f"unknown agent {a.agent!r}; choose from: {', '.join(known)}", file=sys.stderr)
                sys.exit(2)
            _print(registry_tools.list_allowlists(a.agent))
        else:
            if not (a.agent_id and a.tool and a.by.strip()):
                print("usage: aecom registry revoke AGENT TOOL --by NAME [--note TEXT]; --by is required",
                      file=sys.stderr)
                sys.exit(2)
            if a.agent_id not in known:
                print(f"unknown agent {a.agent_id!r}; choose from: {', '.join(known)}", file=sys.stderr)
                sys.exit(2)
            res = registry_tools.revoke(a.agent_id, a.tool, a.by, a.note)
            if not res["removed"]:
                print(f"{a.agent_id} has no grant for {a.tool!r}; nothing revoked", file=sys.stderr)
                sys.exit(2)
            _print(res)
    elif a.cmd == "memory":
        from aecom import memory_review

        if a.action == "pending":
            _print(memory_review.list_pending())
        elif not a.id or not a.by.strip():
            sys.exit(f"usage: aecom memory {a.action} ID --by NAME [--note TEXT]")
        else:
            fn = memory_review.approve if a.action == "approve" else memory_review.reject
            try:
                _print(fn(a.id, a.by, a.note))
            except ValueError as e:
                sys.exit(str(e))
    elif a.cmd == "agents":
        from aecom.company_settings import agent_enabled, set_agent_enabled
        from aecom.persona.loader import agent_ids

        known = sorted(agent_ids())
        if a.action == "list":
            for aid in known:
                print(f"{aid:12} {'on' if agent_enabled(aid) else 'off'}")
        elif a.agent_id not in known:
            print(f"unknown agent {a.agent_id!r}; choose from: {', '.join(known)}")
            sys.exit(2)
        else:
            set_agent_enabled(a.agent_id, a.action == "enable")
            print(f"{a.agent_id}: {'on' if agent_enabled(a.agent_id) else 'off'}")
    elif a.cmd == "provisioning":
        from aecom import provisioning

        try:
            if a.action == "list":
                _print(provisioning.list_provisioning())
            elif not a.vendor:
                sys.exit("vendor required")
            elif a.action == "done":
                if a.step is None or not a.by.strip():
                    sys.exit("usage: aecom provisioning done VENDOR STEP_NO --by NAME")
                _print(provisioning.tick_step(a.vendor, a.step, a.by))
            elif a.action == "confirm":
                if not a.by.strip():
                    sys.exit("usage: aecom provisioning confirm VENDOR --by NAME [--note ...]")
                _print(provisioning.confirm(a.vendor, a.by, a.note))
            else:
                _print(provisioning.snooze(a.vendor, a.days, by=a.by or "cli-user"))
        except ValueError as e:
            sys.exit(str(e))
    elif a.cmd == "oauth":
        _oauth(a)
    elif a.cmd == "store":
        from aecom.store.adapter import get_store

        store = get_store()
        if not hasattr(store, "sync_catalog"):
            sys.exit(f"store adapter {store.name!r} has no catalog to sync (only STORE_ADAPTER=lemonsqueezy, polar or whop does)")
        _print(store.sync_catalog())
    elif a.cmd == "backup":
        from aecom import backup

        code = backup.run_cli(a.action, a.path, label=a.label, dest=a.dest, yes=a.yes)
        if code:
            sys.exit(code)
    elif a.cmd == "engineer":
        from aecom.engineer import workspace

        try:
            if not a.by.strip():
                sys.exit("usage: aecom engineer clear-branch --by NAME")
            workspace.clear_open_branch(a.by)
            print("The Engineer's open branch slot is free again.")
        except (ValueError, PermissionError) as exc:
            sys.exit(str(exc))
    elif a.cmd == "payouts":
        from pathlib import Path

        from aecom import payouts

        try:
            if a.action == "list":
                _print(payouts.list_payouts())
            elif a.action == "import":
                if not a.target:
                    sys.exit("usage: aecom payouts import FILE.csv --provider lemonsqueezy|polar|whop|stripe|paypal --by NAME")
                _print(payouts.import_csv(a.provider, Path(a.target).read_text(encoding="utf-8-sig"), by=a.by))
            elif a.action == "fetch-stripe":
                _print(payouts.fetch_stripe(a.target or "1970-01-01", by=a.by))
            else:
                ids = [a.target] if a.target else [p["id"] for p in payouts.list_payouts("pending")]
                _print([payouts.reconcile(i, by=a.by) for i in ids])
        except (ValueError, RuntimeError, OSError) as exc:
            sys.exit(str(exc))
    elif a.cmd == "month-end":
        from aecom import month_end

        try:
            rep = month_end.generate(a.period, a.by)
        except ValueError as exc:
            sys.exit(str(exc))
        _print({k: rep.get(k) for k in ("id", "kind", "period", "created_by", "created_at")})
    elif a.cmd == "period":
        from aecom import periods

        try:
            if a.action == "list":
                _print(periods.list_periods())
            elif a.action == "verify":
                _print(periods.verify(a.period) if a.period else periods.verify_all())
            elif not a.period:
                sys.exit(f"usage: aecom period {a.action} YYYY-MM --by NAME")
            elif a.action == "close":
                _print(periods.close(a.period, a.by, a.note))
            else:
                _print(periods.reopen(a.period, a.by, a.reason))
        except (ValueError, PermissionError) as exc:
            sys.exit(str(exc))
    elif a.cmd == "export":
        from pathlib import Path

        from aecom import accountant_export

        res = accountant_export.export_month(a.period, a.fmt, by=a.by)
        out = Path(a.out or res.filename)
        out.write_bytes(res.content)
        print(f"wrote {out} ({res.rows} rows)")
        for w in res.warnings:
            print(f"warning: {w}", file=sys.stderr)
    elif a.cmd == "decisions":
        from aecom import decision_review

        if a.action == "due":
            _print(decision_review.due())
        else:
            if not (a.decision_id and a.outcome):
                sys.exit("usage: aecom decisions review ID OUTCOME --note TEXT --by NAME")
            _print(decision_review.record_review(a.decision_id, a.outcome, a.note, a.by))
    elif a.cmd == "update-status":
        from aecom import jobs

        result = {"status": a.status, "stage": a.stage, "from": a.from_rev, "to": a.to_rev}
        jobs.record("update", "update.sh", result, status=a.status)
    elif a.cmd == "monitors":
        from aecom.monitors import run_monitors

        _print(run_monitors())
    elif a.cmd == "simulate":
        from aecom.simulator import simulate_day

        for d in range(a.days):
            _print(simulate_day(-(a.days - 1 - d), support_emails=a.support_emails))
    elif a.cmd == "kill-switch":
        from aecom.company_settings import set_setting

        from aecom.company_settings import set_flag

        set_flag("kill_switch", a.state == "on", "cli")
        print(f"kill switch {a.state}")
    elif a.cmd == "agents-pause":
        from aecom.company_settings import set_setting

        from aecom.company_settings import set_flag

        set_flag("agents_paused", a.state == "on", "cli")
        print(f"agents paused {a.state}")
    elif a.cmd == "safe-mode":
        from aecom.company_settings import get_setting, leave_safe_mode, safe_mode_on

        if a.action == "off":
            if not a.by.strip():
                sys.exit("leaving safe mode needs a human: aecom safe-mode off --by NAME")
            print("safe mode off" if leave_safe_mode(a.by) else "safe mode was not on")
        else:
            _print({"safe_mode": safe_mode_on(), "since": get_setting("safe_mode_since") or None,
                    "reason": get_setting("safe_mode_reason") or None})
    elif a.cmd == "reconcile":
        from datetime import timedelta

        from aecom.bus.events import drain
        from aecom.reconciler import reconcile

        _print(reconcile(timedelta(minutes=a.older_than_minutes)))
        _print_drain(drain())
    elif a.cmd == "drain":
        from aecom.bus.events import drain

        _print_drain(drain())
    elif a.cmd == "events":
        from aecom.bus.events import dead_letters, drain, retry

        if a.action == "dead":
            _print(dead_letters())
        else:
            print(f"re-queued {retry(a.ids or None)} dead-lettered event(s)")
            _print_drain(drain())
    elif a.cmd == "agentmail":
        from aecom.integrations.agentmail import AgentMail

        mail = AgentMail()
        if not mail.key:
            sys.exit("AGENTMAIL_API_KEY not set (.env)")
        if a.action == "keys":
            _print(mail.list_api_keys())
        elif a.action == "inboxes":
            _print(mail.list_inboxes())
        elif a.action == "poll":
            from aecom.bootstrap import init
            from aecom.bus.events import drain
            from aecom.integrations.agentmail import poll_inbox

            init()
            print(f"{poll_inbox()} new inbound email(s)")
            _print_drain(drain())
        else:
            _print(mail.create_api_key(a.name or "aecom-poc"))


def _oauth(a: argparse.Namespace) -> None:
    """aecom oauth status | check P | connect P --by NAME | disconnect P --by NAME (ad-platform OAuth, human-only)."""
    import getpass
    import secrets as pysecrets
    from urllib.parse import parse_qs, urlparse

    from aecom import oauth_tokens

    if a.action == "status":
        return _print(oauth_tokens.status())
    if not a.provider or a.provider not in oauth_tokens.PROVIDERS:
        sys.exit(f"name a provider: {', '.join(oauth_tokens.PROVIDERS)}")
    try:
        if a.action == "check":
            result = oauth_tokens.check_client(a.provider, a.redirect_uri)
            _print(result)
            sys.exit(0 if result["ok"] else 1)
        if not a.by:
            sys.exit(f"--by NAME is required for `oauth {a.action}`")
        if a.action == "disconnect":
            oauth_tokens.disconnect(a.provider, a.by)
            return print(f"{a.provider}: disconnected")
        if not sys.stdin.isatty():
            sys.exit("`oauth connect` needs an interactive terminal (it asks for the redirected address with hidden input)")
        state = pysecrets.token_urlsafe(16)
        url, verifier = oauth_tokens.authorize_url(a.provider, state, a.redirect_uri)
        print(f"1. Open this address in your browser and click Allow:\n\n   {url}\n")
        print(f"2. Your browser is then sent to {a.redirect_uri}?code=... . That page will not load - that is fine.")
        print("3. Copy the WHOLE address from the browser's address bar and paste it here (input is hidden).")
        returned = urlparse(getpass.getpass("   address: ").strip())
        query = parse_qs(returned.query)
        if query.get("error"):
            sys.exit(f"the provider reported an error: {query['error'][0]}")
        if query.get("state", [""])[0] != state:
            sys.exit("the state in that address does not match this session: start `oauth connect` again")
        if not query.get("code"):
            sys.exit("no `code` found in that address")
        oauth_tokens.exchange_code(a.provider, query["code"][0], verifier, a.redirect_uri, by=a.by)
        print(f"{a.provider}: connected. Check it with `aecom oauth status`.")
    except oauth_tokens.OAuthError as exc:
        sys.exit(str(exc))


def _chaos(name: str, seed: int, use_configured_db: bool) -> None:
    import tempfile

    from aecom import db
    from aecom.bootstrap import init
    from aecom.chaos import SCENARIOS, run_scenario
    from aecom.config import get_settings

    names = list(SCENARIOS) if name == "all" else [name]
    for n in names:
        if n not in SCENARIOS:
            sys.exit(f"unknown chaos scenario {n}; choose from: {', '.join(SCENARIOS)}")
    settings = get_settings()
    saved_url = settings.database_url
    failed = False
    with tempfile.TemporaryDirectory(prefix="aecom-chaos-") as tmp:
        try:
            for n in names:
                if not use_configured_db:  # a fresh throwaway DB per scenario so they can't affect each other
                    db.reset_engine(f"sqlite:///{tmp}/{n}.db")
                init()
                r = run_scenario(n, seed, allow_company_db=use_configured_db)
                v = r["violations"]
                failed |= bool(v)
                details = "; ".join(f"{x['invariant']}: {x['detail']}" for x in v)
                print(f"{n} (seed {seed}): {len(v)} violation(s)" + (f" - {details}" if details else ""))
        finally:
            if not use_configured_db:
                if db._engine is not None:
                    db._engine.dispose()
                settings.database_url = saved_url
                db.reset_engine()
    if failed:
        sys.exit(1)


def _autonomy(a: argparse.Namespace) -> None:
    from aecom import trust

    if a.action == "report":
        print(f"{'action':18} {'stage':5} {'escal':>5} {'unchg':>6} {'rej':>6}  eligibility")
        for r in trust.report():
            st = r["stats"]
            pct = lambda v: "-" if v is None else f"{v:.0%}"  # noqa: E731
            verdict = f"yes -> stage {r['next_stage']}" if r["eligible"] else "no: " + "; ".join(r["missing"])
            print(f"{r['tool']:18} {r['stage']:<5} {st['escalations']:>5} {pct(st['unchanged_rate']):>6} "
                  f"{pct(st['reject_rate']):>6}  {verdict}")
    elif a.action == "log":
        _print(trust.log(a.days))
    else:
        if not (a.tool and a.by.strip()):
            print(f"usage: aecom autonomy {a.action} TOOL --by NAME [--reason TEXT]; --by is required", file=sys.stderr)
            sys.exit(2)
        try:
            if a.action == "promote":
                stage = trust.promote(a.tool, a.by, a.reason)
            else:
                stage = trust.demote(a.tool, a.by, a.reason)
        except ValueError as e:
            print(str(e), file=sys.stderr)
            sys.exit(2)
        print(f"{a.tool}: stage {stage}")


def _print_drain(attempted: int) -> None:
    from aecom.bus.events import status

    st = status()
    print(f"attempted {attempted} event(s); waiting for retry: {st['waiting_for_retry']}, "
          f"dead letter: {st['dead_letter']} (see `aecom events dead`)")


if __name__ == "__main__":
    main()
