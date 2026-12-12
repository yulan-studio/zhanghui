"""ETF selection tool using public ETF snapshots through AKShare.

Preferred input is a CSV containing true OTC subscription amounts.  Public
websites do not consistently publish a complete daily OTC subscription amount
for every China ETF, so the program refuses to silently substitute turnover.
If --fallback is supplied, it can use daily net fund inflow as a proxy and
labels the output accordingly.

CSV columns (Chinese or English):
trade_date/date, fund_code/code, fund_name/name,
otc_subscription_amount, net_inflow_amount
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time
import pandas as pd


def read_data(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig")
    aliases = {
        "日期": "trade_date", "交易日期": "trade_date", "date": "trade_date",
        "基金代码": "fund_code", "代码": "fund_code", "code": "fund_code",
        "基金名称": "fund_name", "名称": "fund_name", "name": "fund_name",
        "场外申购金额": "otc_subscription_amount",
        "净申购金额": "otc_net_subscription_amount",
        "净流入金额": "net_inflow_amount",
    }
    df = df.rename(columns={c: aliases.get(c, c) for c in df.columns})
    required = {"trade_date", "fund_code"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"CSV 缺少字段: {', '.join(sorted(missing))}")
    df["trade_date"] = pd.to_datetime(df["trade_date"], errors="coerce")
    df["fund_code"] = df["fund_code"].astype(str).str.extract(r"(\d{6})")[0]
    if "fund_name" not in df:
        df["fund_name"] = ""
    for col in ["otc_subscription_amount", "otc_net_subscription_amount", "net_inflow_amount",
                "fund_units", "unit_price", "turnover_amount", "estimated_net_subscription_amount"]:
        if col in df:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.dropna(subset=["trade_date", "fund_code"])


def select(df: pd.DataFrame, metric: str, min_amount: float) -> pd.DataFrame:
    df = df.sort_values(["fund_code", "trade_date"])
    rows = []
    for code, g in df.groupby("fund_code", sort=False):
        g = g.dropna(subset=[metric]).drop_duplicates("trade_date").sort_values("trade_date")
        if len(g) < 11:
            continue
        last = g.iloc[-1]
        prev10 = g.iloc[-11:-1][metric]
        baseline = prev10.max()
        if pd.notna(baseline) and last[metric] > 3 * baseline and last[metric] >= min_amount:
            rows.append({
                "基金代码": code,
                "基金名称": last.get("fund_name", ""),
                "昨日交易日": last["trade_date"].date().isoformat(),
                "昨日指标金额": float(last[metric]),
                "前十日最大金额": float(baseline),
                "放大倍数": float(last[metric] / baseline) if baseline else None,
            })
    return pd.DataFrame(rows).sort_values("放大倍数", ascending=False) if rows else pd.DataFrame()


def main() -> int:
    p = argparse.ArgumentParser(description="筛选昨日指标金额超过前十交易日最大值三倍的中国 ETF")
    p.add_argument("--csv", type=Path, help="已有数据 CSV 文件")
    p.add_argument("--collect", action="store_true", help="从 AKShare 获取今日公开 ETF 快照并追加保存")
    p.add_argument("--data-file", type=Path, default=Path("etf_public_daily.csv"), help="自动采集数据保存位置")
    p.add_argument("--fallback", action="store_true", help="无场外申购金额时使用净流入金额代理")
    p.add_argument("--min-amount", type=float, default=0, help="昨日金额最低门槛，默认 0")
    args = p.parse_args()
    if args.collect:
        try:
            import akshare as ak
            snap = None
            errors = []
            for source in ("fund_etf_spot_em", "fund_etf_spot_ths"):
                for attempt in range(3):
                    try:
                        snap = getattr(ak, source)()
                        if snap is not None and not snap.empty:
                            print(f"公开行情来源：{source}")
                            break
                    except Exception as exc:
                        errors.append(f"{source} 第{attempt + 1}次: {exc}")
                        time.sleep(2)
                if snap is not None and not snap.empty:
                    break
            if snap is None or snap.empty:
                raise RuntimeError("；".join(errors) or "公开行情接口返回空数据")
            rename = {"代码": "fund_code", "基金代码": "fund_code", "名称": "fund_name", "基金名称": "fund_name",
                      "基金份额": "fund_units", "最新份额": "fund_units", "最新价": "unit_price",
                      "最新-单位净值": "unit_price", "当前-单位净值": "unit_price",
                      "成交额": "turnover_amount", "数据日期": "trade_date", "最新-交易日": "trade_date"}
            snap = snap.rename(columns=rename)
            snap = snap.loc[:, ~snap.columns.duplicated()].copy()
            if "trade_date" not in snap:
                snap["trade_date"] = pd.Timestamp.today().normalize()
            keep = [c for c in ["trade_date", "fund_code", "fund_name", "fund_units", "unit_price", "turnover_amount"] if c in snap]
            snap = snap[keep]
            # 同花顺通常没有份额；补充交易所公开的沪深 ETF 份额表。
            if "fund_units" not in snap:
                scales = []
                for source in ("fund_etf_scale_sse", "fund_etf_scale_szse"):
                    try:
                        x = getattr(ak, source)().rename(columns=rename)
                        x = x.loc[:, ~x.columns.duplicated()].copy()
                        if "fund_code" in x and "fund_units" in x:
                            scales.append(x[["fund_code", "fund_units"]])
                    except Exception:
                        pass
                if scales:
                    units = pd.concat(scales).drop_duplicates("fund_code")
                    snap = snap.merge(units, on="fund_code", how="left")
            snap["fund_code"] = snap["fund_code"].astype(str).str.extract(r"(\d{6})", expand=False)
            for col in ["fund_units", "unit_price", "turnover_amount"]:
                if col in snap:
                    snap[col] = pd.to_numeric(snap[col], errors="coerce")
            if "fund_units" not in snap or "unit_price" not in snap:
                raise ValueError("公开接口仍没有同时提供 ETF 份额和净值；请稍后重试")
            if args.data_file.exists():
                old = pd.read_csv(args.data_file, encoding="utf-8-sig")
                snap = pd.concat([old, snap], ignore_index=True)
            snap["trade_date"] = pd.to_datetime(snap["trade_date"], errors="coerce")
            snap["fund_units"] = pd.to_numeric(snap["fund_units"], errors="coerce")
            snap["unit_price"] = pd.to_numeric(snap["unit_price"], errors="coerce")
            snap = snap.sort_values(["fund_code", "trade_date"])
            snap["estimated_net_subscription_amount"] = snap.groupby("fund_code")["fund_units"].diff() * snap["unit_price"]
            snap.to_csv(args.data_file, index=False, encoding="utf-8-sig")
            print(f"已采集并保存公开 ETF 快照：{args.data_file}")
            args.csv = args.data_file
        except ImportError:
            print("未安装 AKShare，请先运行：python -m pip install -r requirements.txt", file=sys.stderr)
            return 2
        except Exception as exc:
            print(f"采集公开数据失败：{exc}", file=sys.stderr)
            return 2
    if not args.csv:
        print("请使用 --collect 自动采集，或使用 --csv 指定已有 CSV。", file=sys.stderr)
        return 2
    df = read_data(args.csv)
    if "estimated_net_subscription_amount" in df:
        metric = "estimated_net_subscription_amount"
        label = "ETF 份额变化估算净申购金额（公开代理指标）"
    elif "fund_units" in df and "unit_price" in df:
        df = df.sort_values(["fund_code", "trade_date"])
        df["estimated_net_subscription_amount"] = df.groupby("fund_code")["fund_units"].diff() * df["unit_price"]
        metric = "estimated_net_subscription_amount"
        label = "ETF 份额变化估算净申购金额（公开代理指标）"
    else:
        metric = None

    if metric is not None:
        pass
    elif "otc_subscription_amount" in df:
        metric = "otc_subscription_amount"
        label = "场外申购金额（原始指标）"
    elif args.fallback and "net_inflow_amount" in df:
        metric = "net_inflow_amount"
        label = "净流入金额（代理指标，不是场外申购金额）"
    else:
        print("找不到场外申购金额。请在 CSV 中提供‘场外申购金额’；若同意使用代理指标，请加 --fallback。", file=sys.stderr)
        return 2

    result = select(df, metric, args.min_amount)
    print(f"数据口径：{label}")
    print(f"最新交易日：{df['trade_date'].max().date().isoformat()}")
    print(f"筛选条件：昨日金额 > 前十个交易日最大金额 × 3，且昨日金额 >= {args.min_amount:g}")
    if result.empty:
        print("没有符合条件的 ETF。")
    else:
        print(result.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
