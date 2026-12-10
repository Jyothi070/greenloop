"""Matplotlib / Seaborn chart builders. Each returns a Figure (or None if there is no data)."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import seaborn as sns

sns.set_theme(style="whitegrid")


def _empty(df):
    return df is None or len(df) == 0


def area_bar(df, x="area_name", y="collected_kg", title="Waste collected by area (kg)"):
    if _empty(df):
        return None
    fig, ax = plt.subplots(figsize=(7, 4))
    sns.barplot(data=df, x=x, y=y, ax=ax, color="#2e8b57")
    ax.set_title(title); ax.set_xlabel(""); ax.set_ylabel("kg")
    for c in ax.containers:
        ax.bar_label(c, fmt="%.0f", fontsize=8)
    plt.setp(ax.get_xticklabels(), rotation=15)
    fig.tight_layout()
    return fig


def collected_vs_recycled_bar(df):
    d = df[df["area_name"] != "TOTAL"]
    if _empty(d):
        return None
    long = d.melt(id_vars="area_name", value_vars=["collected_kg", "recycled_kg"], var_name="type", value_name="kg")
    long["type"] = long["type"].map({"collected_kg": "Collected", "recycled_kg": "Recycled"})
    fig, ax = plt.subplots(figsize=(7, 4))
    sns.barplot(data=long, x="area_name", y="kg", hue="type", ax=ax, palette=["#4682b4", "#2e8b57"])
    ax.set_title("Collected vs recycled by area (kg)"); ax.set_xlabel(""); ax.legend(title="")
    plt.setp(ax.get_xticklabels(), rotation=15)
    fig.tight_layout()
    return fig


def category_pie(df):
    if _empty(df):
        return None
    fig, ax = plt.subplots(figsize=(5, 5))
    ax.pie(df["weight_kg"], labels=df["category_name"], autopct="%1.0f%%", startangle=90,
           colors=sns.color_palette("Set2"))
    ax.set_title("Share of waste by category")
    return fig


def daily_trend(df):
    if _empty(df):
        return None
    fig, ax = plt.subplots(figsize=(7, 3.5))
    sns.lineplot(data=df, x="task_date", y="weight_kg", marker="o", ax=ax, color="#2e8b57")
    ax.set_title("Daily waste collected (kg)"); ax.set_xlabel(""); ax.set_ylabel("kg")
    plt.setp(ax.get_xticklabels(), rotation=30)
    fig.tight_layout()
    return fig


def missed_heatmap(pv):
    if _empty(pv):
        return None
    fig, ax = plt.subplots(figsize=(6, 3.5))
    sns.heatmap(pv, annot=True, fmt="d", cmap="Reds", cbar=False, ax=ax)
    ax.set_title("Missed pickups: area x weekday"); ax.set_xlabel(""); ax.set_ylabel("")
    fig.tight_layout()
    return fig
