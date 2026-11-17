export type StockChartPoint = {
  status: string;
  value: number | null;
};

export function isMeasuredPoint(point: StockChartPoint): boolean {
  return typeof point.value === "number" && (
    point.status === "EXACT" || point.status === "OUT_OF_STOCK"
  );
}

export function measuredSegments<T extends StockChartPoint>(points: T[]): T[][] {
  const segments: T[][] = [];
  let current: T[] = [];
  for (const point of points) {
    if (point.status === "UNSTABLE") {
      continue;
    }
    if (isMeasuredPoint(point)) {
      current.push(point);
      continue;
    }
    if (current.length) segments.push(current);
    current = [];
  }
  if (current.length) segments.push(current);
  return segments;
}
