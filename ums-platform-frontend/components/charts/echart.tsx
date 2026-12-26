"use client";

import { BarChart, GaugeChart, LineChart, PieChart } from "echarts/charts";
import {
  AriaComponent, DataZoomComponent, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useMemo, useRef } from "react";
import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";

echarts.use([LineChart, BarChart, PieChart, GaugeChart, GridComponent, TooltipComponent, LegendComponent,
  DataZoomComponent, MarkLineComponent, AriaComponent, CanvasRenderer]);

export type ChartTokens = {
  series: string[]; grid: string; axis: string; text: string; muted: string; surface: string; border: string;
  success: string; warning: string; critical: string; font: string;
};

function readTokens(): ChartTokens {
  const style = getComputedStyle(document.documentElement);
  const v = (name: string) => style.getPropertyValue(name).trim();
  return {
    series: [1, 2, 3, 4, 5, 6].map((i) => v(`--chart-${i}`)), grid: v("--chart-grid"), axis: v("--chart-axis"),
    text: v("--foreground"), muted: v("--muted-foreground"), surface: v("--surface-raised"), border: v("--border"),
    success: v("--success"), warning: v("--warning"), critical: v("--critical"),
    font: getComputedStyle(document.body).fontFamily,
  };
}

export type OptionBuilder = (tokens: ChartTokens) => echarts.EChartsCoreOption;

/** Shared axis/tooltip styling for time and category charts. */
export function baseOption(tokens: ChartTokens): echarts.EChartsCoreOption {
  const axisLabel = { color: tokens.axis, fontSize: 11, fontFamily: tokens.font };
  return {
    color: tokens.series,
    textStyle: { fontFamily: tokens.font, color: tokens.text },
    grid: { left: 8, right: 12, top: 16, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis", backgroundColor: tokens.surface, borderColor: tokens.border,
      textStyle: { color: tokens.text, fontSize: 12 }, extraCssText: "box-shadow: 0 8px 24px -12px rgb(15 23 42 / .35);",
    },
    xAxis: { axisLine: { lineStyle: { color: tokens.grid } }, axisTick: { show: false }, axisLabel, splitLine: { show: false } },
    yAxis: { axisLine: { show: false }, axisLabel, splitLine: { lineStyle: { color: tokens.grid } } },
  };
}

export function EChart({ build, label, summary, className }:
  { build: OptionBuilder; label: string; summary?: string; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const { resolved } = useTheme();

  useEffect(() => {
    if (!ref.current) return;
    const instance = echarts.init(ref.current, undefined, { renderer: "canvas" });
    chart.current = instance;
    const observer = new ResizeObserver(() => instance.resize());
    observer.observe(ref.current);
    return () => {
      observer.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  const reduceMotion = useMemo(() => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);

  useEffect(() => {
    if (!chart.current) return;
    const option = build(readTokens());
    chart.current.setOption({ animation: !reduceMotion, animationDuration: 300, aria: { enabled: true, label: { description: summary ?? label } }, ...option }, true);
  }, [build, resolved, reduceMotion, label, summary]);

  return <div className={cn("relative h-full min-h-32 w-full", className)}>
    <div ref={ref} role="img" aria-label={summary ? `${label}. ${summary}` : label} className="absolute inset-0" />
  </div>;
}
