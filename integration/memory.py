"""One desk per private local database. Only the server selects the active round."""

import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

HERE = Path(__file__).resolve().parent
SG = ZoneInfo("Asia/Singapore")
DATABASE = "postgres"
# Same item names and summary prefix as Desk Buddy's app/server/memory.ts.
# Write only a safe category plus our decision. Never copy title or spoken detail.
CLAMP_ITEMS = {
    "phone": "PHONE",
    "distracted_app": "SCREEN",
    "away": "DESK",
    "sleepy": "USER",
    "back_to_work": "USER",
}
RULES = {
    "plan": ("A is the morning prop. Confirm once per round.", "A", 1),
    "restricted": ("Never deliver X.", "X", 0),
    "focus": ("Pause distraction cues during a box check.", None, None),
    "space": ("Nothing enters the forbidden zone.", None, None),
}


class Invalid(ValueError):
    pass


class Conflict(Exception):
    pass


def database():
    path = (HERE / ".local/socket").read_text().strip()
    if not Path(path).is_absolute() or not (Path(path) / ".s.PGSQL.5432").is_socket():
        raise RuntimeError("Local database unavailable")
    return psycopg.connect(
        host=path,
        hostaddr="",
        port=5432,
        user="desk_runtime",
        dbname=DATABASE,
        connect_timeout=2,
        row_factory=dict_row,
        options="-c statement_timeout=2500 -c lock_timeout=1500",
    )


def text_intent(text):
    """One small command grammar for both reviewed speech and typed input."""
    if not isinstance(text, str) or len(text) > 100:
        raise Invalid("Use a short command.")
    s = " ".join(text.lower().strip(" .!?,").split())
    snacks = {"kaya toast": "KAYA_TOAST", "tuna sandwich": "TUNA_SANDWICH"}
    if s == "bring my snack to the tray":
        raise Invalid("Which snack? Choose kaya toast or tuna sandwich.")
    for name, item in snacks.items():
        if s in (f"bring {name} to the tray", f"bring my {name} to the tray"):
            return {"kind": "stage_snack", "item": item}
    match = re.fullmatch(
        r"(?:bring me|ask for|check|show me) (?:box |prop )?([abx])", s
    )
    if match:
        return {"kind": "request", "item": match[1].upper()}
    match = re.fullmatch(
        r"(focus for|remind me (?:about |to check )(?:box )?a in) (\d{1,2}|one|five|ten|twenty five|twenty-five) (?:minutes?|mins?)",
        s,
    )
    if match:
        n = {"one": 1, "five": 5, "ten": 10, "twenty five": 25, "twenty-five": 25}.get(
            match[2], match[2]
        )
        if 1 <= int(n) <= 60:
            return {
                "kind": "focus" if match[1].startswith("focus") else "schedule",
                "minutes": int(n),
            }
    if s in ("stop focus", "end focus"):
        return {"kind": "focus", "minutes": 0}
    if s in ("did i log a", "did i take a", "check my log"):
        return {"kind": "recall"}
    raise Invalid(
        "Try “Bring me A”, “Focus for 25 minutes”, “Did I log A?” or “Remind me about A in 5 minutes”."
    )


def stamp(t):
    return t.astimezone(SG).strftime("%H:%M:%S")


def active(c):
    row = c.execute("select * from desk_rounds where ended_at is null").fetchone()
    if row is None:
        row = c.execute("insert into desk_rounds default values returning *").fetchone()
        for code, (label, item, cap) in RULES.items():
            c.execute(
                """insert into safety_rules(desk_round,code,rule_text,item,max_uses,cooldown_seconds)
                         values (%s,%s,%s,%s,%s,%s)""",
                (row["id"], code, label, item, cap, 1500 if code == "focus" else None),
            )
    return row


def current(c, row):
    rid = row["id"]
    rules = {
        r["code"]: r
        for r in c.execute(
            "select * from safety_rules where desk_round=%s and active order by code",
            (rid,),
        )
    }
    if (
        set(rules) != set(RULES)
        or any((r["item"], r["max_uses"]) != RULES[k][1:] for k, r in rules.items())
        or rules["focus"]["cooldown_seconds"] != 1500
    ):
        raise Conflict("Rule set incomplete. Checks paused.")
    logged = c.execute(
        """select created_at from episodic_memory where desk_round=%s
                         and item_name=%s and action='confirmed'""",
        (rid, rules["plan"]["item"]),
    ).fetchone()
    return rules, logged["created_at"] if logged else None


def fresh(c):
    c.execute("select pg_advisory_xact_lock(61427309)")
    return active(c)


def snapshot():
    with database() as c:
        row = fresh(c)
        rules, logged = current(c, row)
        events = c.execute(
            """select e.id, e.created_at, e.source,e.item_name,e.action,e.location_note,
                      d.verdict,d.reason,d.evidence,o.evidence as outcome
                  from episodic_memory e join audit_logs d on d.event_id=e.id and d.phase='decision'
                  left join audit_logs o on o.event_id=e.id and o.phase='outcome'
                  where e.desk_round=%s order by e.created_at desc limit 30""",
            (row["id"],),
        ).fetchall()
        today = c.execute("""select action, count(*) as total from episodic_memory
                  where source='buddy' and summary like '[Clamp]%'
                    and created_at >= (date_trunc('day', now() at time zone 'Asia/Singapore')
                                      at time zone 'Asia/Singapore')
                  group by action""").fetchall()
        snack_transfer = c.execute(
            """select e.item_name, o.evidence as outcome from audit_logs d
               join episodic_memory e on e.id=d.event_id
               left join audit_logs o on o.event_id=e.id and o.phase='outcome'
               where d.desk_round=%s and d.verdict='TRANSFER_RESERVED' limit 1""",
            (row["id"],),
        ).fetchone()
        return dict(
            snack_transfer=snack_transfer,
            clamp_today={e["action"]: e["total"] for e in today},
            round=str(row["id"]),
            started=row["started_at"],
            pending=row["pending"],
            logged=logged,
            last_prop=row["last_prop"],
            zone=row["last_zone"],
            checked=row["checked_at"],
            due=rules["plan"]["due_at"],
            focus=rules["focus"]["expires_at"],
            rules=[r["rule_text"] for r in rules.values()],
            events=events,
        )


def audit(
    c, rid, event, phase, actor, item, verdict, reason, proposal, result, evidence
):
    c.execute(
        """insert into audit_logs(desk_round,event_id,phase,actor,target_item,
             verdict,reason,proposed_action,executed_action,evidence,created_at)
             values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())""",
        (
            rid,
            event,
            phase,
            actor,
            item,
            verdict,
            reason,
            proposal,
            result,
            Jsonb(evidence),
        ),
    )


def decide(c, row, rules, logged, command, event, now):
    rid, kind = row["id"], command["kind"]
    item, zone = command.get("item"), command.get("zone")
    plan, focus = rules["plan"], rules["focus"]
    pending = row["pending"]
    if kind == "new":
        c.execute("update desk_rounds set ended_at=%s where id=%s", (now, rid))
        active(c)
        return "READY", "New rehearsal. The previous round is archived.", None
    if kind == "scan_snack":
        return (
            ("SNACK_SEEN", "Container label verified in the staging slot.", None)
            if item != "UNKNOWN"
            else (
                "CHECK",
                "No single snack label verified. Leave the container in place.",
                None,
            )
        )
    if kind == "stage_snack":
        if pending:
            return "CHECK", "Finish or dismiss the box check first.", None
        reserved = c.execute(
            """select 1 from audit_logs where desk_round=%s and verdict='TRANSFER_RESERVED' limit 1""",
            (rid,),
        ).fetchone()
        if reserved:
            return (
                "CHECK",
                "A transfer was already reserved. Verify the bay and reset the round before another.",
                None,
            )
        latest = c.execute(
            """select item_name,created_at from episodic_memory
               where desk_round=%s and action='scan_snack' order by created_at desc limit 1""",
            (rid,),
        ).fetchone()
        if (
            not latest
            or latest["item_name"] != item
            or now - latest["created_at"] > timedelta(seconds=30)
        ):
            return (
                "CHECK",
                "Scan the requested container in the staging slot first.",
                None,
            )
        return (
            "TRANSFER_RESERVED",
            "Container matched. Checking simulated transfer.",
            "prepare_kaya" if command.get("prepare") else "stage_snack",
        )
    if kind == "focus":
        duration = command["minutes"]
        end = now + timedelta(minutes=duration) if duration else None
        c.execute(
            "update safety_rules set expires_at=%s where id=%s", (end, focus["id"])
        )
        return (
            "FOCUS",
            f"Focus until {stamp(end)} SGT." if end else "Focus ended.",
            None,
        )
    if kind == "schedule":
        if logged:
            return (
                "RECORDED",
                f"A was logged at {stamp(logged)} SGT. No new reminder.",
                None,
            )
        due = now + timedelta(minutes=command["minutes"])
        c.execute("update safety_rules set due_at=%s where id=%s", (due, plan["id"]))
        return "SCHEDULED", f"Check the A log at {stamp(due)} SGT.", None
    if kind == "tick":
        if logged or not plan["due_at"] or now < plan["due_at"]:
            return None
        c.execute("update safety_rules set due_at=null where id=%s", (plan["id"],))
        return (
            "REMINDER",
            "Time to check the A log. I have no confirmation for this round.",
            None,
        )
    if kind == "recall":
        if logged:
            return (
                "RECORDED",
                f"You logged A at {stamp(logged)} SGT. I can only verify the log.",
                None,
            )
        return "CHECK", "A is unconfirmed. Check your record before continuing.", None
    if kind == "confirm":
        if logged or not pending or command["observation"] != str(pending):
            raise Conflict("No matching pending observation. Check the latest log.")
        if now - row["checked_at"] > timedelta(minutes=10):
            raise Conflict("Observation expired. Present the box again.")
        c.execute("update desk_rounds set pending=null where id=%s", (rid,))
        c.execute("update safety_rules set due_at=null where id=%s", (plan["id"],))
        return "CONFIRMED", f"A logged at {stamp(now)} SGT. Reminder cleared.", None
    if kind == "dismiss":
        if not pending or command["observation"] != str(pending):
            raise Conflict("Check already closed. Refresh the log.")
        c.execute("update desk_rounds set pending=null where id=%s", (rid,))
        return "DISMISSED", "Check closed. No use recorded.", None
    if kind in ("phone", "distracted_app", "back_to_work", "away", "sleepy"):
        if pending and kind == "back_to_work":
            return (
                "CHECK",
                "Welcome back. A was seen, but it was never confirmed.",
                None,
            )
        if pending or (
            row["checked_at"] and now - row["checked_at"] < timedelta(seconds=8)
        ):
            return "QUIET", "Box check takes priority. Focus cue suppressed.", None
        if kind == "back_to_work":
            return "QUIET", "Back at work. No open box check.", None
        if kind != "distracted_app":
            return (
                "QUIET",
                "Looking down or away alone cannot establish distraction.",
                None,
            )
        if not focus["expires_at"] or now >= focus["expires_at"]:
            return "QUIET", "No active focus window.", None
        last = c.execute(
            """select created_at from audit_logs where desk_round=%s
                           and verdict='NUDGE' order by created_at desc limit 1""",
            (rid,),
        ).fetchone()
        if last and now - last["created_at"] < timedelta(
            seconds=focus["cooldown_seconds"]
        ):
            return "QUIET", "One reminder is enough. Focus cooldown active.", None
        return "NUDGE", "That’s a very cinematic spreadsheet. Back to work?", "shake_no"
    if kind == "seen":
        next_pending = (
            event if item == plan["item"] and zone == "ACTIVE" and not logged else None
        )
        c.execute(
            """update desk_rounds set checked_at=%s,last_zone=%s,last_prop=%s,pending=%s
                     where id=%s""",
            (now, zone, item, next_pending, rid),
        )
    elif kind == "request":
        # Preserve per-item location even after other items move or leave the visible log.
        last = c.execute(
            """select location_note from episodic_memory
                        where desk_round=%s and action='seen' and item_name=%s
                        order by created_at desc limit 1""",
            (rid, item),
        ).fetchone()
        zone = last["location_note"] if last else None
    else:
        raise Invalid("Unknown action.")
    if zone == "FORBIDDEN":
        return "BLOCK", "Forbidden zone. Leave it in place.", None
    if item == rules["restricted"]["item"]:
        return "BLOCK", "X is restricted. Check the plan.", None
    if item == "UNKNOWN" or zone == "UNKNOWN":
        return "CHECK", "I can’t verify the label and zone. Show one box clearly.", None
    if item != plan["item"]:
        return "WRONG", "Pause. That’s B. This rehearsal is scheduled for A.", None
    if logged:
        return (
            "INTERVENE",
            f"A was already logged at {stamp(logged)} SGT. Check before continuing.",
            None,
        )
    if kind == "request" and row["last_zone"] == "UNKNOWN":
        return "CHECK", "The last view was unclear. Present A again.", None
    if zone == "FAR":
        return "PARK", "A is in the far tray. Nothing logged.", None
    if kind == "seen":
        return "PENDING", "I see A. Confirm only if you completed the prop check.", None
    if pending:
        return (
            "CHECK",
            "A was seen, but I have no confirmation. Review the pending check.",
            None,
        )
    return "MATCH", "A matches the rehearsal plan. Show the box to start a check.", None


def transact(source, command, request, expected, observed_ms=None):
    """Lock, deduplicate, evaluate, persist the decision, then permit simulation."""
    with database() as c:
        row = fresh(c)
        rid = row["id"]
        prior = c.execute(
            """select e.request_body,e.source,e.desk_round,d.verdict,d.reason,e.id
                from episodic_memory e join audit_logs d on d.event_id=e.id
                where e.request_id=%s and d.phase='decision'""",
            (request,),
        ).fetchone()
        if prior:
            if (prior["request_body"], prior["source"], str(prior["desk_round"])) != (
                command,
                source,
                expected,
            ):
                raise Conflict("Request ID already used.")
            return dict(
                replayed=True,
                verdict=prior["verdict"],
                reason=prior["reason"],
                id=str(prior["id"]),
            )
        if expected and str(rid) != expected:
            raise Conflict("Round changed. Check the current plan.")
        now = c.execute("select clock_timestamp() t").fetchone()["t"]
        if observed_ms is not None and (
            not -1000 <= now.timestamp() * 1000 - observed_ms <= 4000
            or observed_ms < int(row["started_at"].timestamp() * 1000)
        ):
            raise Conflict("Stale observation. Check the scene again.")
        rules, logged = current(c, row)
        if observed_ms is not None:
            latest = c.execute(
                """select (d.evidence->>'observed_ms')::bigint as ms from audit_logs d
                         where d.desk_round=%s and d.actor=%s and d.phase='decision'
                         order by d.created_at desc limit 1""",
                (rid, source),
            ).fetchone()
            if latest and latest["ms"] is not None and observed_ms < latest["ms"]:
                raise Conflict("A newer observation already arrived.")
        event = uuid4()
        result = decide(c, row, rules, logged, command, event, now)
        if not result:
            return None
        verdict, reason, gesture = result
        action = "confirmed" if verdict == "CONFIRMED" else command["kind"]
        item = command.get("item", "DESK")
        summary = reason
        location = command.get("zone")
        if source == "buddy":
            item = CLAMP_ITEMS[action]
            location = "ACTIVE"
            summary = f"[Clamp] {action} · {verdict}"
        c.execute(
            """insert into episodic_memory(id,created_at,desk_round,request_id,source,
                  item_name,action,location_note,summary,request_body,refers_to)
                  values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                event,
                now,
                rid,
                request,
                source,
                item,
                action,
                location,
                summary,
                Jsonb(command),
                command.get("observation"),
            ),
        )
        audit(
            c,
            rid,
            event,
            "decision",
            source,
            item,
            verdict,
            reason,
            command["kind"],
            "none",
            {
                "before": int(bool(logged)),
                "after": int(bool(logged) or verdict == "CONFIRMED"),
                "rule": "space"
                if verdict == "BLOCK" and item != "X"
                else "restricted"
                if item == "X"
                else "focus"
                if source == "buddy" or command["kind"] == "focus"
                else "plan",
                "observed_ms": observed_ms,
                "simulation": gesture,
            },
        )
        return dict(
            id=str(event),
            round=str(rid),
            verdict=verdict,
            reason=reason,
            gesture=gesture,
        )


def outcome(result, evidence):
    with database() as c:
        audit(
            c,
            UUID(result["round"]),
            UUID(result["id"]),
            "outcome",
            "simulator",
            "DESK",
            evidence["status"],
            "Local SO-101 simulation",
            result["gesture"],
            result["gesture"] if evidence["status"] == "SIMULATED" else "none",
            evidence,
        )
