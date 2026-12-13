"""Command line entry points:  run | comments | report"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time
import traceback

from . import comments as comments_mod
from . import notify
from .config import OUT_DIR, STATE_DIR, load_config, load_dotenv, log, setup_logging, tz
from .errors import AuthError, QuotaError
from .llm import LLM
from .state import State


def _now(cfg):
    return dt.datetime.now(tz(cfg))


def _missing_creds(cfg, channel: str) -> list[str]:
    """Names of publishing secrets that are not set for this channel (empty list = ready)."""
    import os
    ch = cfg["channels"][channel]
    p = ch["secret_prefix"]
    names = ([f"{p}_CLIENT_ID", f"{p}_CLIENT_SECRET", f"{p}_REFRESH_TOKEN"] if ch["platform"] == "youtube"
             else ["META_PAGE_ID", "META_IG_USER_ID", "META_PAGE_TOKEN"])
    return [n for n in names if not os.getenv(n)]


def _meta_token_dead(cfg, channel: str, state) -> bool:
    """True (after one alert email per day) when Meta rejects the page token, so we skip cleanly
    instead of burning Gemini quota and failing the job every run."""
    import os
    import requests
    if cfg["channels"][channel]["platform"] != "meta":
        return False
    try:
        r = requests.get(f"https://graph.facebook.com/{cfg['publishing']['meta_graph_version']}/me",
                         params={"access_token": os.environ["META_PAGE_TOKEN"]}, timeout=30).json()
    except Exception as e:                      # network blip: do not treat as a dead token
        log.warning("Meta token preflight inconclusive: %s", str(e)[:120])
        return False
    err = r.get("error") or {}
    if err.get("code") not in (190, 102):
        return False
    today = dt.date.today().isoformat()
    log.warning("%s skipped: Meta token is invalid (%s). Re-run scripts/meta_setup.py and update META_PAGE_TOKEN.",
                channel, err.get("message", "")[:120])
    if state.data.get("token_alert_day") != today:
        state.data["token_alert_day"] = today
        state.save()
        notify.send_email("[MysteryStudio] Meta token expired - action needed",
                          "Meta rejected META_PAGE_TOKEN (password change / app removed / session reset).\n"
                          "Instagram and Facebook runs are paused until you fix it (you get this email once a day):\n"
                          "1. python scripts/meta_setup.py APP_ID APP_SECRET \"SHORT_LIVED_TOKEN\" \"Page name\"\n"
                          "2. Update the META_PAGE_TOKEN (and META_PAGE_ID / META_IG_USER_ID if the app changed) "
                          "repository secrets.\n3. Run the check-credentials workflow.\n"
                          f"Meta said: {err.get('message', '')}\nRun: {notify.run_url()}")
    return True


def cmd_run(args) -> int:
    # heavy imports live here so the light 'comments' / 'report' jobs install and start fast
    from . import pipeline, scriptgen
    from .publish_meta import publish_facebook, publish_instagram
    from .publish_youtube import upload as yt_upload
    from .qc import QCError
    cfg = load_config()
    ch = cfg["channels"][args.channel]
    state = State(args.channel)
    date = args.date or _now(cfg).date().isoformat()
    pause = str(cfg.get("pause_until") or "")
    if pause and not args.force and date < pause:
        log.warning("%s paused until %s (pause_until in config.yaml) - skipping", args.channel, pause)
        return 0
    if not args.force and state.slot_done(date, args.slot):
        log.info("%s slot %s on %s already produced - skipping (duplicate protection)", args.channel, args.slot, date)
        return 0
    missing = _missing_creds(cfg, args.channel)
    if missing and not args.dry_run:
        log.warning("%s skipped: secrets not set yet (%s). Add them in GitHub to switch this channel on.",
                    args.channel, ", ".join(missing))
        return 0
    if not args.dry_run and _meta_token_dead(cfg, args.channel, state):
        return 0
    review_n = ch.get("review_first_n", cfg["review"]["first_n_videos"])
    review = state.count_published() < review_n
    llm = LLM(cfg)
    result, last_err = None, None
    for attempt in (1, 2):
        try:
            scfg = ch.get("serial")
            if scfg and args.slot == scfg.get("slot", 1):
                from . import serial
                result = serial.produce_part(cfg, llm, args.channel, f"{date}_s{args.slot}")
            else:
                result = pipeline.produce(cfg, llm, state, args.channel, f"{date}_s{args.slot}")
            break
        except (scriptgen.ScriptRejected, QCError) as e:
            last_err = e
            log.warning("Attempt %d failed quality gate: %s", attempt, e)
            state.log_failure("quality", str(e))
            state.save()
        except Exception:
            notify.alert_error(args.channel, "production", traceback.format_exc())
            state.log_failure("production", traceback.format_exc()[-300:])
            state.save()
            return 1
    if result is None:
        notify.alert_error(args.channel, "quality-gate", f"Two attempts were rejected.\n{last_err}")
        return 1

    topic, meta, video, script = result["topic"], result["meta"], result["video"], result["script"]
    rec = {"date": date, "slot": args.slot, "title": meta["title"], "topic": topic["title"], "kind": topic["kind"],
           "summary": script.get("description", ""), "ids": {}, "review": review,
           "quality": script.get("_quality", {}).get("avg")}
    state.mark_topic(topic["title"])
    state.data["published"].append(rec)      # recorded BEFORE publishing => retries can never double-post
    state.save()
    if result.get("commit") and not args.dry_run:
        from . import serial
        serial.commit(args.channel, result["commit"])     # the next run continues with the next part
    (OUT_DIR / "last_run.json").write_text(json.dumps(
        {"channel": args.channel, "video": str(video), "review": review, "title": meta["title"]}))

    if args.dry_run:
        log.info("Dry run: video at %s, not publishing", video)
        notify.send_email(f"[MysteryStudio] Test video: {args.channel} - {meta['title']}",
                          f"Dry run (not published).\nTitle: {meta['title']}\nQuality score: {rec['quality']}\n"
                          f"Run: {notify.run_url()}", attachments=[video])
        return 0
    try:
        if ch["platform"] == "youtube":
            privacy = "private" if review else "public"
            res = yt_upload(cfg, ch["secret_prefix"], video, meta, privacy)
            rec["ids"]["youtube"], rec["privacy"], rec["url"] = res["id"], res["privacy"], res["url"]
            if res["forced_private"]:
                notify.send_email(
                    f"[MysteryStudio] {args.channel}: YouTube forced this video to PRIVATE",
                    "Your Google Cloud project is not audited yet, so YouTube locks API uploads to private.\n"
                    "Apply for the 'YouTube API Services - Audit and Quota Extension' form for this project "
                    "(see SETUP.md step 3). Until then, set videos to Public manually in YouTube Studio.\n"
                    f"Video: {res['url']}")
        else:
            if review:
                log.info("Review mode: Instagram/Facebook skipped; video kept as workflow artifact")
                rec["privacy"] = "review-skipped"
            else:
                errs = []
                for name, fn in (("instagram", publish_instagram), ("facebook", publish_facebook)):
                    try:
                        rec["ids"][name] = fn(cfg, video, meta["caption"])["id"]
                    except AuthError:
                        raise
                    except Exception as e:
                        errs.append(f"{name}: {e}")
                        state.log_failure(f"publish-{name}", str(e))
                rec["privacy"] = "public"
                if errs:
                    state.save()
                    notify.alert_error(args.channel, "meta-publish (partial)", "\n".join(errs))
                    return 1
        state.save()
        if review:
            notify.send_email(f"[MysteryStudio] Review video ready: {args.channel}",
                              f"Title: {meta['title']}\nQuality score: {rec['quality']}\n"
                              f"{rec.get('url', 'Download the video from the workflow run artifacts')}\n"
                              f"Run: {notify.run_url()}\n"
                              f"Review videos so far on this channel: {state.count_published()} / {review_n}",
                              attachments=[video])
        return 0
    except (AuthError, QuotaError) as e:
        state.log_failure("publish", str(e))
        state.save()
        notify.alert_error(args.channel, "publish (needs your attention)", str(e))
        return 1
    except Exception:
        state.log_failure("publish", traceback.format_exc()[-300:])
        state.save()
        notify.alert_error(args.channel, "publish", traceback.format_exc())
        return 1


def cmd_comments(args) -> int:
    cfg = load_config()
    ch = cfg["channels"][args.channel]
    missing = _missing_creds(cfg, args.channel)
    if missing:
        log.warning("%s comments skipped: secrets not set yet (%s)", args.channel, ", ".join(missing))
        return 0
    state = State(args.channel)
    if _meta_token_dead(cfg, args.channel, state):
        return 0
    llm = LLM(cfg)
    try:
        stats = (comments_mod.run_youtube(cfg, llm, state, ch["secret_prefix"]) if ch["platform"] == "youtube"
                 else comments_mod.run_meta(cfg, llm, state))
    except (AuthError, QuotaError) as e:
        notify.alert_error(args.channel, "comments (needs your attention)", str(e))
        return 1
    except Exception:
        notify.alert_error(args.channel, "comments", traceback.format_exc())
        return 1
    log.info("Comments %s: %s", args.channel, stats)
    if stats["flagged"]:
        body = "\n\n".join(f"On '{f['video']}':\n{f['comment']}" for f in stats["flagged"])
        notify.send_email(f"[MysteryStudio] {len(stats['flagged'])} comment(s) need your review on {args.channel}", body)
    return 0


def cmd_insights(args) -> int:
    from . import insights
    cfg = load_config()
    ch = cfg["channels"][args.channel]
    if ch["platform"] != "youtube" or _missing_creds(cfg, args.channel):
        log.warning("%s insights skipped (not a configured YouTube channel)", args.channel)
        return 0
    try:
        res = insights.run(cfg, LLM(cfg), args.channel)
    except Exception:
        notify.alert_error(args.channel, "insights", traceback.format_exc())
        return 1
    notify.send_email(f"[MysteryStudio] Growth insights for {args.channel}",
                      json.dumps({k: res.get(k) for k in ("working", "themes_to_try", "title_formulas", "avoid", "our_learnings")},
                                 indent=1, ensure_ascii=False))
    return 0


def cmd_check(args) -> int:
    """Verify every credential WITHOUT posting anything. Run this first after setting secrets."""
    import requests
    from .errors import AuthError
    cfg = load_config()
    ok_all = True

    def report(name, fn):
        nonlocal ok_all
        try:
            print(f"  OK    {name}: {fn()}")
        except Exception as e:
            ok_all = False
            print(f"  FAIL  {name}: {str(e)[:300]}")

    print("Checking credentials ...")
    report("Gemini", lambda: LLM(cfg).json('Return the JSON {"ok": true}', temperature=0))
    def email():
        if not notify.send_email("[MysteryStudio] test email", "Alerts are working."):
            raise RuntimeError("SMTP_USER / SMTP_APP_PASSWORD not set or Gmail rejected the login")
        return "test email sent - check your inbox"
    report("Email", email)
    for key, ch in cfg["channels"].items():
        if ch["platform"] == "youtube":
            def yt(prefix=ch["secret_prefix"]):
                from .publish_youtube import service
                c = service(prefix).channels().list(part="snippet", mine=True).execute()["items"][0]
                return f"authorised as channel '{c['snippet']['title']}'"
            report(f"{key} (YouTube)", yt)
        else:
            def meta():
                import os
                api = f"https://graph.facebook.com/{cfg['publishing']['meta_graph_version']}"
                t = os.environ["META_PAGE_TOKEN"]
                pg = requests.get(f"{api}/{os.environ['META_PAGE_ID']}", params={"fields": "name", "access_token": t}, timeout=30).json()
                ig = requests.get(f"{api}/{os.environ['META_IG_USER_ID']}", params={"fields": "username", "access_token": t}, timeout=30).json()
                if "error" in pg or "error" in ig:
                    raise AuthError(str(pg.get("error") or ig.get("error")))
                return f"Page '{pg['name']}' + Instagram @{ig['username']}"
            report(f"{key} (Instagram+Facebook)", meta)
    print("ALL GOOD" if ok_all else "Some checks failed - fix the FAIL lines above.")
    return 0 if ok_all else 1


def cmd_report(args) -> int:
    cfg = load_config()
    since = time.time() - 86400
    lines = ["MysteryStudio - last 24 hours", ""]
    for key in cfg["channels"]:
        st = State(key)
        pub = [p for p in st.data["published"] if p.get("ts", 0) >= since]
        fails = [f for f in st.data["failures"] if f["ts"] >= since]
        lines.append(f"{cfg['channels'][key]['label']}: {len(pub)} produced "
                     f"({sum(1 for p in pub if p.get('ids'))} published), {len(fails)} problem(s), "
                     f"{st.count_published()} total")
        lines += [f"   - {p['title']} [{p.get('privacy', '?')}] {p.get('url', '')}" for p in pub]
        lines += [f"   ! {f['stage']}: {f['msg'][:120]}" for f in fails]
    notify.send_email("[MysteryStudio] Daily report", "\n".join(lines))
    print("\n".join(lines))
    return 0


def main(argv=None) -> int:
    setup_logging()
    load_dotenv()
    ap = argparse.ArgumentParser(prog="mysterystudio")
    sub = ap.add_subparsers(required=True)
    r = sub.add_parser("run", help="produce + publish one video")
    r.add_argument("--channel", required=True)
    r.add_argument("--slot", type=int, default=1)
    r.add_argument("--date")
    r.add_argument("--force", action="store_true")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("comments", help="reply to new comments")
    c.add_argument("--channel", required=True)
    c.set_defaults(fn=cmd_comments)
    ins = sub.add_parser("insights", help="analyse own + niche performance")
    ins.add_argument("--channel", required=True)
    ins.set_defaults(fn=cmd_insights)
    ck = sub.add_parser("check", help="verify all credentials without posting")
    ck.set_defaults(fn=cmd_check)
    rp = sub.add_parser("report", help="email a 24h summary")
    rp.set_defaults(fn=cmd_report)
    a = ap.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return a.fn(a)
