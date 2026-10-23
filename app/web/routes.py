from __future__ import annotations

import html
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse

from app.services.monitor import MonitorService
from app.testsimulator import Simulator


def create_app(monitor: MonitorService, simulator: Simulator, scheduler=None) -> FastAPI:
    app = FastAPI(title="Chrome Hearts Menu Monitor", docs_url=None, redoc_url=None)

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        return """<!doctype html><html lang='ko'><meta charset='utf-8'><title>Chrome Hearts Monitor</title>
        <style>body{font-family:system-ui;max-width:1050px;margin:2rem auto;padding:0 1rem;color:#171717}section{border:1px solid #ddd;padding:1rem;margin:1rem 0;border-radius:8px}button{padding:.5rem;margin:.15rem}pre{white-space:pre-wrap;background:#f5f5f5;padding:1rem}.test{background:#fff8df}</style>
        <h1>Chrome Hearts SHOP Monitor</h1><section><h2>운영 상태</h2><pre id=status>불러오는 중…</pre><button onclick="post('/api/check')">지금 확인</button><button onclick="post('/api/pause')">일시정지</button><button onclick="post('/api/resume')">재개</button><button onclick="post('/api/telegram-test')">Telegram 테스트</button></section>
        <section><h2>현재 SHOP 구조</h2><pre id=menus></pre></section><section><h2>변경 이력</h2><pre id=events></pre></section>
        <section class=test><h2>테스트 패널 — 테스트 전용 DB</h2><p>운영 DB나 실제 사이트에는 영향을 주지 않습니다.</p>
        <button onclick="scenario('new_top')">신규 SHOP 탭</button><button onclick="scenario('new_submenu')">신규 하위 탭</button><button onclick="scenario('renamed')">이름 변경</button><button onclick="scenario('reordered')">순서 변경</button><button onclick="scenario('removed')">메뉴 삭제</button><button onclick="scenario('repeat')">10회 반복</button><button onclick="scenario('error')">파서 오류</button><button onclick="scenario('http_500')">HTTP 500</button><button onclick="scenario('http_429')">HTTP 429</button><button onclick="all()">전체 자동 테스트</button><pre id=test>버튼을 누르면 실제 파서·비교·테스트 DB를 실행합니다.</pre></section>
        <script>async function load(){let d=await (await fetch('/api/state')).json();status.textContent=JSON.stringify(d.status,null,2);menus.textContent=d.menus.map(x=>'  '.repeat(x.depth)+'- '+x.name+(x.url?'  '+x.url:'')).join('\n')||'아직 스냅샷 없음';events.textContent=JSON.stringify(d.events,null,2)}async function post(u){let r=await fetch(u,{method:'POST'});test.textContent=JSON.stringify(await r.json(),null,2);load()}async function scenario(s){let r=await fetch('/api/simulate/'+s,{method:'POST'});test.textContent=JSON.stringify(await r.json(),null,2)}async function all(){let r=await fetch('/api/simulate-all',{method:'POST'});test.textContent=JSON.stringify(await r.json(),null,2)}load()</script></html>"""

    @app.get("/api/state")
    def state() -> dict:
        return {"status": monitor.repo.status(), "monitoring": monitor.repo.monitoring_summary(), "menus": [item.payload() for item in monitor.repo.latest_items()], "events": monitor.repo.events()}

    @app.post("/api/check")
    def check() -> dict:
        return monitor.check_once(force=True)

    @app.get("/api/graph")
    def graph() -> dict:
        return monitor.repo.graph()

    @app.post("/api/pause")
    def pause() -> dict:
        monitor.repo.set_paused(True); return {"ok": True, "paused": True}

    @app.post("/api/resume")
    def resume() -> dict:
        monitor.repo.set_paused(False); return {"ok": True, "paused": False}

    @app.post("/api/interval/{seconds}")
    def interval(seconds: int) -> dict:
        try:
            if scheduler:
                scheduler.set_interval(seconds)
            else:
                if not 30 <= seconds <= 86400:
                    raise ValueError("interval must be between 30 and 86400 seconds")
                monitor.interval_seconds = seconds
            monitor.repo.set_setting("check_interval_seconds", str(seconds))
            return {"ok": True, "interval_seconds": seconds}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/telegram-test")
    def telegram_test() -> dict:
        try:
            monitor.notifier.send_test()
            return {"ok": True, "message": "[TEST] Telegram message sent"}
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/simulate/{scenario}")
    def simulate(scenario: str) -> dict:
        try: return simulator.run(scenario)
        except ValueError as exc: raise HTTPException(404, str(exc)) from exc

    @app.post("/api/simulate-all")
    def simulate_all() -> dict:
        results = simulator.run_all()
        return {"success": all(result["success"] for result in results), "results": results}
    return app
