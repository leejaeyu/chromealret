"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { loginUrlFor } from "../../lib/authRedirect";
import { isMeasuredPoint, measuredSegments } from "../../lib/stockChart";

type Point = {
  time: string;
  status: "EXACT" | "LOWER_BOUND" | "OUT_OF_STOCK" | "UNSTABLE" | string;
  value: number | null;
  quantity: number | null;
  lower_bound: number | null;
  appearance_number: number;
};
type Series = { variant_id: string; label: string; points: Point[] };
type Product = {
  appearance_id: number;
  tracking_key: string;
  product_key: string;
  appearance_number: number;
  product_name: string;
  product_url: string;
  status: string;
  active: boolean;
  started_at: string;
  ended_at: string | null;
  end_reason: string | null;
  next_run_at: string | null;
  last_finished_at: string | null;
  last_error?: string | null;
  series: Series[];
};
type StockResponse = { hours: number; products: Product[] };

const COLORS = ["#b52f38", "#2c6f91", "#a97822", "#4f7b5b", "#765884", "#c1643f", "#343434", "#7d6a5f"];
const DEFAULT_CHART_WIDTH = 960;

function formatDate(value: string | null | undefined) {
  if (!value) return "—";
  return new Date(value).toLocaleString("ko-KR", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function quantityLabel(point?: Point) {
  if (!point) return "기록 없음";
  if (point.status === "LOWER_BOUND") return `${point.lower_bound?.toLocaleString() ?? "?"}개 이상`;
  if (point.status === "UNSTABLE") return "측정 불안정";
  if (point.status === "OUT_OF_STOCK") return "품절";
  if (point.status === "EXACT") return `${point.quantity?.toLocaleString() ?? "?"}개`;
  return point.status;
}

function StockChart({ product }: { product: Product }) {
  const chartHost = useRef<HTMLDivElement>(null);
  const [chartWidth, setChartWidth] = useState(DEFAULT_CHART_WIDTH);
  useEffect(() => {
    const host = chartHost.current;
    if (!host) return;
    const updateWidth = () => setChartWidth(Math.max(300, Math.floor(host.getBoundingClientRect().width)));
    updateWidth();
    const observer = new ResizeObserver(updateWidth);
    observer.observe(host);
    return () => observer.disconnect();
  }, []);

  const compact = chartWidth < 620;
  const width = chartWidth;
  const height = compact ? 360 : 420;
  const basePad = compact
    ? { left: 43, right: 56, top: 30, bottom: 56 }
    : { left: 62, right: 88, top: 34, bottom: 56 };
  const allPoints = product.series.flatMap(series => series.points);
  const isExactPoint = (point: Point) => isMeasuredPoint(point);
  const plotSeries = product.series.filter(series => series.points.some(isExactPoint));
  const numeric = plotSeries.flatMap(series => series.points).filter(isExactPoint);
  const lowerBoundSeries = product.series.filter(series => series.points.some(point => point.status === "LOWER_BOUND"));
  const unstableSeries = product.series.filter(series => series.points.at(-1)?.status === "UNSTABLE");
  const plotTop = lowerBoundSeries.length ? Math.max(98, 46 + lowerBoundSeries.length * 16) : basePad.top;
  const pad = { ...basePad, top: plotTop };
  const timestamps = allPoints.map(point => new Date(point.time).getTime()).filter(Number.isFinite);
  const now = Date.now();
  const minTime = Math.min(...timestamps, now - 60_000);
  const endedAt = product.ended_at ? new Date(product.ended_at).getTime() : null;
  const maxTime = product.active ? Math.max(...timestamps, now) : Math.max(...timestamps, endedAt || now);
  const span = Math.max(1, maxTime - minTime);
  const yMaxRaw = Math.max(1, ...numeric.map(point => Number(point.value)));
  const yStep = yMaxRaw <= 20 ? 5 : yMaxRaw <= 100 ? 20 : yMaxRaw <= 250 ? 50 : yMaxRaw <= 500 ? 100 : 250;
  const yMax = Math.max(yStep * 2, Math.ceil((yMaxRaw * 1.12) / yStep) * yStep);
  const x = (time: string | number) => pad.left + ((new Date(time).getTime() - minTime) / span) * (width - pad.left - pad.right);
  const y = (value: number) => height - pad.bottom - (value / yMax) * (height - pad.top - pad.bottom);
  const yTicks = Array.from({ length: Math.floor(yMax / yStep) + 1 }, (_, index) => index * yStep);
  const xTickRates = compact ? [0, 0.5, 1] : [0, 1 / 3, 2 / 3, 1];
  const xTicks = xTickRates.map(rate => minTime + span * rate);

  function lowerBoundSegments(points: Point[]) {
    const result: Point[][] = [];
    let current: Point[] = [];
    for (const point of points) {
      if (point.status !== "LOWER_BOUND") {
        if (current.length) result.push(current);
        current = [];
      } else {
        current.push(point);
      }
    }
    if (current.length) result.push(current);
    return result;
  }

  return <section className="stock-card panel">
    <div className="stock-card-heading">
      <div><p className="eyebrow">PRODUCT / {product.product_key} · APPEARANCE #{product.appearance_number}</p><h2>{product.product_name || product.product_key} <small>#{product.appearance_number}</small></h2><p className="stock-meta">등장 {formatDate(product.started_at)} · {product.active ? `다음 검사 ${formatDate(product.next_run_at)}` : `종료 ${formatDate(product.ended_at)}`}</p></div>
      <div className="stock-heading-actions"><span className={`tracking-badge ${product.active ? "is-active" : "is-disabled"}`}>{product.active ? "● ACTIVE" : "■ ENDED"}</span><a href={product.product_url} target="_blank" rel="noreferrer">상품 보기 ↗</a></div>
    </div>
    {product.last_error && <p className="stock-error">재고 확인 실패: {product.last_error} · 수량을 품절로 간주하지 않습니다.</p>}
    {!allPoints.length ? <div className="stock-empty">{product.active ? (product.last_error ? "수량 확인 불가 · 다음 검사에서 다시 시도합니다." : "첫 재고 측정을 기다리고 있습니다.") : "이 등장 회차에는 측정된 재고가 없습니다."}</div> : <div className="stock-chart-frame">
      <div className="stock-chart-caption"><div><span>LIVE INVENTORY</span><b>실측 재고 추이</b></div><small>불안정 값은 제외하고 다음 실측값과 연결 · 3분 간격</small></div>
      {unstableSeries.length > 0 && <div className="stock-state-rail">
        {unstableSeries.length > 0 && <div className="stock-state-group"><span className="stock-state-label">확인 필요</span>{unstableSeries.map(series => <span className="stock-state-item is-unstable" key={series.variant_id}><b>{series.label}</b> 측정 불안정</span>)}</div>}
      </div>}
      <div className="stock-chart-scroll" ref={chartHost}><svg className="stock-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${product.product_name} 정확 재고 추이`}>
        <defs>
          <linearGradient id={`plot-${product.appearance_id}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#fbfaf6"/><stop offset="100%" stopColor="#f4f1ea"/></linearGradient>
          {plotSeries.map((series, index) => { const color = COLORS[product.series.indexOf(series) % COLORS.length]; return <linearGradient key={series.variant_id} id={`fill-${product.appearance_id}-${index}`} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor={color} stopOpacity=".22"/><stop offset="100%" stopColor={color} stopOpacity="0"/></linearGradient>; })}
        </defs>
        {lowerBoundSeries.length > 0 && <g className="chart-lower-bound">
          <rect x={pad.left} y="14" width={width - pad.left - pad.right} height={plotTop - 28} rx="4"/>
          <text x={pad.left + 12} y="34" className="chart-lower-bound-title">1,000+ · 정확 수량 확인 불가</text>
          {lowerBoundSeries.map((series, index) => {
            const color = COLORS[product.series.indexOf(series) % COLORS.length];
            const laneY = 55 + index * 16;
            const latestBound = [...series.points].reverse().find(point => point.status === "LOWER_BOUND");
            return <g key={series.variant_id}>
              {lowerBoundSegments(series.points).map((segment, segmentIndex) => <g key={segmentIndex}>
                {segment.length > 1 && <line x1={x(segment[0].time)} x2={x(segment.at(-1)!.time)} y1={laneY} y2={laneY} stroke={color} className="chart-lower-bound-line"/>}
                {segment.map((point, pointIndex) => <circle key={pointIndex} cx={x(point.time)} cy={laneY} r="3" fill={color}><title>{series.label} · {quantityLabel(point)} · {formatDate(point.time)}</title></circle>)}
              </g>)}
              <text x={width - pad.right - 10} y={laneY + 4} textAnchor="end" className="chart-lower-bound-label" fill={color}>{series.label} ≥{latestBound?.lower_bound?.toLocaleString() ?? "1,000"}</text>
            </g>;
          })}
        </g>}
        <rect x={pad.left} y={pad.top} width={width - pad.left - pad.right} height={height - pad.top - pad.bottom} fill={`url(#plot-${product.appearance_id})`} className="chart-plot-bg"/>
        {yTicks.map(value => <g key={`y-${value}`}><line x1={pad.left} y1={y(value)} x2={width - pad.right} y2={y(value)} className="chart-grid"/><text x={pad.left - 10} y={y(value) + 4} className="chart-axis" textAnchor="end">{value.toLocaleString()}</text></g>)}
        {xTicks.map(value => <g key={`x-${value}`}><line x1={x(value)} y1={pad.top} x2={x(value)} y2={height - pad.bottom} className="chart-grid vertical"/><text x={x(value)} y={height - 18} className="chart-axis" textAnchor="middle">{formatDate(new Date(value).toISOString())}</text></g>)}
        {product.active && <g className="chart-live"><line x1={x(maxTime)} x2={x(maxTime)} y1={pad.top} y2={height - pad.bottom}/><text x={x(maxTime) - 6} y={pad.top + 13} textAnchor="end">LIVE</text></g>}
        {!product.active && product.ended_at && <g><line x1={x(product.ended_at)} x2={x(product.ended_at)} y1={pad.top} y2={height - pad.bottom} className="episode-break"/><text x={x(product.ended_at) - 5} y={pad.top + 10} className="episode-label" textAnchor="end">종료</text></g>}
        {plotSeries.map((series, index) => {
          const color = COLORS[product.series.indexOf(series) % COLORS.length];
          const usablePoints = series.points.filter(isExactPoint);
          const latest = usablePoints.at(-1);
          return <g key={series.variant_id}>
            {measuredSegments(series.points).map((segment, segmentIndex) => <g key={segmentIndex}>{segment.length > 1 && <polygon fill={`url(#fill-${product.appearance_id}-${index})`} points={`${segment.map(point => `${x(point.time)},${y(Number(point.value))}`).join(" ")} ${x(segment.at(-1)!.time)},${height - pad.bottom} ${x(segment[0].time)},${height - pad.bottom}`}/>}<polyline className="chart-series-line" fill="none" stroke={color} strokeWidth={compact ? 2.25 : 2.6} strokeLinejoin="round" strokeLinecap="round" points={segment.map(point => `${x(point.time)},${y(Number(point.value))}`).join(" ")}/></g>)}
            {usablePoints.map((point, pointIndex) => { const isLatest = pointIndex === usablePoints.length - 1; return <circle className={`chart-point${isLatest ? " is-latest" : ""}`} key={pointIndex} cx={x(point.time)} cy={y(Number(point.value))} r={isLatest ? 4.5 : 2.2} fill={isLatest ? color : "#fff"} stroke={color} strokeWidth={isLatest ? 2.5 : 1.7}><title>{series.label} · {quantityLabel(point)} · {formatDate(point.time)}</title></circle>; })}
            {latest && <g className="chart-last-value" transform={`translate(${Math.min(x(latest.time) + 9, width - pad.right + 9)},${y(Number(latest.value)) - 11})`}><rect width={compact ? 48 : 58} height="22" rx="3" fill={color}/><text x={compact ? 24 : 29} y="15" textAnchor="middle">{Number(latest.value).toLocaleString()}개</text></g>}
          </g>;
        })}
      </svg></div>
      <div className="stock-legend">{product.series.map((series, index) => { const latest = series.points.at(-1); return <div key={series.variant_id} className="stock-legend-item"><i style={{background: COLORS[index % COLORS.length]}}/><b>{series.label}</b><span className={latest?.status === "UNSTABLE" ? "is-unstable" : ""}>{quantityLabel(latest)}</span><small>{formatDate(latest?.time)}</small></div>; })}</div>
      {!product.active && <p className="episode-note">상품 소실이 확인되어 종료된 회차입니다. 같은 상품이 다시 등장하면 새 번호와 새 그래프로 기록됩니다.</p>}
    </div>}
  </section>;
}

export default function StockPage() {
  const router = useRouter();
  const [data, setData] = useState<StockResponse | null>(null);
  const [hours, setHours] = useState(168);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      const response = await fetch(`/api/stock/?hours=${hours}`, { credentials: "include" });
      if (response.status === 401) {
        const returnTo = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        return router.replace(loginUrlFor(returnTo));
      }
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || "재고 기록을 불러오지 못했습니다.");
      setData(body); setError("");
    } catch (reason) { setError(reason instanceof Error ? reason.message : "재고 기록을 불러오지 못했습니다."); }
  }, [hours, router]);
  useEffect(() => { load(); const timer = setInterval(load, 30_000); return () => clearInterval(timer); }, [load]);
  const activeCount = useMemo(() => data?.products.filter(product => product.active).length || 0, [data]);

  return <main className="dashboard-shell">
    <aside className="sidebar"><div className="sidebar-brand"><span className="brand-symbol">CH</span><div><b>Chrome Hearts</b><small>SHOP MONITOR</small></div></div><nav><a href="/dashboard">◎ Overview</a><a className="active" href="/stock">⌁ Stock History</a><a href="/notifications">⌁ Notifications</a><a href="/settings/telegram">◌ Telegram</a><a href="/account">⚙ Account</a></nav><div className="sidebar-bottom"><span className="live-dot"/> stock probe every 3 min<br/><small>numbered appearance history</small></div></aside>
    <section className="dashboard-main stock-main">
      <header className="topbar"><div><p className="eyebrow">INVENTORY / TIME SERIES</p><h1>Stock history</h1></div><span className="status-pill"><i/> {activeCount} ACTIVE</span></header>
      <section className="stock-toolbar"><div><b>등장 번호별 옵션 재고 변화</b><p>품절 후에도 존재 여부를 확인합니다. 상품이 사라졌다 다시 등장하면 새 회차로 추적합니다.</p></div><div className="range-buttons">{[[24, "24시간"], [168, "7일"], [720, "30일"]].map(([value, label]) => <button key={value} className={hours === value ? "active" : ""} onClick={() => setHours(Number(value))}>{label}</button>)}</div></section>
      {error && <div className="stock-error">{error}</div>}
      {!data ? <div className="stock-loading"><span className="spinner"/> 재고 기록을 불러오는 중…</div> : <div className="stock-product-list">{data.products.length ? data.products.map(product => <StockChart key={product.tracking_key} product={product}/>) : <section className="panel stock-empty">아직 기록된 상품이 없습니다.</section>}</div>}
    </section>
  </main>;
}
