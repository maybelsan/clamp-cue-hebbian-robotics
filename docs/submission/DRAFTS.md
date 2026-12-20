> Use [the combined Clamp Cue submission](CLAMP-CUE.md) for the final cut. Below are earlier concepts with unverified hardware claims.

# Submission drafts (Clamp) — due 17:00 SGT 2026-12-20

Facts only from docs/HOW-IT-WORKS.md, RESEARCH.md, LATENCY.md, team/README.md. `[UNVERIFIED]` = confirm before posting.
Placeholders: `[Team]`, `[Member A/B/C]`, `[@HebbianRobotics]`, `[@OpenAI]`, `[@Supabase]`, `[VIDEO_URL]`, `[REPO_URL]`.

## 1. Team one-liner (<=25 words)

A. **(best)** [Team]: [background of Member A], [background of Member B], [background of Mabel]. We built Clamp, a desk robot that roasts you for slacking, then does your errands.
B. [Team] from [background]: we made an SO-101 arm that watches you work, heckles you in Singlish, and fetches your cup when you ask.
C. [Team], [Member A/B/C backgrounds]. Clamp: the coworker who judges your YouTube tab, then hands you your water.

## 2. 1-minute YouTube video

**Title:** Clamp: the desk robot that roasts you, then brings your water (Physical AI Hackathon)

**Description:** Clamp is an SO-101 robot arm that watches you work through your webcam and screen, roasts you in Singlish when you slack, and does real tasks by voice. Built in one day at the Physical AI Hackathon (Hebbian Robotics x OpenAI, Singapore). Voice and video: OpenAI gpt-live-1.2. Task agent: gpt-6.1-terra via Hebbian RUA on a real arm. Medication requests pass a safety auditor first (Mabel's prop checker). Code: [REPO_URL]. Team: [Team]. #PhysicalAI #OpenAI #HebbianRobotics

### Shot list + script (~140 words, 60 s)

| Time | Shot | Spoken |
| --- | --- | --- |
| 0:00-0:03 | Close-up: Felix opens YouTube on the laptop. Arm snaps its head toward him. Clamp (Singlish clip): | "Eh. Working ah?" (HOOK; use the pre-rendered bark, ~0 ms) |
| 0:03-0:15 | Split: webcam of Felix head-down + arm sighing/menacing lean + live roast | "This is Clamp. It watches you through your webcam and screen. Phone out, head down, yawning, wrong tab: it notices, and the arm reacts in under half a second." |
| 0:15-0:25 | Roast escalates: gentle, sarcastic, meltdown. Felix laughs, talks back | "Slack again and it escalates. Gentle. Sarcastic. Meltdown. Then it files an incident report." |
| 0:25-0:42 | Real arm, wide shot + wrist cam: "Clamp, pass me the cup." Arm grabs cup, hands over (speed up 4x with caption) | "But Clamp isn't just a comedian. Ask by voice and it does real tasks on a real arm. Pass me the cup. Remind me to drink water." |
| 0:42-0:50 | Medication ask: auditor screen shows BLOCK, arm stays still, Clamp explains | "Medication goes through a safety auditor first. If it says no, the arm doesn't move." |
| 0:50-0:56 | Architecture flash (one frame) | "OpenAI gpt-live for voice and video, gpt-6.1-terra running Hebbian RUA on the arm." |
| 0:56-1:00 | Arm waves; end card: Clamp + team + repo | "Clamp. Your desk, supervised." |

Notes: shoot cup run twice, keep best take; label time-lapse honestly (the 13:10 run took 119 s; faster `pick_and_place` skill status unknown `[UNVERIFIED]`). Only use the BLOCK shot if Mabel's auditor shows it live. No photos of non-consenting people. Record by 15:30.

## 3. Posts

### LinkedIn (about 1,150 chars)

```
I built a robot that tells me off for scrolling YouTube. Then it passes me my cup.

At the Physical AI Hackathon in Singapore (Hebbian Robotics x OpenAI), our team [Team] built Clamp: an SO-101 arm that sits on your desk.

What it does:
- Watches you through webcam and screen. Head down, yawning, wrong tab: it notices.
- Roasts you in Singlish, a bit harsher each time you slip.
- Takes voice requests and does them on a real arm. Pass the cup, remind me to drink water.
- Medication requests go to a safety auditor first (my teammate Mabel's prop checker). If it says no, the arm doesn't move.

The part I enjoyed: the jokes need to be fast, the tasks need to be careful. So the roast clip plays instantly, the arm moves about 0.4 s later, and the voice model follows at about 1.7 s. The real tasks go through a slower agent loop. Our first cup run took 119 seconds, which is not a good look for a robot butler. We spent the afternoon cutting it.

I can't tell you yet how it behaves on someone else's desk. It has run with one user, on a shared arm that dropped out several times today.

Built with OpenAI gpt-live-1.2 and gpt-6.1-terra, Hebbian RUA, and Supabase. Thanks [@HebbianRobotics] [@OpenAI] [@Supabase] and the organisers.

Video: [VIDEO_URL]
Code: [REPO_URL]
```

Facts check: 0.4 s = 425 ms p50; 1.7 s = 1.77 s; 119 s = 13:10 run; dropouts 6x by 12:46. "Cutting it": update with the final time if known `[UNVERIFIED]`. Run `python3 ~/.claude/skills/linkedin-post/scripts/count.py` on the final text.

### X post (<=280)

```
We built Clamp at the Physical AI Hackathon: a desk robot arm that watches you work, roasts you in Singlish when you slack, then does real tasks by voice. Meds get checked by a safety auditor first. [VIDEO_URL] [@HebbianRobotics] [@OpenAI]
```

### 3-tweet thread

1. Our robot told me off for opening YouTube. Then I asked it for my cup and it brought it. Meet Clamp, built at the Physical AI Hackathon. [VIDEO_URL]
2. It watches via webcam + screen. Clamp's roast clip plays instantly, the arm moves ~0.4 s later, the live voice follows at ~1.7 s. Voice: gpt-live-1.2. Tasks: gpt-6.1-terra on Hebbian RUA, real SO-101. [@HebbianRobotics] [@OpenAI]
3. Medication requests go through a safety auditor (Mabel's prop checker) first. Blocked means the arm doesn't move; if the auditor is down, it fails closed. Honest limit: our first cup run took 119 s. Code: [REPO_URL]

## 4. 3-minute finals pitch (18:00, top 5) + Q&A

### Outline (3:00)

1. **0:00-0:20 Hook (live).** Slouch or open a tab on stage. Arm reacts, Clamp roasts. Let the room react.
2. **0:20-0:50 Problem/idea.** Desk robots are either toys or lab demos. Clamp has one personality with two modes: WATCH (comedy) and HELP (real tasks).
3. **0:50-1:30 WATCH demo.** Escalation gentle to meltdown. Say the latency story: clip ~0 ms, arm 425 ms p50, live voice ~1.7 s. Fast reaction is cheap, specific roast is slower, so we split them.
4. **1:30-2:10 HELP demo (real arm).** Voice request, task runs, handoff to a fixed spot. Show RUA viewer / wrist cam. Say plainly it is slow and supervised.
5. **2:10-2:35 Safety.** Medication request, auditor BLOCK, arm still. Fails closed if auditor is down. Operator can stop by voice ("stop", "freeze") in ~0.1-0.7 s.
6. **2:35-2:50 Stack/sponsors.** gpt-live-1.2, gpt-realtime-2.1-mini (47+ clips), gpt-6.1-terra, Hebbian RUA Cloud, Supabase via Mabel.
7. **2:50-3:00 Close.** "Clamp: it judges you, and it helps you." Arm waves.

Fallback if the real arm drops (it dropped 6x by 12:46): switch to the sim/viewer and say so. Run `rua state` first; support the arm before `approve-recovery`.

### Likely judge questions

1. **Why is the task so slow?** The task agent is RUA's loop on gpt-6.1-terra. First cup run was 119 s: 85.5 s model time (7.1 s/turn over 12 turns), 33 s motion. We set reasoning to `none` (about 2.6 s per call vs 5-7 s default), told it to make fewer bigger moves, and a `pick_and_place` skill is in progress `[UNVERIFIED current time]`. Roasts and gestures never wait on it.
2. **How fast does it react?** Director decides in 2.8 ms; clip plays about 0 ms; robot command accepted 114 ms p50 (274 p95); first visible motion 425 ms p50 (608 p95, n=8); live voice roast 1.77 s. The dwell before a trigger (1.5-2.5 s) is deliberate, to avoid false roasts.
3. **How reliable is it? You had hardware trouble.** Honest: the shared Pi controller dropped 6 times by 12:46 and all 6 motors lost torque once (interlock `recovery_approval_required`). The robot service now auto re-enables after drops; recovery needs a human approval. A human is always at the arm. We have a sim fallback.
4. **What stops it hurting someone or giving the wrong medication?** Medication tasks go to Mabel's prop checker (`POST /api/simulate`) before any motion. BLOCK means no motion and Clamp says why. If the auditor is down it fails closed. The arm also stops on voice "stop/freeze/cancel/enough". We have not validated clinical correctness; this is a prop-level safety gate `[confirm with Mabel]`.
5. **Why Live plus pre-rendered clips instead of one model?** gpt-live-1.2 gives full-duplex voice and live video but costs 1.7 s to first words; pre-decoded clips from gpt-realtime-2.1-mini play instantly. Live stays for specific roasts and talk-back. Cost: $0.07/min with video (published).

Spare: *Where do the models run?* OpenAI API ~260 ms RTT from SG; RUA Cloud SIN edge, warm state p50 38 ms. *Next?* Speculative roast pre-render, Decisions-API triggers (not built), learned policies (need demos, not today).

## Open items for Felix / team

- Fill `[Team]` names and backgrounds; confirm tag handles (do not guess).
- Confirm final cup-run time before quoting any improvement.
- Confirm Mabel's auditor shows BLOCK on camera; get her sign-off on the safety wording.
- Final char count check on LinkedIn text.
