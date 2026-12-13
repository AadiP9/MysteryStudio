"""Serial stick-figure horror stories: plan a 5-6 part series, write one part per day, render and publish.

Each part opens with a hook, ends on a cliffhanger plus an audience poll, and the series state lives in
state/series_<channel>.json so the next run continues the story.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

import soundfile as sf

from . import captions, music, qc, tts
from . import insights
from .config import OUT_DIR, log
from .scriptgen import GRAPHIC_TERMS, ScriptRejected
from .state import State

ROOMS = ["bedroom", "hallway", "kitchen", "living_room", "porch"]
LIGHTS = ["lamp", "dark", "flash", "day"]
SHOTS = ["wide", "medium", "close_face", "close_hand", "door", "window", "lamp", "floor"]
POSES = ["stand", "hold_phone", "point", "reach", "scared", "crouch", "cover", "hold_up", "walk", "slump", "in_bed"]
EMOTIONS = ["neutral", "smile", "scared", "worried", "shout", "blank", "sleepy"]
HAIR = ["none", "bun", "short", "long", "cap", "spiky"]
VOICE_STYLES = {
    "male": [("am_adam", 0.95, "en-US-GuyNeural"), ("bm_george", 0.95, "en-GB-RyanNeural"), ("am_liam", 0.96, "en-US-GuyNeural")],
    "female": [("af_bella", 0.98, "en-US-JennyNeural"), ("af_sarah", 0.97, "en-US-AriaNeural"), ("af_heart", 0.97, "en-US-JennyNeural")],
    "old_male": [("bm_fable", 0.90, "en-GB-RyanNeural")],
    "old_female": [("bf_emma", 0.92, "en-GB-SoniaNeural")],
    "child": [("af_nova", 1.05, "en-US-AnaNeural")],
    "entity": [("am_onyx", 0.85, "en-US-ChristopherNeural")],
}
NUMWORD = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven"}
NARRATOR = ("am_michael", 0.93, "en-US-GuyNeural")
CAP_COLORS = ["FFC107", "4DD8C4", "FF7A7A", "8AB4FF", "C79BFF", "9CFF3A"]

SAFETY = """BRAND SAFETY (must follow): suspense and unease only. No gore, no graphic injury or death on screen, no
self-harm, no sexual content, no real people / brands / places / events, no children harmed or threatened, no slurs.
Horror comes from implication, sound, small wrong details and the fear of being deceived."""

BIBLE_SYSTEM = f"""You are the head writer of a hit short-form animated horror series told with simple stick figures.
You plan ORIGINAL serials that make viewers need the next part. {SAFETY}
Return ONLY JSON."""

BIBLE_SPEC = f"""Plan one series of {{n_parts}} parts (each part is a ~80 second video). Use ONE main setting and a small cast
(2-3 recurring characters + at most one 'entity'). The core hook must be a simple, instantly understandable
rule-breaking situation (e.g. a voice that sounds like someone you trust but gives dangerous instructions, a house rule,
a message you must not answer). Escalate every part and end every part on a cliffhanger that changes what the viewer
believed. Part 1 must plant a choice the audience can argue about.

JSON schema:
{{
 "series_title": "3-5 words, curiosity-driven, no spoilers",
 "logline": "one sentence",
 "place": "short HUD place label, e.g. Grandma's house",
 "rooms": ["subset of {ROOMS} used in this story"],
 "mood": "one of: haunt, tense, dread, cold",
 "palette": {{"wall_a":"#hex","wall_b":"#hex","floor":"#hex","accent":"#hex","wood":"#hex"}},
 "characters": [{{"id":"short_snake_id","name":"First name","role":"one line","voice_style":"male|female|old_male|old_female|child|entity",
   "look":{{"hair":"one of {HAIR}","glasses":false,"outfit_color":"#hex","accessory":"none|wristband|scarf"}}}}],
 "protagonist": "id of the character the camera follows",
 "twist": "the final-part reveal (internal; not stated early)",
 "parts": [{{"n":1,"title":"short part title","beats":["3-5 plot beats in order"],"hook":"opening line idea (<= 12 words)",
   "cliffhanger":"final moment (<= 14 words)","poll":{{"a":"<= 26 chars","b":"<= 26 chars"}}}}]
}}
The protagonist is always the first character. Exactly {{n_parts}} entries in "parts"."""

PART_SYSTEM = f"""You write one part of a serialized stick-figure horror story for vertical video. It must feel like a
binge-able series: strong first line, constant forward motion, and a last line that makes people wait for the next part.
{SAFETY}
Return ONLY JSON."""

PART_SPEC = """Write PART {n} of {total}: "{part_title}".

STORY BIBLE:
{bible}

PREVIOUSLY (what the audience already saw):
{recap}

THIS PART'S PLAN:
{plan}

Rules:
- {lo}-{hi} words of narration in total, spread over 14-20 scenes. Every scene is a short beat (3-14 words).
- Scene 1 is the HOOK: a striking line in the middle of the action (never "Today", "Once", "Welcome"). {hook_rule}
- The LAST scene is the cliffhanger: {cliff}. After your last scene the system adds a vote card, so do not write one.
- Mix a narrator with the characters' own spoken lines (use "speaker": a character id for dialogue, "narrator" for narration).
  Dialogue lines contain only what the character says, no quotation marks.
- Each scene is a drawable moment. Fields per scene:
  "narration": spoken text,
  "speaker": "narrator" or a character id,
  "room": one of {rooms}, "lighting": one of {lights},
  "shot": one of {shots} (vary them; use close_face / close_hand for tension and the note/phone moments),
  "clock": HUD time like "1:31 AM" (it should advance as the night moves on) and optionally "flashback": "EARLIER" or "1989" for flashback scenes,
  "chars": [{{"id": character id, "pose": one of {poses}, "emotion": one of {emotions}, "x": 0.15-0.85 (screen position), "face": "l" or "r" or "f", "prop": "none"|"phone"|"flashlight"}}],
  "note_text": optional short handwritten note shown close-up (<= 7 words),
  "impact": true on at most 3 scenes (hook / shock / cliffhanger).
- A character that speaks must be listed in "chars" for that scene (unless it is an off-screen voice, then use shot "door").
- Keep the visual world consistent: same rooms, same night, same characters.
- Also return "title" (part title), "description" (2 teaser sentences, no spoilers beyond this part),
  "summary" (2-3 sentences of what happened in this part, for continuity), "tags" (8 strings), "hashtags" (3).
JSON: {{"title":"","description":"","summary":"","tags":[],"hashtags":[],"scenes":[...]}}"""

CRITIC_SYSTEM = """You are a ruthless retention editor for serialized short horror. Score 1-10 (8 = excellent):
hook_strength, cliffhanger, clarity, suspense, originality, continuity. Return JSON
{"hook_strength":n,"cliffhanger":n,"clarity":n,"suspense":n,"originality":n,"continuity":n,"problems":[""],"fixes":[""]}"""


def _bar(n):
    return int(max(1, min(7, n)))


# ------------------------------------------------------------------ planning
def _state(channel: str) -> State:
    return State(f"series_{channel}")


def _validate_bible(b: dict, n_parts: int) -> list[str]:
    p = []
    if len(b.get("parts", [])) != n_parts:
        p.append(f"need exactly {n_parts} parts")
    chars = b.get("characters", [])
    if not 2 <= len(chars) <= 4:
        p.append("need 2-4 characters")
    for c in chars:
        if c.get("voice_style") not in VOICE_STYLES:
            p.append(f"bad voice_style for {c.get('id')}")
        if (c.get("look") or {}).get("hair") not in HAIR:
            c.setdefault("look", {})["hair"] = "none"
    if not b.get("rooms"):
        p.append("rooms missing")
    for pt in b.get("parts", []):
        for k in ("title", "beats", "hook", "cliffhanger", "poll"):
            if k not in pt:
                p.append(f"part {pt.get('n')} missing {k}")
        po = pt.get("poll") or {}
        if not po.get("a") or not po.get("b"):
            p.append(f"part {pt.get('n')} poll incomplete")
    txt = json.dumps(b).lower()
    hits = sorted(set(m.group(0) for m in re.finditer(r"\b(?:" + GRAPHIC_TERMS + r")\b", txt)))
    if hits:
        p.append(f"graphic wording not allowed: {hits[:5]}")
    return p


def plan_series(llm, cfg, channel: str, st: State) -> dict:
    scfg = cfg["channels"][channel].get("serial", {})
    n_parts = int(scfg.get("parts", 5))
    prior = [s["bible"]["series_title"] for s in st.data.get("series", [])][-12:]
    genre = scfg.get("genre")
    prompt = BIBLE_SPEC.replace("{n_parts}", str(n_parts)) + (f"\nGENRE FOR THIS CHANNEL (stay inside it so each channel feels different): {genre}" if genre else "") + (f"\nDo NOT reuse these earlier series premises/titles: {prior}" if prior else "") + insights.hint(channel)
    last = []
    for attempt in range(3):
        extra = ("\nFIX THESE PROBLEMS FROM THE LAST TRY: " + "; ".join(last)) if last else ""
        b = llm.json(prompt + extra, system=BIBLE_SYSTEM, temperature=1.0)
        last = _validate_bible(b, n_parts)
        if not last:
            break
    if last:
        raise ScriptRejected(f"Series plan rejected: {last}")
    b["n_parts"] = n_parts
    b["rooms"] = [r for r in b["rooms"] if r in ROOMS] or ["bedroom", "hallway"]
    for i, c in enumerate(b["characters"]):
        c["voice"] = VOICE_STYLES[c["voice_style"]][i % len(VOICE_STYLES[c["voice_style"]])]
        c["cap_color"] = CAP_COLORS[(i + 1) % len(CAP_COLORS)]
    sid = hashlib.md5((b["series_title"] + str(time.time())).encode()).hexdigest()[:8]
    ser = {"id": sid, "bible": b, "parts_done": [], "done": False, "created": int(time.time())}
    st.data.setdefault("series", []).append(ser)
    st.save()
    log.info("Planned series '%s' (%d parts)", b["series_title"], n_parts)
    return ser


def current(llm, cfg, channel: str) -> tuple[State, dict, int]:
    st = _state(channel)
    sers = st.data.get("series", [])
    if sers and not sers[-1]["done"]:
        ser = sers[-1]
    else:
        ser = plan_series(llm, cfg, channel, st)
    return st, ser, len(ser["parts_done"]) + 1


def commit(channel: str, info: dict) -> None:
    st = _state(channel)
    for ser in st.data.get("series", []):
        if ser["id"] == info["series_id"]:
            if not any(p["n"] == info["n"] for p in ser["parts_done"]):
                ser["parts_done"].append({"n": info["n"], "title": info["title"], "summary": info["summary"]})
            if info["n"] >= ser["bible"]["n_parts"]:
                ser["done"] = True
    st.save()


# ------------------------------------------------------------------ writing a part
def _check_part(script: dict, bible: dict, n: int, words_rng=(150, 210)) -> list[str]:
    p = []
    sc = script.get("scenes", [])
    ids = {c["id"] for c in bible["characters"]} | {"narrator"}
    words = sum(len(s.get("narration", "").split()) for s in sc)
    lo, hi = words_rng
    if not lo - 10 <= words <= hi + 25:
        p.append(f"narration is {words} words; need {lo}-{hi}")
    if not 13 <= len(sc) <= 22:
        p.append(f"{len(sc)} scenes; need 14-20")
    if sum(1 for s in sc if s.get("impact")) > 3:
        p.append("at most 3 impact scenes")
    first = (sc[0].get("narration", "") if sc else "").lower()
    if re.match(r"^(today|once|welcome|in this|have you)", first):
        p.append("hook starts with a banned opener")
    for k, s in enumerate(sc):
        if s.get("speaker", "narrator") not in ids:
            p.append(f"scene {k}: unknown speaker {s.get('speaker')}")
        if s.get("room") not in ROOMS:
            p.append(f"scene {k}: bad room")
        if s.get("lighting") not in LIGHTS:
            p.append(f"scene {k}: bad lighting")
        if s.get("shot") not in SHOTS:
            p.append(f"scene {k}: bad shot")
        for c in s.get("chars", []):
            if c.get("id") not in ids or c.get("pose") not in POSES or c.get("emotion") not in EMOTIONS:
                p.append(f"scene {k}: invalid character entry {c}")
                break
        if not s.get("clock"):
            p.append(f"scene {k}: clock missing")
    text = (script.get("title", "") + " " + script.get("description", "") + " " + " ".join(s.get("narration", "") for s in sc)).lower()
    hits = sorted(set(m.group(0) for m in re.finditer(r"\b(?:" + GRAPHIC_TERMS + r")\b", text)))
    if hits:
        p.append(f"graphic wording not allowed: {hits[:5]}")
    return p[:12]


def write_part(llm, cfg, ser: dict, n: int, scfg: dict | None = None) -> dict:
    wr = tuple((scfg or {}).get("words", (150, 210)))
    b = ser["bible"]
    plan = b["parts"][n - 1]
    recap = "\n".join(f"Part {p['n']} - {p['title']}: {p['summary']}" for p in ser["parts_done"]) or "Nothing yet - this is part 1."
    hook_rule = ("Open on the strangest moment and explain nothing yet." if n == 1 else
                 "Open by picking up the previous cliffhanger immediately; scene 2 gives a 1-line recap.")
    brief = {k: b[k] for k in ("series_title", "logline", "place", "characters", "protagonist", "twist")}
    prompt = PART_SPEC.format(n=n, total=b["n_parts"], part_title=plan["title"], bible=json.dumps(brief, ensure_ascii=False),
                              recap=recap, plan=json.dumps(plan, ensure_ascii=False),
                              hook_rule=hook_rule, cliff=plan["cliffhanger"], lo=wr[0], hi=wr[1],
                              rooms=b["rooms"], lights=LIGHTS, shots=SHOTS, poses=POSES, emotions=EMOTIONS)
    if n == b["n_parts"]:
        prompt += ("\nThis is the FINAL part: resolve the main mystery with the twist, but keep one unsettling last image."
                   " The last scene is the final line, not a cliffhanger for another part.")
    q = cfg["llm"]
    script = llm.json(prompt, system=PART_SYSTEM, temperature=q["temperature_writer"])
    for rev in range(3):
        problems = _check_part(script, b, n, wr)
        if not problems:
            crit = llm.json(f"BIBLE: {json.dumps(brief)}\nPLAN: {json.dumps(plan)}\nSCRIPT: {json.dumps(script)}",
                            system=CRITIC_SYSTEM, temperature=q["temperature_critic"])
            sc = [float(crit[k]) for k in ("hook_strength", "cliffhanger", "clarity", "suspense", "originality", "continuity")]
            log.info("Part %d critic: %s", n, [int(x) for x in sc])
            if min(sc) >= 6 and sum(sc) / len(sc) >= 7.2:
                return script
            problems = list(crit.get("problems", []))[:6] + list(crit.get("fixes", []))[:6]
        if rev == 2:
            break
        log.info("Revising part %d: %s", n, problems[:3])
        fix = (prompt + "\n\nCURRENT DRAFT:\n" + json.dumps(script, ensure_ascii=False) +
               "\n\nFIX ALL OF THESE (rewrite the full JSON):\n- " + "\n- ".join(problems))
        script = llm.json(fix, system=PART_SYSTEM, temperature=q["temperature_writer"])
    raise ScriptRejected(f"Part {n} of '{b['series_title']}' failed the quality gate: {problems[:4]}")


def _decorate(script: dict, ser: dict, n: int) -> dict:
    """Voices, caption colours, poll card, continuity fields."""
    b = ser["bible"]
    cmap = {c["id"]: c for c in b["characters"]}
    for s in script["scenes"]:
        sp = s.get("speaker", "narrator")
        if sp in cmap:
            v, sped, edge = cmap[sp]["voice"]
            s["voice"], s["speed"], s["edge_voice"] = v, sped, edge
            s["cap_active"] = cmap[sp]["cap_color"]
        else:
            s["voice"], s["speed"], s["edge_voice"] = NARRATOR
            s["cap_active"] = CAP_COLORS[0]
        s["chars"] = [c for c in s.get("chars", []) if c.get("id") in cmap]
    total = b["n_parts"]
    po = b["parts"][n - 1]["poll"]
    a, bb = po["a"][:26], po["b"][:26]
    if n < total:
        spoken = (f"Your call. A, {a}. Or B, {bb}. Comment your answer. "
                  f"Part {NUMWORD.get(n + 1, n + 1)} drops tomorrow.")
        foot = f"PART {n + 1} DROPS TOMORROW"
        head = "YOUR CALL."
    else:
        spoken = f"That was the end. Did you see it coming? A, {a}. Or B, {bb}. Comment below. A new series starts soon."
        foot, head = "A NEW SERIES STARTS SOON", "THE END."
    last = script["scenes"][-1]
    script["scenes"].append({"narration": spoken, "speaker": "narrator", "kind": "poll", "poll_a": a, "poll_b": bb,
                             "poll_head": head, "poll_foot": foot, "room": last["room"], "lighting": "dark",
                             "voice": NARRATOR[0], "speed": NARRATOR[1], "edge_voice": NARRATOR[2],
                             "cap_active": CAP_COLORS[0], "chars": [], "shot": "wide", "clock": last.get("clock", "")})
    script["_bible"] = b
    return script


# ------------------------------------------------------------------ one part, end to end
def produce_part(cfg, llm, channel: str, slot_tag: str, offline: dict | None = None) -> dict:
    import copy
    from . import render
    from .serialrender import SerialRenderer
    work = OUT_DIR / f"{channel}_{slot_tag}"
    if work.exists():
        import shutil
        shutil.rmtree(work)
    work.mkdir(parents=True)

    if offline:
        ser, n, script = offline["ser"], offline["n"], offline["script"]
    else:
        st, ser, n = current(llm, cfg, channel)
        script = write_part(llm, cfg, ser, n, cfg["channels"][channel].get("serial"))
    b = ser["bible"]
    script = _decorate(script, ser, n)
    title = f"{b['series_title']} - Part {n}"
    script["title"] = title
    (work / "script.json").write_text(json.dumps({"series": b["series_title"], "part": n, "script": script},
                                                 indent=1, ensure_ascii=False), encoding="utf-8")

    cfg = copy.deepcopy(cfg)
    cfg["video"]["min_seconds"], cfg["video"]["max_seconds"] = 45, 125
    cfg["look"].update(tint=[1.0, 1.0, 1.03], saturation=1.0, vignette=0.42, grain=0.006, zoom_total=0.1)
    cfg["captions"].update(font="Anton", size=112, words_per_chunk=3, active_color="FFC107",
                           base_color="FFFFFF", margin_bottom=500)

    nar = tts.synth_scenes(cfg, script, work)
    log.info("Part %d narration %.1fs", n, nar["total"])
    impacts = [i for i, s in enumerate(script["scenes"]) if s.get("impact")]
    seed = int(hashlib.md5(b["series_title"].encode()).hexdigest()[:6], 16) % 10_000
    audio = music.mix(nar["audio"], nar["scenes"], impacts, seed, b.get("mood", "haunt") if b.get("mood") in music.MOODS else "haunt")
    sf.write(str(work / "narration.wav"), nar["audio"], 24000)
    ass = captions.build_ass(cfg, script, nar["scenes"], work / "captions.ass")
    out = work / "video.mp4"
    render.render_video(cfg, script, [None] * len(script["scenes"]), nar["scenes"], audio, ass, out, work,
                        renderer_cls=SerialRenderer)
    report = qc.check_video(cfg, out)
    log.info("QC passed: %s", report)

    hashtags = " ".join(h if h.startswith("#") else f"#{h}" for h in script.get("hashtags", [])[:3])
    desc = [script["description"].strip(), "",
            f"{b['series_title']} - part {n} of {b['n_parts']}. An original animated horror story.",
            "Fiction: any resemblance to real events is coincidental. Animation and voices are computer-generated.",
            "", "Comment A or B. The next part drops tomorrow." if n < b["n_parts"] else "Comment A or B below.",
            "", f"{hashtags} #Shorts #HorrorStory"]
    tags = [t.strip("# ") for t in script.get("tags", [])][:15]
    meta = {"title": title[:98], "description": "\n".join(desc)[:4800], "tags": tags,
            "caption": script["description"][:1800]}
    (work / "metadata.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    topic = {"title": title, "kind": "fiction"}
    script["description"] = script.get("description", "")
    script["_quality"] = {"avg": None}
    return {"video": out, "meta": meta, "topic": topic, "script": script, "qc": report, "work": work,
            "commit": {"series_id": ser["id"], "n": n, "title": script.get("title") if False else b["parts"][n - 1]["title"],
                       "summary": script.get("summary", "")}}
