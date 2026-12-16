"""Sync diario con Garmin Connect.

1. Descarga sueño, estrés, Body Battery, HRV, FC en reposo, Training Readiness
   y actividades recientes, y los guarda en data/.
2. Sube a Garmin Connect los entrenos de plan/workouts.json y los programa en
   el calendario (se sincronizan solos al reloj).

Credenciales: secretos GARMIN_EMAIL y GARMIN_PASSWORD. Los tokens de sesión se
guardan en ~/.garminconnect (cacheados por el workflow, nunca en el repo).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from garminconnect import Garmin

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
PLAN = ROOT / "plan" / "workouts.json"
UPLOADED = ROOT / "plan" / "uploaded.json"
TOKENS = os.path.expanduser(os.getenv("GARMINTOKENS", "~/.garminconnect"))
TZ = ZoneInfo("Europe/Madrid")
DAYS_BACK = int(os.getenv("DAYS_BACK", "3"))
ACTIVITY_DAYS = int(os.getenv("ACTIVITY_DAYS", "28"))


def dig(obj, *path, default=None):
    for key in path:
        if isinstance(obj, dict):
            obj = obj.get(key)
        elif isinstance(obj, list) and isinstance(key, int) and len(obj) > key:
            obj = obj[key]
        else:
            return default
        if obj is None:
            return default
    return obj


def safe(fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # una métrica que falla no debe tumbar el resto
        print(f"  aviso: {fn.__name__}{args} -> {e}", file=sys.stderr)
        return None


def login() -> Garmin:
    api = Garmin(os.getenv("GARMIN_EMAIL"), os.getenv("GARMIN_PASSWORD"))
    api.login(tokenstore=TOKENS)
    return api


# ---------------------------------------------------------------- datos diarios
def daily(api: Garmin, day: str) -> dict:
    summary = safe(api.get_user_summary, day) or {}
    sleep = safe(api.get_sleep_data, day) or {}
    hrv = safe(api.get_hrv_data, day) or {}
    readiness = safe(api.get_training_readiness, day) or []
    dto = sleep.get("dailySleepDTO") or {}
    secs = dto.get("sleepTimeSeconds")
    tr = readiness[0] if isinstance(readiness, list) and readiness else {}
    return {
        "date": day,
        "sleep": {
            "hours": round(secs / 3600, 2) if secs else None,
            "score": dig(dto, "sleepScores", "overall", "value"),
            "quality": dig(dto, "sleepScores", "overall", "qualifierKey"),
            "deep_min": round((dto.get("deepSleepSeconds") or 0) / 60) or None,
            "rem_min": round((dto.get("remSleepSeconds") or 0) / 60) or None,
            "awake_min": round((dto.get("awakeSleepSeconds") or 0) / 60) or None,
            "avg_overnight_hrv": sleep.get("avgOvernightHrv"),
            "body_battery_change": sleep.get("bodyBatteryChange"),
        },
        "hrv": {
            "status": dig(hrv, "hrvSummary", "status"),
            "last_night_avg": dig(hrv, "hrvSummary", "lastNightAvg"),
            "weekly_avg": dig(hrv, "hrvSummary", "weeklyAvg"),
            "baseline_low": dig(hrv, "hrvSummary", "baseline", "balancedLow"),
            "baseline_high": dig(hrv, "hrvSummary", "baseline", "balancedUpper"),
        },
        "body_battery": {
            "at_wake": summary.get("bodyBatteryAtWakeTime"),
            "high": summary.get("bodyBatteryHighestValue"),
            "low": summary.get("bodyBatteryLowestValue"),
            "latest": summary.get("bodyBatteryMostRecentValue"),
        },
        "stress": {
            "avg": summary.get("averageStressLevel"),
            "max": summary.get("maxStressLevel"),
            "qualifier": summary.get("stressQualifier"),
        },
        "resting_hr": summary.get("restingHeartRate"),
        "resting_hr_7d": summary.get("lastSevenDaysAvgRestingHeartRate"),
        "steps": summary.get("totalSteps"),
        "active_kcal": summary.get("activeKilocalories"),
        "training_readiness": {
            "score": tr.get("score"),
            "level": tr.get("level"),
            "feedback": tr.get("feedbackShort"),
            "recovery_time_h": round(tr["recoveryTime"] / 60, 1) if tr.get("recoveryTime") else None,
        },
    }


def pace(speed):
    if not speed:
        return None
    s = 1000 / speed
    return f"{int(s // 60)}:{int(s % 60):02d}"


def activities(api: Garmin, start: str, end: str) -> list[dict]:
    rows = safe(api.get_activities_by_date, start, end) or []
    out = []
    for a in rows:
        out.append({
            "id": a.get("activityId"),
            "start": a.get("startTimeLocal"),
            "type": dig(a, "activityType", "typeKey"),
            "name": a.get("activityName"),
            "duration_min": round((a.get("duration") or 0) / 60, 1),
            "distance_km": round((a.get("distance") or 0) / 1000, 2) or None,
            "avg_pace_min_km": pace(a.get("averageSpeed")) if dig(a, "activityType", "typeKey", default="").endswith("running") else None,
            "avg_hr": a.get("averageHR"),
            "max_hr": a.get("maxHR"),
            "calories": a.get("calories"),
            "aerobic_te": a.get("aerobicTrainingEffect"),
            "anaerobic_te": a.get("anaerobicTrainingEffect"),
            "training_load": a.get("activityTrainingLoad"),
            "vo2max": a.get("vO2MaxValue"),
            "elevation_gain_m": a.get("elevationGain"),
            "avg_cadence": a.get("averageRunningCadenceInStepsPerMinute"),
        })
    return sorted(out, key=lambda r: r["start"] or "")


def activity_detail(api: Garmin, act: dict) -> dict:
    splits = safe(api.get_activity_splits, str(act["id"])) or {}
    zones = safe(api.get_activity_hr_in_timezones, str(act["id"])) or []
    laps = []
    for lap in splits.get("lapDTOs") or []:
        laps.append({
            "n": lap.get("lapIndex"),
            "intensity": lap.get("intensityType"),
            "km": round((lap.get("distance") or 0) / 1000, 2),
            "min": round((lap.get("duration") or 0) / 60, 2),
            "pace": pace(lap.get("averageSpeed")),
            "avg_hr": lap.get("averageHR"),
            "max_hr": lap.get("maxHR"),
            "cadence": lap.get("averageRunCadence"),
            "elev_gain": lap.get("elevationGain"),
        })
    return {
        "summary": act,
        "laps": laps,
        "hr_zones_min": {z.get("zoneNumber"): round((z.get("secsInZone") or 0) / 60, 1)
                         for z in zones if isinstance(z, dict)},
        "hr_zone_floors": {z.get("zoneNumber"): z.get("zoneLowBoundary") for z in zones if isinstance(z, dict)},
    }


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sync_data(api: Garmin, today: date) -> None:
    latest = None
    for i in range(DAYS_BACK - 1, -1, -1):
        day = (today - timedelta(days=i)).isoformat()
        print(f"Datos de {day}")
        latest = daily(api, day)
        write_json(DATA / "daily" / f"{day}.json", latest)
    start = (today - timedelta(days=ACTIVITY_DAYS)).isoformat()
    acts = activities(api, start, today.isoformat())
    write_json(DATA / "activities.json", acts)
    recent = (today - timedelta(days=3)).isoformat()
    for a in acts:
        target = DATA / "activities" / f"{(a['start'] or '')[:10]}_{a['id']}.json"
        if a["id"] and (a["start"] or "") >= recent and not target.exists():
            print(f"Detalle de actividad {a['id']}")
            write_json(target, activity_detail(api, a))
    metrics = safe(api.get_max_metrics, today.isoformat())
    write_json(DATA / "latest.json", {
        "updated": datetime.now(TZ).isoformat(timespec="minutes"),
        "today": latest,
        "vo2max_running": dig(metrics, 0, "generic", "vo2MaxPreciseValue"),
    })


# ---------------------------------------------------------------- entrenos
def mps(p: str) -> float:
    m, s = p.split(":")
    return 1000 / (int(m) * 60 + int(s))


STEP_TYPES = {
    "warmup": (1, "warmup"), "cooldown": (2, "cooldown"), "interval": (3, "interval"),
    "recovery": (4, "recovery"), "rest": (5, "rest"),
}
NO_TARGET = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}
PACE_TARGET = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6}
HR_TARGET = {"workoutTargetTypeId": 4, "workoutTargetTypeKey": "heart.rate.zone", "displayOrder": 4}


def build_steps(steps: list[dict], counter: list[int]) -> tuple[list[dict], int]:
    out, total = [], 0
    for s in steps:
        counter[0] += 1
        order = counter[0]
        if s["type"] == "repeat":
            children, child_secs = build_steps(s["steps"], counter)
            out.append({
                "type": "RepeatGroupDTO", "stepOrder": order,
                "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                "numberOfIterations": s["times"], "smartRepeat": False,
                "endCondition": {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False},
                "endConditionValue": s["times"], "workoutSteps": children,
            })
            total += child_secs * s["times"]
            continue
        sid, skey = STEP_TYPES[s["type"]]
        step = {
            "type": "ExecutableStepDTO", "stepOrder": order,
            "stepType": {"stepTypeId": sid, "stepTypeKey": skey, "displayOrder": sid},
            "description": s.get("note"),
            "targetType": NO_TARGET,
        }
        if "km" in s:
            step["endCondition"] = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
            step["endConditionValue"] = s["km"] * 1000
            total += int(s["km"] * 400)  # estimación ~6:40/km
        elif "min" in s or "sec" in s:
            secs = s.get("min", 0) * 60 + s.get("sec", 0)
            step["endCondition"] = {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2, "displayable": True}
            step["endConditionValue"] = secs
            total += secs
        else:
            step["endCondition"] = {"conditionTypeId": 1, "conditionTypeKey": "lap.button", "displayOrder": 1, "displayable": True}
        if "pace" in s:  # ["6:50", "6:15"] lento -> rápido
            slow, fast = s["pace"]
            step["targetType"] = PACE_TARGET
            step["targetValueOne"] = mps(slow)
            step["targetValueTwo"] = mps(fast)
        elif "hr" in s:  # [135, 150] pulsaciones
            step["targetType"] = HR_TARGET
            step["targetValueOne"], step["targetValueTwo"] = s["hr"]
        out.append({k: v for k, v in step.items() if v is not None})
    return out, total


def to_garmin(w: dict) -> dict:
    steps, secs = build_steps(w["steps"], [0])
    running = {"sportTypeId": 1, "sportTypeKey": "running", "displayOrder": 1}
    return {
        "workoutName": f"{w['date'][5:]} {w['name']}"[:40],
        "description": w.get("description"),
        "sportType": running,
        "estimatedDurationInSecs": secs,
        "workoutSegments": [{"segmentOrder": 1, "sportType": running, "workoutSteps": steps}],
    }


def fingerprint(w: dict) -> str:
    return hashlib.sha1(json.dumps(w, sort_keys=True).encode()).hexdigest()[:12]


def sync_workouts(api: Garmin, today: date) -> None:
    plan = json.loads(PLAN.read_text(encoding="utf-8")) if PLAN.exists() else []
    state = json.loads(UPLOADED.read_text(encoding="utf-8")) if UPLOADED.exists() else {}
    wanted = {f"{w['date']}|{w['name']}": w for w in plan if w["date"] >= today.isoformat()}

    # Borra los que han cambiado o ya no están en el plan (solo futuros).
    for key, info in list(state.items()):
        if info["date"] < today.isoformat():
            continue
        w = wanted.get(key)
        if w is None or fingerprint(w) != info["hash"]:
            print(f"Quitando {key}")
            safe(api.delete_workout, info["workout_id"])
            del state[key]

    for key, w in wanted.items():
        if key in state:
            continue
        print(f"Subiendo {key}")
        res = api.upload_workout(to_garmin(w))
        wid = res["workoutId"]
        api.schedule_workout(wid, w["date"])
        state[key] = {"date": w["date"], "workout_id": wid, "hash": fingerprint(w)}

    # Limpieza: entrenos pasados de hace más de 14 días.
    cutoff = (today - timedelta(days=14)).isoformat()
    for key, info in list(state.items()):
        if info["date"] < cutoff:
            safe(api.delete_workout, info["workout_id"])
            del state[key]

    write_json(UPLOADED, dict(sorted(state.items())))


def sync_plans(api: Garmin, today: date) -> None:
    """Guarda los planes de Garmin activos y borra los de DELETE_PLAN_IDS."""
    for pid in filter(None, os.getenv("DELETE_PLAN_IDS", "").replace(",", " ").split()):
        print(f"Borrando plan de Garmin {pid}")
        api.delete_training_plan(pid)
    for eid in filter(None, os.getenv("DELETE_EVENT_IDS", "").replace(",", " ").split()):
        print(f"Borrando evento de Garmin {eid}")
        api.delete_calendar_event(eid)
    active = safe(api.get_active_training_plans, today.isoformat()) or {}
    mine = safe(api.get_training_plans, 50) or {}
    end = (today + timedelta(days=90)).isoformat()
    weeks = [safe(api.get_calendar_week, (today + timedelta(days=7 * i)).isoformat()) for i in range(10)]
    write_json(DATA / "training_plans_raw.json", {
        "active": active, "all": mine,
        "workouts": safe(lambda: api.get_workouts(0, 100, include_atp=True)),
        "events": safe(api.get_calendar_events, today.isoformat(), end),
        "calendar_weeks": weeks,
        "upcoming_events": safe(api.get_upcoming_events),
        "primary_event": safe(api.get_primary_event),
        "plans_scheduled": safe(lambda: api.get_training_plans(50, status="Scheduled")),
    })
    plans = [{
        "id": p.get("trainingPlanId"),
        "name": p.get("name"),
        "type": dig(p, "trainingType", "typeKey"),
        "category": p.get("trainingPlanCategory"),
        "start": p.get("startDate"),
        "end": p.get("endDate"),
        "status": p.get("trainingStatus", {}).get("statusKey") if isinstance(p.get("trainingStatus"), dict) else p.get("trainingStatus"),
    } for p in active.get("trainingPlanList") or []]
    write_json(DATA / "training_plans.json", plans)
    print(json.dumps(plans, ensure_ascii=False))


def main() -> None:
    today = datetime.now(TZ).date()
    api = login()
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("all", "data"):
        sync_data(api, today)
    if mode in ("all", "workouts"):
        sync_workouts(api, today)
    if mode in ("all", "plans"):
        sync_plans(api, today)


if __name__ == "__main__":
    main()
