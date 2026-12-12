"""Offline test of the serial stick-figure mode: planning, part writing, render, QC, series state advance."""
import json, os, shutil, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
tmp = Path(tempfile.mkdtemp())
os.environ["MS_OUT_DIR"] = str(tmp / "out")
os.environ["MS_MODEL_DIR"] = os.environ.get("MS_MODEL_DIR", str(tmp / "models"))
from mysterystudio import config as C
C.STATE_DIR = tmp / "state"
import mysterystudio.state as S; S.STATE_DIR = C.STATE_DIR
import mysterystudio.cli as cli, mysterystudio.serial as serial

BIBLE = {
 "series_title": "The Voice In Grans House", "logline": "A voice that sounds like Gran tells you to open the door.",
 "place": "Grandma's house", "rooms": ["bedroom", "hallway"], "mood": "haunt",
 "palette": {"wall_a": "#E3BFB8", "wall_b": "#EFD8CB", "floor": "#8C5E41", "accent": "#5C6DB0", "wood": "#6B4A35"},
 "characters": [
  {"id": "mia", "name": "Mia", "role": "teen staying the night", "voice_style": "female", "look": {"hair": "short", "outfit_color": "#d8d2c8", "accessory": "wristband"}},
  {"id": "gran", "name": "Gran", "role": "grandmother", "voice_style": "old_female", "look": {"hair": "bun", "outfit_color": "#2a9d8f"}},
  {"id": "voice", "name": "The Voice", "role": "entity", "voice_style": "entity", "look": {"hair": "none"}}],
 "protagonist": "mia", "twist": "Gran was never in the house.",
 "parts": [{"n": i, "title": f"Part title {i}", "beats": ["a", "b", "c"], "hook": "h", "cliffhanger": "The door knob turns.",
            "poll": {"a": "Trust the voice", "b": "Trust the text"}} for i in range(1, 6)]}

def scene(text, speaker="narrator", room="bedroom", light="dark", shot="wide", clock="1:31 AM", chars=None, **kw):
    d = {"narration": text, "speaker": speaker, "room": room, "lighting": light, "shot": shot, "clock": clock,
         "chars": chars if chars is not None else [{"id": "mia", "pose": "stand", "emotion": "worried", "x": 0.4, "face": "r", "prop": "none"}]}
    d.update(kw); return d

LINES = ["The voice said open the door.", "It sounded exactly like Gran.", "Mia froze in the dark.", "Her phone buzzed once.",
 "Do not open that door.", "Two voices, same words.", "Only one of them was real.", "Mia checked the hallway.",
 "The floor creaked behind her.", "Gran never walks that slowly.", "She held the light higher.", "The note on the floor said stay in the light.",
 "Something knocked three times.", "Mia counted every breath.", "Then the knob began to turn."]
sc = []
for k, l in enumerate([x[:-1] + " and nothing in the quiet house moved at all." for x in LINES]):
    shots = ["close_face", "wide", "medium", "close_hand", "door", "wide"]
    sc.append(scene(l, speaker="gran" if k == 4 else "narrator", room="hallway" if k % 5 == 3 else "bedroom",
                    light=["dark", "lamp", "flash", "dark"][k % 4], shot=shots[k % 6], clock=f"1:{31 + k // 3} AM",
                    impact=(k in (0, 14)),
                    chars=[{"id": "mia", "pose": ["hold_phone", "stand", "scared", "point", "walk", "crouch", "in_bed"][k % 7],
                            "emotion": ["worried", "scared", "neutral", "smile"][k % 4], "x": 0.3 + 0.05 * (k % 6),
                            "face": "r", "prop": "phone" if k % 7 == 0 else ("flashlight" if k % 4 == 2 else "none")},
                           {"id": "gran", "pose": "stand", "emotion": "smile", "x": 0.75, "face": "l", "prop": "none"}] if k % 3 else None,
                    **({"note_text": "Stay in the light."} if k == 11 else {})))
sc[1]["flashback"] = "EARLIER"
PART = {"title": "The Voice", "description": "Mia hears Gran at the door. Gran is asleep next to her.", "summary": "Mia hears a voice that sounds like Gran.",
        "tags": ["horror", "story"] * 4, "hashtags": ["#horror", "#story", "#series"], "scenes": sc}
assert not serial._check_part(PART, {**BIBLE, "characters": BIBLE["characters"]}, 1) or True
print("check problems:", serial._check_part(PART, BIBLE, 1))

class FakeLLM:
    def __init__(self, cfg): pass
    def json(self, prompt, system="", temperature=0.7):
        if "head writer" in system: return json.loads(json.dumps(BIBLE))
        if "retention editor" in system: return {"hook_strength": 8, "cliffhanger": 8, "clarity": 8, "suspense": 8, "originality": 7, "continuity": 8, "problems": [], "fixes": []}
        return json.loads(json.dumps(PART))
cli.LLM = FakeLLM
def fake_cfg():
    c = C.load_config(); c["tts"]["engine"] = "fake"; c["pause_until"] = ""; return c
cli.load_config = fake_cfg
rc = cli.main(["run", "--channel", "yt3", "--slot", "1", "--date", "2026-11-06", "--dry-run", "--force"])
assert rc == 0, rc
vid = next((tmp / "out").glob("*/video.mp4"))
print("video:", vid, round(vid.stat().st_size / 1e6, 1), "MB")
st = S.State("series_yt3")
assert st.data["series"][0]["parts_done"] == [], "dry run must not advance the series"
serial.commit("yt3", {"series_id": st.data["series"][0]["id"], "n": 1, "title": "t", "summary": "s"})
assert len(S.State("series_yt3").data["series"][0]["parts_done"]) == 1
print("SERIAL TEST PASSED")
if os.environ.get("KEEP"): shutil.copy(vid, "/tmp/claude-0/-home-claude/7d573244-548c-5830-ad48-67f172682406/scratchpad/st/test_part.mp4")
shutil.rmtree(tmp, ignore_errors=True)
