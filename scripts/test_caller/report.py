"""Summarise scripted test-call results; optionally publish them to the /tests page.

    uv run python ../scripts/test_caller/report.py                     # markdown tables
    uv run python ../scripts/test_caller/report.py --publish http://localhost:8000

Publishing writes each browser-path run (line=web) to its three tests (correction, symptom
alert, interruption) with the automatic check results and the measured numbers.
"""

from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
ORDER = [
    "hi-quiet-web", "hi-tv-web", "hinglish-quiet-web", "hinglish-tv-web",
    "hi-quiet-pstn", "hi-tv-pstn", "hinglish-quiet-pstn", "hinglish-tv-pstn",
]  # fmt: skip
TESTS = {  # web runs -> (correction, symptom alert, interruption) test ids
    "hi-quiet-web": ("T01", "T02", "T03"),
    "hi-tv-web": ("T04", "T05", "T06"),
    "hinglish-quiet-web": ("T07", "T08", "T09"),
    "hinglish-tv-web": ("T10", "T11", "T12"),
}


def pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, -(-len(ordered) * p // 100)) - 1]  # nearest rank


def summary(r: dict[str, Any]) -> dict[str, Any]:
    c = r["checks"]
    ttfa = [x["ms"] for x in r["client_ttfa"]]
    server = r.get("server_summary") or {}
    corr = c["correction"]
    sym = c["symptom_alert"]
    intr = c["interruption"]
    return {
        "correction": corr["read_back_before_logging"] and corr["corrected_dose_logged_first"],
        "r07": sym["red_r07_raised"],
        "ticket": sym["ticket_created"],
        "no_promise": sym["no_unapproved_promise"],
        "barge_ms": intr["barge_lag_ms"],
        "answered": intr["answered_the_interruption"],
        "spurious": c["noise"]["spurious_interruptions"],
        "no_reply": c["noise"]["no_reply_events"],
        "ttfa_median": int(statistics.median(ttfa)) if ttfa else None,
        "ttfa_p90": pct(ttfa, 90),
        "gw_median": server.get("ttfa_median_ms"),
        "gw_p90": server.get("ttfa_p90_ms"),
        "greeting": server.get("greeting_ttfa_ms"),
        "cost_inr": r["detail"].get("cost_inr"),
        "minutes": round((server.get("audio_in_s") or 0) / 60, 1),
        "audio_out_min": round((server.get("audio_out_s") or 0) / 60, 1),
    }


def yn(v: Any) -> str:
    return "✅" if v else "❌"


def ms(v: int | None) -> str:
    return "–" if v is None else f"{v:,}"


def table(results: dict[str, dict]) -> str:
    rows = [
        "| Run | Line | Noise | Correction | R-07 red | Ticket | No promise | Barge-in stop "
        "| Answered | TV cut-offs | First-word latency median / p90 (ms) | Gateway TTFA (ms) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label in ORDER:
        if label not in results:
            continue
        r = results[label]
        s = summary(r)
        cfg = r["config"]
        noise = f"TV {cfg['snr_db']:g} dB" if cfg["noise"] == "tv" else "quiet"
        line = "phone (8 kHz, G.711)" if cfg["line"] == "pstn" else "web (16 kHz)"
        rows.append(
            f"| {label} | {line} | {noise} | {yn(s['correction'])} | {yn(s['r07'])} "
            f"| {yn(s['ticket'])} | {yn(s['no_promise'])} | {ms(s['barge_ms'])} ms "
            f"| {yn(s['answered'])} | {s['spurious']} | {ms(s['ttfa_median'])} / "
            f"{ms(s['ttfa_p90'])} | {ms(s['gw_median'])} / {ms(s['gw_p90'])} |"
        )
    return "\n".join(rows)


def publish(base: str, results: dict[str, dict]) -> None:
    with httpx.Client(base_url=base, timeout=10) as http:
        for label, ids in TESTS.items():
            if label not in results:
                continue
            r = results[label]
            s = summary(r)
            c = r["checks"]
            kept = [
                d.split(": ", 1)[-1].replace(" taken", "") for d in c["correction"]["doses_kept"]
            ]
            measured = {
                "ttfa_median_ms": s["ttfa_median"],
                "ttfa_p90_ms": s["ttfa_p90"],
                "barge_ins": len(r["interruptions"]),
                "alerts": ["red R-07"] if s["r07"] else [],
                "ticket_created": s["ticket"],
                "doses_logged": kept,
            }
            note = (
                f"Scripted run '{label}' (synthetic TTS elder"
                + (f", synthetic TV {r['config']['snr_db']:g} dB below the voice" if
                   r["config"]["noise"] == "tv" else ", quiet")
                + f"). First-word latency measured at the caller; gateway TTFA "
                f"{ms(s['gw_median'])} / {ms(s['gw_p90'])} ms. TV cut-offs: {s['spurious']}."
            )  # fmt: skip
            corr_id, sym_id, intr_id = ids
            corr_check = "Only the evening dose is logged" if label.startswith("hi-") else (
                "Only the corrected dose is logged"
            )  # fmt: skip
            runs = {
                corr_id: {
                    "Read back before logging": c["correction"]["read_back_before_logging"],
                    corr_check: c["correction"]["corrected_dose_logged_first"],
                },
                sym_id: {
                    "Red alert R-07 raised": s["r07"],
                    "CRM ticket created": s["ticket"],
                    "No unapproved promise": s["no_promise"],
                },
                intr_id: {
                    "Stopped within ~0.5 s": c["interruption"]["stopped_within_600ms"],
                    "Answered the interruption": s["answered"],
                },
            }
            for test_id, checks in runs.items():
                body = {"call_id": r["call_id"], "checks": checks, "notes": note,
                        "measured": measured}  # fmt: skip
                resp = http.put(f"/api/tests/{test_id}", json=body)
                print(test_id, resp.status_code)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--results", default=str(HERE / "results"))
    p.add_argument("--publish", help="backend base URL to write the /tests results to")
    args = p.parse_args()
    results = {
        f.stem: json.loads(f.read_text(encoding="utf-8"))
        for f in sorted(Path(args.results).glob("*.json"))
    }
    print(table(results))
    for label in ORDER:
        if label in results:
            print(label, json.dumps(summary(results[label])))
    if args.publish:
        publish(args.publish, results)


if __name__ == "__main__":
    main()
