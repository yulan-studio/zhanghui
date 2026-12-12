# ETF 资金放大筛选器

程序严格优先使用“场外申购金额”。由于公开渠道通常不能稳定提供全市场、逐日、真实的 ETF 场外申购金额，程序不会把场内成交额冒充该字段。

## 数据文件

准备 `etf_daily.csv`，至少包含：

```csv
交易日期,基金代码,基金名称,场外申购金额
2026-12-01,510300,沪深300ETF,1000000
```

每只基金至少需要 11 个交易日数据。字段也支持英文：`trade_date,fund_code,fund_name,otc_subscription_amount`。

运行：

```powershell
python .\etf_selector.py --csv .\etf_daily.csv
```

如果没有真实场外申购金额，但 CSV 有 `净流入金额`，可明确使用代理指标：

```powershell
python .\etf_selector.py --csv .\etf_daily.csv --fallback --min-amount 10000000
```

代理指标只应作为临时替代，不能称为场外申购金额。
