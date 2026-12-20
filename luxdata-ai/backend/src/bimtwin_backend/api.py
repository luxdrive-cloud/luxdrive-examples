"""HTTP surface for S1: live telemetry and alarms.

    GET  /healthz                 liveness + tick stats
    GET  /meta                    document, mapping provenance, what is NOT measurable
    GET  /tags                    tag catalogue, filterable
    GET  /tags/{id}/history       trend series for one tag
    GET  /values                  every current value
    GET  /alarms                  active alarms + counts + per-asset worst priority
    POST /alarms/{id}/ack         acknowledge
    POST /alarms/{id}/shelve      silence for a bounded time, reason required
    POST /alarms/{id}/unshelve    bring it back early
    GET  /alarms/shelved          what is currently silenced, and until when
    GET  /workorders              raised work, open and closed
    POST /workorders              raise one against an asset or an alarm
    POST /workorders/{id}/close   close it
    GET  /energy                  S4 consumption and efficiency drift
    GET  /forecast                S2 time-to-threshold and ride-through
    POST /isolation               S3 minimum cut, staged order, permissibility
    GET  /groups                  redundancy groups and their current margin
    GET  /scenarios               canned fault scenarios
    POST /scenarios/{name}        inject one
    GET  /faults                  what is currently injected
    DELETE /faults                clear everything
    GET  /events                  SSE: values and alarm changes, live
"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from . import alarms as alarms_mod
from . import capacities
from . import forecast as forecast_mod
from . import isolation
from . import model as model_mod
from . import runtime as runtime_mod
from .simulator import Simulator
from .tags import UNSUPPORTED
from . import workorders as wo_mod


def create_app(
    twin_path: Path,
    interval: float = 1.0,
    speedup: float = 1.0,
    cors_origins: list[str] | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        twin = model_mod.load(twin_path)
        rt = runtime_mod.build(twin, interval=interval, speedup=speedup)
        app.state.twin = twin
        app.state.rt = rt
        # Replayed from the append-only log, so work raised before a restart is
        # still open afterwards.
        app.state.workorders = wo_mod.WorkOrderBook.load(wo_mod.default_path(twin_path))
        await rt.start()
        print(f"[bimtwin] {len(twin.tags)} tags bound across "
              f"{len(twin.tags_by_asset)} assets; tick {interval}s")
        try:
            yield
        finally:
            await rt.stop()

    app = FastAPI(
        title="BimTwin telemetry & alarms",
        version="0.1.0",
        description="S1: 실시간 감시 및 경보. 읽기 전용 — 설비를 제어하지 않습니다.",
        lifespan=lifespan,
    )

    # The viewer is served by Vite on another port during development.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["http://127.0.0.1:5180", "http://localhost:5180"],
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
    )

    def rt(request: Request) -> runtime_mod.Runtime:
        return request.app.state.rt

    # --- meta ------------------------------------------------------------

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        return {"status": "ok", **rt(request).stats()}

    @app.get("/meta")
    async def meta(request: Request) -> dict[str, Any]:
        twin = request.app.state.twin
        runtime = rt(request)
        return {
            "document": twin.document,
            "mapping": twin.raw.get("mapping"),
            "counts": {
                "assets": len(twin.assets_by_uid),
                "instrumentedAssets": len(twin.tags_by_asset),
                "tags": len(twin.tags),
                "redundancyGroups": len(twin.groups),
            },
            "source": runtime.source.name,
            # Stated, not silently omitted: a dashboard that quietly leaves
            # out zone CO2 reads as "the air is fine".
            "unsupportedMeasurements": UNSUPPORTED,
            "readOnly": True,
        }

    # --- tags ------------------------------------------------------------

    @app.get("/tags")
    async def tags(
        request: Request,
        system: str | None = None,
        role: str | None = None,
        level: str | None = None,
        kind: str | None = None,
        with_geometry: bool | None = Query(default=None, alias="withGeometry"),
        limit: int = Query(default=500, ge=1, le=10000),
    ) -> dict[str, Any]:
        twin = request.app.state.twin
        latest = rt(request).source.latest()
        selected = []
        for tag in twin.tags.values():
            if system and tag.system != system:
                continue
            if role and tag.role != role:
                continue
            if level and tag.level != level:
                continue
            if kind and tag.spec.kind != kind:
                continue
            if with_geometry is not None and tag.has_geometry != with_geometry:
                continue
            selected.append(tag)

        return {
            "matched": len(selected),
            "returned": min(len(selected), limit),
            "tags": [_tag_to_dict(t, latest.get(t.id)) for t in selected[:limit]],
        }

    @app.get("/tags/{tag_id}/history")
    async def history(request: Request, tag_id: str) -> dict[str, Any]:
        twin = request.app.state.twin
        tag = twin.tags.get(tag_id)
        if tag is None:
            raise HTTPException(404, f"no such tag: {tag_id}")
        series = list(rt(request).history.get(tag_id, []))
        return {
            "tag": _tag_to_dict(tag, rt(request).source.latest().get(tag_id)),
            "points": [{"t": t, "v": v} for t, v in series],
        }

    @app.get("/values")
    async def values(request: Request) -> dict[str, Any]:
        latest = rt(request).source.latest()
        return {
            "t": time.time(),
            "values": {tag_id: r.value for tag_id, r in latest.items()},
            "quality": {
                tag_id: r.quality for tag_id, r in latest.items() if r.quality != "good"
            },
        }

    # --- alarms ----------------------------------------------------------

    @app.get("/alarms")
    async def alarms(
        request: Request,
        include_history: bool = Query(default=False, alias="includeHistory"),
    ) -> dict[str, Any]:
        runtime = rt(request)
        payload: dict[str, Any] = {
            "active": [runtime_mod.alarm_to_dict(a) for a in runtime.alarms.active()],
            "counts": runtime.alarms.counts(),
            "assetAlarmState": runtime.asset_alarm_state(),
        }
        if include_history:
            payload["history"] = [
                runtime_mod.alarm_to_dict(a) for a in runtime.alarms.history()
            ]
        return payload

    @app.post("/alarms/{alarm_id}/ack")
    async def ack(request: Request, alarm_id: str, who: str = "operator") -> dict[str, Any]:
        alarm = rt(request).alarms.acknowledge(alarm_id, who, time.time())
        if alarm is None:
            raise HTTPException(409, "alarm is not in a state that can be acknowledged")
        return runtime_mod.alarm_to_dict(alarm)

    @app.post("/alarms/{alarm_id}/shelve")
    async def shelve(alarm_id: str, request: Request) -> dict[str, Any]:
        """Silence an alarm for a bounded time, with a reason on the record.

        Refuses an empty reason, a safety-consequence alarm, and anything
        longer than one shift. Each refusal is a 400 naming the cause rather
        than a silent no-op, because an operator who thinks they shelved
        something and did not is worse off than one who was told no.
        """
        body = await request.json() if await request.body() else {}
        runtime = rt(request)
        alarm, refusal = runtime.alarms.shelve(
            alarm_id,
            who=body.get("by") or "viewer",
            reason=body.get("reason") or "",
            duration_sec=float(body.get("durationSec") or 0),
            now=time.time(),
        )
        if refusal:
            raise HTTPException(status_code=400, detail=refusal)
        return runtime_mod.alarm_to_dict(alarm)

    @app.post("/alarms/{alarm_id}/unshelve")
    async def unshelve(alarm_id: str, request: Request) -> dict[str, Any]:
        runtime = rt(request)
        alarm = runtime.alarms.unshelve(alarm_id, time.time())
        if alarm is None:
            raise HTTPException(status_code=404, detail="not a shelved alarm")
        return runtime_mod.alarm_to_dict(alarm)

    @app.get("/alarms/shelved")
    async def shelved(request: Request) -> dict[str, Any]:
        runtime = rt(request)
        return {
            "shelved": [runtime_mod.alarm_to_dict(a) for a in runtime.alarms.shelved()],
            "maxShelveSec": alarms_mod.MAX_SHELVE_SEC,
            "note": (
                "보류는 반드시 만료됩니다. 사유 없는 보류와 안전 등급 경보 보류는 "
                "거부되며, 최대 1교대(8시간)를 넘길 수 없습니다."
            ),
        }

    @app.get("/workorders")
    async def list_workorders(request: Request, status: str | None = None) -> dict[str, Any]:
        book = request.app.state.workorders
        rows = book.list(status if status in ("open", "closed") else None)
        return {
            "workOrders": [o.to_dict() for o in rows],
            "open": sum(1 for o in book.orders.values() if o.status == "open"),
            "openElementIds": sorted(book.open_element_ids()),
        }

    @app.post("/workorders")
    async def create_workorder(request: Request) -> dict[str, Any]:
        """Raise a work order against an asset, optionally from an alarm.

        Creation only - PRD §4.2 keeps CMMS integration out of v1.
        """
        body = await request.json() if await request.body() else {}
        twin = request.app.state.twin
        book = request.app.state.workorders

        asset = None
        uid = body.get("assetUid")
        element_id = body.get("elementId")
        if uid:
            asset = twin.assets_by_uid.get(uid)
        elif isinstance(element_id, int):
            asset = twin.assets_by_element.get(element_id)

        order, refusal = book.create(
            title=body.get("title") or "",
            created_by=body.get("by") or "viewer",
            asset=asset,
            priority=body.get("priority") or "P3",
            note=body.get("note") or "",
            source_alarm_id=body.get("sourceAlarmId"),
        )
        if refusal:
            raise HTTPException(status_code=400, detail=refusal)
        return order.to_dict()

    @app.post("/workorders/{order_id}/close")
    async def close_workorder(order_id: str, request: Request) -> dict[str, Any]:
        body = await request.json() if await request.body() else {}
        book = request.app.state.workorders
        order, refusal = book.close(
            order_id, who=body.get("by") or "viewer", closing_note=body.get("note") or ""
        )
        if refusal:
            raise HTTPException(status_code=400, detail=refusal)
        return order.to_dict()

    @app.get("/forecast")
    async def forecast_endpoint(request: Request) -> dict[str, Any]:
        """S2 timing: how long until a limit, and how long a source could be lost.

        Ships the D-4 assumptions alongside the numbers derived from them. A
        ride-through figure gets acted on under time pressure, so "measured" and
        "assumed" have to be distinguishable at the point of use, not buried in
        a config file.
        """
        runtime = rt(request)
        twin = request.app.state.twin
        latest = runtime.source.latest()
        return {
            "t": time.time(),
            "projections": forecast_mod.projections(twin, runtime.history, latest),
            "rideThrough": forecast_mod.ride_through(twin, latest, list(twin.groups.values())),
            "assumptions": capacities.manifest(),
            "note": (
                "도달 시각은 관측된 추세의 1차 외삽입니다(가정 없음, R² 하한 미달 시 "
                "보고하지 않음). ride-through는 1차 열수지이며 구역 열용량이 가정값입니다 "
                "— 운영 판단용 근사치이지 보증된 시한이 아닙니다."
            ),
        }

    @app.get("/energy")
    async def energy(request: Request, limit: int = 0) -> dict[str, Any]:
        """S4 consumption and efficiency drift.

        `limit` trims the per-asset list; the system rollup and the degraded
        list are always complete, because those are what a monthly review reads.
        """
        runtime = rt(request)
        if runtime.energy is None:
            return {"error": "energy accounting is not running"}
        return runtime.energy.snapshot(limit=max(0, limit))

    @app.post("/isolation")
    async def isolation_plan(request: Request) -> dict[str, Any]:
        """S3: the minimum set of devices that separates an asset from its supply.

        POST because the answer depends on live state - what is running, what
        work is open - so it is not a cacheable resource. Read-only all the same:
        this returns a procedure for a person to execute. BimTwin never writes a
        control signal (PRD §4.3).
        """
        body = await request.json() if await request.body() else {}
        twin = request.app.state.twin
        uid = body.get("assetUid")
        element_id = body.get("elementId")
        if not uid and isinstance(element_id, int):
            asset = twin.assets_by_element.get(element_id)
            uid = asset.get("uid") if asset else None
        if not uid:
            raise HTTPException(
                status_code=400, detail="assetUid or elementId is required"
            )

        book = request.app.state.workorders
        try:
            result = isolation.plan(
                twin,
                uid,
                latest=rt(request).source.latest(),
                open_work_orders=book.list("open"),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"unknown asset: {uid}")
        return {"t": time.time(), **result, "readOnly": True}

    @app.get("/groups")
    async def groups(request: Request) -> dict[str, Any]:
        """Declared duty pools. Empty here, and that is the finding.

        An empty list must not be read as "redundancy is fine" - it means this
        building declares no spare equipment at all, so losing any one unit
        loses what it serves.
        """
        twin = request.app.state.twin
        return {
            "groups": [
                {
                    "id": g.id,
                    "label": g.label,
                    "role": g.role,
                    "system": g.system,
                    "members": g.members,
                    "memberCount": len(g.members),
                    "required": g.required,
                    "spare": g.spare_count,
                }
                for g in twin.groups.values()
            ],
            "note": (
                "이 건물에는 선언된 예비기가 없습니다. VRF 실외기 14대는 각자 담당 "
                "구역을 가지며 냉매 회로가 분리돼 있어(실측) 서로를 대신하지 "
                "못하고, 배기팬도 1:1 담당입니다. 목록이 비어 있는 것은 "
                "'이중화가 충분하다'가 아니라 '이중화가 없다'는 뜻입니다."
                if not twin.groups else
                "이중화 그룹은 설계 기준에 선언된 것만 집계합니다."
            ),
        }

    # --- faults ----------------------------------------------------------

    @app.get("/scenarios")
    async def scenarios() -> dict[str, Any]:
        return {
            "scenarios": [
                {"name": name, **{k: v for k, v in spec.items() if k in ("label", "description")}}
                for name, spec in runtime_mod.SCENARIOS.items()
            ]
        }

    @app.post("/scenarios/{name}")
    async def run_scenario(request: Request, name: str) -> dict[str, Any]:
        try:
            injected = runtime_mod.run_scenario(rt(request), name)
        except KeyError:
            raise HTTPException(404, f"no such scenario: {name}") from None
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from None
        if not injected:
            raise HTTPException(
                409,
                f"'{name}' matched no asset in this model. The sample model lacks "
                f"the equipment this scenario targets.",
            )
        return {"scenario": name, "injected": injected}

    @app.get("/faults")
    async def faults(request: Request) -> dict[str, Any]:
        source = rt(request).source
        if not isinstance(source, Simulator):
            return {"faults": [], "note": "live source: faults are not injectable"}
        return {"faults": source.active_faults()}

    @app.delete("/faults")
    async def clear_faults(request: Request) -> dict[str, Any]:
        source = rt(request).source
        if not isinstance(source, Simulator):
            raise HTTPException(409, "live source: nothing to clear")
        return {"cleared": source.clear_all()}

    # --- SSE -------------------------------------------------------------

    @app.get("/events")
    async def events(request: Request) -> StreamingResponse:
        runtime = rt(request)

        async def generate() -> AsyncIterator[bytes]:
            queue = runtime.subscribe()
            try:
                # Snapshot first so a client that connects mid-run is not blind
                # until something changes.
                latest = runtime.source.latest()
                yield _sse({
                    "type": "snapshot",
                    "t": time.time(),
                    "values": {k: r.value for k, r in latest.items()},
                    "quality": {k: r.quality for k, r in latest.items() if r.quality != "good"},
                    "alarms": [runtime_mod.alarm_to_dict(a) for a in runtime.alarms.active()],
                    "alarmCounts": runtime.alarms.counts(),
                    "assetAlarmState": runtime.asset_alarm_state(),
                })
                while True:
                    if await request.is_disconnected():
                        return
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield b": keep-alive\n\n"
                        continue
                    yield _sse(payload)
            finally:
                runtime.unsubscribe(queue)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def _tag_to_dict(tag, reading) -> dict[str, Any]:
    spec = tag.spec
    return {
        "id": tag.id,
        "label": spec.label,
        "unit": spec.unit,
        "kind": spec.kind,
        "assetTag": tag.asset_tag,
        "assetUid": tag.asset_uid,
        "elementId": tag.element_id,
        "role": tag.role,
        "system": tag.system,
        "systemLabel": tag.system_label,
        "level": tag.level,
        "hasGeometry": tag.has_geometry,
        "family": tag.family,
        "typeName": tag.type_name,
        "nominal": spec.nominal,
        "span": list(spec.span),
        "thresholds": {
            "loLo": spec.thresholds.lo_lo,
            "lo": spec.thresholds.lo,
            "hi": spec.thresholds.hi,
            "hiHi": spec.thresholds.hi_hi,
        },
        "consequence": spec.consequence,
        "value": reading.value if reading else None,
        "quality": reading.quality if reading else None,
    }


def _sse(payload: dict) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n".encode("utf-8")
