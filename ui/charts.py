"""Charts for the budget pages (Altair). Data comes in as the DataFrames that
budget/reports.py returns, in cents; the charts show dollars.

Colors match .streamlit/config.toml. The series colors were checked for
colorblind separation against the page background; every chart has a hover
tooltip, and the pages show the same numbers in a table next to it.
"""

import altair as alt
import pandas as pd

from budget import reports as br

TEAL = "#00869b"      # main series
ORANGE = "#e0792f"    # second series / below zero
SERIES = [TEAL, ORANGE, "#5b6bbf", "#c2477a", "#6a9a3a"]  # fixed order, never cycled
INK = "#1c222b"       # budget markers
MUTED = "#4f5866"     # reference lines and their labels
GRID = "#c3c9d2"
SURFACE = "#dcdfe4"   # page background, used for the 2px gaps between marks



def _style(chart):
    return (chart
            .configure_axis(gridColor=GRID, domainColor="#a8b0bc", tickColor="#a8b0bc",
                            labelColor=MUTED, titleColor=MUTED, labelFontSize=12)
            .configure_legend(labelColor=INK, titleColor=MUTED, orient="top")
            .configure_view(stroke=None))


def _usd(field, title):
    return alt.Tooltip(field, title=title, format="$,.2f")


# ----------------------------------------------------------------- monthly --

def budget_vs_spent(expenses):
    """Horizontal bars of spending per category, with a dark tick at the
    budget (budgeted + rollover). Categories with nothing planned or spent are left out."""
    e = expenses.copy()
    e["Spent"] = e["spent_cents"] / 100.0
    e["Budget"] = (e["budgeted_cents"] + e["rollover_cents"].fillna(0).astype("int64")) / 100.0
    e["Remaining"] = e["remaining_cents"] / 100.0
    e["Counted"] = e["in_monthly_total"].map({True: "Yes", False: "No"})
    e = e[(e["Spent"] != 0) | (e["Budget"] > 0)]
    if e.empty:
        return None
    order = e.sort_values(["Spent", "Budget"], ascending=False)["Category"].tolist()

    y = alt.Y("Category:N", sort=order, title=None, axis=alt.Axis(labelLimit=180))
    tooltip = ["Category:N", _usd("Spent:Q", "Spent"), _usd("Budget:Q", "Budget (with rollover)"),
               _usd("Remaining:Q", "Remaining"), alt.Tooltip("Counted:N", title="In “Spent”")]
    top = max(e["Spent"].max(), e["Budget"].max())
    x = alt.X("Spent:Q", title=None, axis=alt.Axis(format="$,.0f"),
              scale=alt.Scale(domainMax=top * 1.12))
    bars = alt.Chart(e).mark_bar(color=TEAL, cornerRadiusEnd=4, height=16, opacity=1).encode(
        y=y, x=x, tooltip=tooltip)
    labels = alt.Chart(e).mark_text(align="left", dx=6, color=INK).encode(
        y=y, x=x, text=alt.Text("Spent:Q", format="$,.0f"))
    ticks = alt.Chart(e[e["Budget"] > 0]).mark_tick(color=INK, thickness=2, size=24).encode(
        y=y, x="Budget:Q", tooltip=tooltip)
    return _style((bars + labels + ticks).properties(height=30 * len(e) + 30))


# ------------------------------------------------------------------ annual --

def _active_months(summary):
    """Month labels from the first to the last month with any income or spending,
    so lines don't fall to $0 for months that haven't happened yet."""
    rows = summary.set_index("Row")
    active = [m for m in br.MONTH_LABELS if rows.loc["Income", m] or rows.loc["Expenses", m]]
    if not active:
        return br.MONTH_LABELS
    first, last = br.MONTH_LABELS.index(active[0]), br.MONTH_LABELS.index(active[-1])
    return br.MONTH_LABELS[first:last + 1]


def _month_lines(long, names, colors, end_labels=False):
    """Line per series over months. long has Month, Series, Amount (dollars).
    Hovering a month highlights its points and shows a guide line; each point's
    tooltip carries its value."""
    months = [m for m in br.MONTH_LABELS if m in set(long["Month"])]
    x = alt.X("Month:N", sort=months, title=None, axis=alt.Axis(labelAngle=0, grid=False),
              scale=alt.Scale(domain=months))
    y = alt.Y("Amount:Q", title=None, axis=alt.Axis(format="$,.0f"))
    color = alt.Color("Series:N", title=None, sort=names, scale=alt.Scale(domain=names, range=colors))
    hover = alt.selection_point(fields=["Month"], nearest=True, on="pointerover",
                                clear="pointerout", empty=False)
    base = alt.Chart(long)
    lines = base.mark_line(strokeWidth=2, strokeCap="round", strokeJoin="round").encode(
        x=x, y=y, color=color)
    points = base.mark_point(filled=True, opacity=1, stroke=SURFACE, strokeWidth=2).encode(
        x=x, y=y, color=color,
        size=alt.condition(hover, alt.value(110), alt.value(50)),
        tooltip=["Month:N", alt.Tooltip("Series:N", title=""), _usd("Amount:Q", "Amount")],
    ).add_params(hover)
    guide = base.mark_rule(color=MUTED, strokeWidth=1).encode(x=x).transform_filter(hover)
    layers = [guide, lines, points]
    if end_labels:
        last = long[long["Month"] == months[-1]]
        layers.append(alt.Chart(last).mark_text(align="left", dx=10, color=INK).encode(
            x=x, y=y, text=alt.Text("Amount:Q", format="$,.0f")))
    return alt.layer(*layers)


def income_vs_spending(summary):
    """Two lines, income and spending, month by month."""
    months = _active_months(summary)
    rows = summary.set_index("Row")
    long = pd.DataFrame(
        [{"Month": m, "Series": label, "Amount": rows.loc[row, m] / 100.0}
         for row, label in (("Income", "Income"), ("Expenses", "Spending")) for m in months])
    chart = _month_lines(long, ["Income", "Spending"], [TEAL, ORANGE], end_labels=True)
    return _style(chart.properties(height=300))


def monthly_savings(summary):
    """Income minus spending per month: teal above zero, orange below."""
    months = _active_months(summary)
    row = summary.set_index("Row").loc["Net savings"]
    d = pd.DataFrame({"Month": months, "Saved": [row[m] / 100.0 for m in months]})
    d["Result"] = ["Saved" if v >= 0 else "Spent from savings" for v in d["Saved"]]
    bars = alt.Chart(d).mark_bar(cornerRadiusEnd=4, size=24, opacity=1).encode(
        x=alt.X("Month:N", sort=months, title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("Saved:Q", title=None, axis=alt.Axis(format="$,.0f")),
        color=alt.Color("Result:N", title=None,
                        scale=alt.Scale(domain=["Saved", "Spent from savings"], range=[TEAL, ORANGE])),
        tooltip=["Month:N", _usd("Saved:Q", "Income − spending"), "Result:N"])
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(y="y:Q")
    return _style((bars + zero).properties(height=280))


def categories_by_total(expenses):
    """Expense category names with spending this year, biggest first."""
    e = expenses[expenses["Total"] > 0].sort_values("Total", ascending=False)
    return e["Category"].tolist()


def _stable_colors(picked, ranked):
    """Each picked category keeps one color while others are added or removed:
    the top categories own their slot, any others take the free ones in order."""
    slots = {c: SERIES[i] for i, c in enumerate(ranked[:len(SERIES)]) if c in picked}
    free = [col for col in SERIES if col not in slots.values()]
    for c in picked:
        if c not in slots:
            slots[c] = free.pop(0)
    return [slots[c] for c in picked]


def category_trends(expenses, summary, picked):
    """A line per picked category (at most five), month by month."""
    if not picked:
        return None
    months = _active_months(summary)
    ranked = categories_by_total(expenses)
    picked = [c for c in ranked if c in picked][:len(SERIES)]
    long = (expenses[expenses["Category"].isin(picked)]
            .melt(id_vars="Category", value_vars=months, var_name="Month", value_name="cents")
            .rename(columns={"Category": "Series"}))
    long["Amount"] = long["cents"] / 100.0
    chart = _month_lines(long, picked, _stable_colors(picked, ranked), end_labels=True)
    return _style(chart.properties(height=320))


def category_totals(expenses):
    """Horizontal bars: each category's spending for the whole year, biggest first."""
    e = expenses[expenses["Total"] != 0].copy()
    if e.empty:
        return None
    e["Spent"] = e["Total"] / 100.0
    e["Average"] = e["Average"] / 100.0
    order = e.sort_values("Spent", ascending=False)["Category"].tolist()
    y = alt.Y("Category:N", sort=order, title=None, axis=alt.Axis(labelLimit=180))
    x = alt.X("Spent:Q", title=None, axis=alt.Axis(format="$,.0f"),
              scale=alt.Scale(domainMax=e["Spent"].max() * 1.15))
    tooltip = ["Category:N", _usd("Spent:Q", "Spent this year"), _usd("Average:Q", "Monthly average")]
    bars = alt.Chart(e).mark_bar(color=TEAL, cornerRadiusEnd=4, height=16, opacity=1).encode(
        y=y, x=x, tooltip=tooltip)
    labels = alt.Chart(e).mark_text(align="left", dx=6, color=INK).encode(
        y=y, x=x, text=alt.Text("Spent:Q", format="$,.0f"))
    return _style((bars + labels).properties(height=30 * len(e) + 30))


# --------------------------------------------------------------- net worth --

NET_WORTH_SERIES = [("net_worth_cents", "Net worth"), ("investments_cents", "Investments"),
                    ("cash_cents", "Cash"), ("debts_cents", "Debts")]


def net_worth(df):
    """Lines over months: net worth, plus what it's made of (cash, investments, debts)."""
    long = pd.concat([pd.DataFrame({"Month": pd.to_datetime(df["month"]), "Series": label,
                                    "Amount": df[col] / 100.0})
                      for col, label in NET_WORTH_SERIES], ignore_index=True)
    names = [label for _, label in NET_WORTH_SERIES]
    x = alt.X("Month:T", title=None, axis=alt.Axis(format="%b %Y", tickCount="month", grid=False))
    y = alt.Y("Amount:Q", title=None, axis=alt.Axis(format="$,.0f"))
    color = alt.Color("Series:N", title=None, sort=names,
                      scale=alt.Scale(domain=names, range=SERIES[:len(names)]))
    hover = alt.selection_point(fields=["Month"], nearest=True, on="pointerover",
                                clear="pointerout", empty=False)
    base = alt.Chart(long)
    lines = base.mark_line(strokeWidth=2, strokeCap="round", strokeJoin="round").encode(
        x=x, y=y, color=color,
        strokeWidth=alt.condition(alt.datum.Series == "Net worth", alt.value(3), alt.value(2)))
    points = base.mark_point(filled=True, opacity=1, stroke=SURFACE, strokeWidth=2).encode(
        x=x, y=y, color=color,
        size=alt.condition(hover, alt.value(110), alt.value(50)),
        tooltip=[alt.Tooltip("Month:T", format="%B %Y"), alt.Tooltip("Series:N", title=""),
                 _usd("Amount:Q", "Balance")],
    ).add_params(hover)
    guide = base.mark_rule(color=MUTED, strokeWidth=1).encode(x=x).transform_filter(hover)
    last = long[(long["Month"] == long["Month"].max()) & (long["Series"] == "Net worth")]
    labels = alt.Chart(last).mark_text(align="left", dx=10, color=INK, fontWeight="bold").encode(
        x=x, y=y, text=alt.Text("Amount:Q", format="$,.0f"))
    return _style(alt.layer(guide, lines, points, labels).properties(height=360))


# ----------------------------------------------------------- subscriptions --

def subscription_costs(subs):
    """Horizontal bars: what each subscription costs a year, biggest first."""
    if subs.empty:
        return None
    d = subs.copy()
    d["Label"] = [f"{n[:34]} · ${c / 100:,.2f}" for n, c in zip(d["Name"], d["usual_cents"])]
    d["Yearly"] = d["yearly_cents"] / 100.0
    d["Monthly"] = d["usual_cents"] / 100.0
    order = d.sort_values("Yearly", ascending=False)["Label"].tolist()
    y = alt.Y("Label:N", sort=order, title=None, axis=alt.Axis(labelLimit=320))
    x = alt.X("Yearly:Q", title=None, axis=alt.Axis(format="$,.0f"),
              scale=alt.Scale(domainMax=d["Yearly"].max() * 1.15))
    tooltip = ["Name:N", "Category:N", _usd("Monthly:Q", "Each month"), _usd("Yearly:Q", "Per year")]
    bars = alt.Chart(d).mark_bar(color=TEAL, cornerRadiusEnd=4, height=16, opacity=1).encode(
        y=y, x=x, tooltip=tooltip)
    labels = alt.Chart(d).mark_text(align="left", dx=6, color=INK).encode(
        y=y, x=x, text=alt.Text("Yearly:Q", format="$,.0f"))
    return _style((bars + labels).properties(height=30 * len(d) + 30))
