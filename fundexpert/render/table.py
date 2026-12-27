"""Render the selected portfolio as a rich table on stdout."""

import math
from typing import Any

import pandas as pd
from rich.console import Console
from rich.markup import escape
from rich.table import Table


def _format_contributions(row: pd.Series) -> str:
    return (
        f"{row['return_contrib']:.2f}/"
        f"{row['volume_contrib']:.2f}/"
        f"{row['fee_contrib']:.2f}/"
        f"{row['momentum_contrib']:.2f}/"
        f"−{row['risk_penalty']:.2f}/"
        f"−{row['news_penalty']:.2f}"
    )


def _tr_number(value: Any, decimals: int) -> str | None:
    """Format with Turkish separators (1.234,56); None for a missing value."""
    if value is None or pd.isna(value) or not math.isfinite(float(value)):
        return None
    text = f"{float(value):,.{decimals}f}"
    return text.replace(",", "\0").replace(".", ",").replace("\0", ".")


def _format_figures(row: pd.Series) -> str:
    ret = _tr_number(row.get("R"), 2)
    fee = _tr_number(row.get("applied_management_fee_pct"), 2)
    aum = _tr_number(row.get("aum_last"), 0)
    return (
        f"Ort. yıllık getiri {'%' + ret if ret else '-'}  •  "
        f"Ücret {'%' + fee if fee else '-'}  •  "
        f"Büyüklük {aum + ' TL' if aum else '-'}"
    )


def render_portfolio(
    selected: pd.DataFrame,
    header: dict[str, Any],
    news: dict[str, list[dict[str, Any]]] | None,
    news_meta: dict[str, Any] | None = None,
    selection_meta: dict[str, Any] | None = None,
) -> None:
    """Print header block + table + (optional) news footer to stdout.

    `news` maps fon_kodu → list of {title, url, source, published?}. If empty
    or None, the news footer is omitted.

    `news_meta` carries info about the news pass (enabled flag, top-K size,
    total hits, displaced funds). When None, news-pass-specific output (header
    line, row markers, displaced footer) is suppressed — used by the
    programmatic snippet that doesn't compute news_meta.

    `selection_meta` with mode "llm" adds the provider/model line, each
    pick's reason, and the quant picks the LLM swapped out.
    """
    console = Console()

    ts = header["timestamp"].strftime("%Y-%m-%d %H:%M")
    console.print(f"[bold]Fund Expert — {ts}[/bold]")
    console.print(
        f"Evren: {header['universe']} ({header['candidate_total']} fon)  •  "
        f"Vade: {header['horizon']}  •  Risk sev.: {header['risk_level']}"
    )
    console.print(
        f"Fon büyüklüğü önc.: {header['volume_priority']}  •  "
        f"Yönetim ücreti önc.: {header['fee_priority']}  •  N={header['n']}"
    )
    founder = header.get("founder")
    if founder:
        console.print(f"Kurucu: {escape(str(founder))}")
        console.print(
            f"Aday havuzu: {header['candidate_total']} → "
            f"{header.get('candidate_after_founder', header['candidate_total'])} "
            f"(kurucu filtresi) → {header['candidate_kept']} "
            f"(NaN/vade/risk filtreleri sonrası)"
        )
    else:
        console.print(
            f"Aday havuzu: {header['candidate_total']} → {header['candidate_kept']} "
            f"(NaN/vade/risk filtreleri sonrası)"
        )
    if header.get("investor_type") == "qualified":
        console.print("Yatırımcı: nitelikli (Serbest fonlar dahil)")
    elif header.get("excluded_qualified_only"):
        console.print(
            f"Yatırımcı: bireysel  •  {header['excluded_qualified_only']} Serbest fon "
            f"(nitelikli yatırımcıya özel) hariç tutuldu; dahil etmek için "
            f"--qualified-investor"
        )

    if header.get("max_risk"):
        console.print(
            f"Risk sınırı: en fazla {header['max_risk']}  •  {header['excluded_risk']} fon "
            f"(riski daha yüksek veya risk değeri yok) hariç tutuldu"
        )

    llm_mode = bool(selection_meta and selection_meta.get("mode") == "llm")
    if llm_mode:
        console.print(
            f"Seçim: LLM ({escape(str(selection_meta['provider']))} / "
            f"{escape(str(selection_meta['model']))})  •  "
            f"kısa liste {selection_meta.get('shortlist_size', 0)} fon  •  "
            f"{selection_meta.get('attempts', 0)} deneme"
        )

    if news_meta and news_meta.get("enabled"):
        if not news_meta.get("key_present"):
            console.print("Haber taraması: atlandı (TAVILY_API_KEY tanımsız)")
        else:
            searches = news_meta.get("searches_total", 0)
            failed = news_meta.get("searches_failed", 0)
            all_failed = failed > 0 and failed == searches
            parts = [
                f"Haber taraması: {'başarısız' if all_failed else 'aktif'}",
                f"top-K={news_meta['top_k']}",
            ]
            if not all_failed:
                parts.append(f"{news_meta['total_hits']} fonda olumsuz haber")
            displaced_count = len(news_meta.get("displaced", []))
            if news_meta["total_hits"] > 0:
                if displaced_count == 0:
                    parts.append("portföy değişmedi")
                else:
                    parts.append(f"{displaced_count} pick değişti")
            console.print("  •  ".join(parts), soft_wrap=True)
            if failed:
                timed_out = news_meta.get("searches_timed_out", 0)
                timeout_note = f" ({timed_out} zaman aşımı)" if timed_out else ""
                unchecked = (
                    "Hiçbir fon olumsuz haber için kontrol edilemedi."
                    if all_failed
                    else "Başarısız aramaların kapsadığı fonlar olumsuz haber için kontrol edilemedi."
                )
                console.print(
                    f"[bold yellow]⚠ {failed}/{searches} haber araması başarısız"
                    f"{timeout_note}.[/bold yellow] {unchecked}",
                    soft_wrap=True,
                )

    show_sector = (
        "sector" in selected.columns
        and (selected["sector"] != "diversified").any()
    )

    table = Table(show_header=True, header_style="bold")
    table.add_column("Fon Kodu")
    table.add_column("Fon Adı")
    table.add_column("Şemsiye")
    if show_sector:
        table.add_column("Sektör")
    table.add_column("Risk", justify="right")
    table.add_column("Ağırlık %", justify="right")
    table.add_column("Skor", justify="right")

    show_news_marker = bool(news_meta and news_meta.get("enabled") and news)
    for _, r in selected.iterrows():
        is_penalized = show_news_marker and str(r["fon_kodu"]) in (news or {})
        fon_kodu_raw = str(r["fon_kodu"])
        fon_kodu_cell = escape(f"{fon_kodu_raw} 📰") if is_penalized else escape(fon_kodu_raw)
        score_cell = (
            f"{r['score']:.2f} (−{r['news_penalty']:.2f})"
            if is_penalized
            else f"{r['score']:.2f}"
        )
        row = [
            fon_kodu_cell,
            escape(str(r["fon_adi"])),
            escape(str(r["umbrella_type"])),
        ]
        if show_sector:
            row.append(escape(str(r["sector"])))
        row.extend([
            str(int(r["risk"])) if pd.notna(r["risk"]) else "-",
            f"{int(r['display_weight_pct'])}",
            score_cell,
        ])
        table.add_row(*row)
    total_weight = selected["display_weight_pct"].sum() if len(selected) else 0.0
    footer = ["", "", ""]
    if show_sector:
        footer.append("")
    footer.extend(["[bold]Toplam[/bold]", f"[bold]{int(total_weight)}[/bold]", ""])
    table.add_row(*footer)
    console.print(table)

    if "return_contrib" in selected.columns:
        console.print("\n[bold]Skor katkısı[/bold]  (Getiri / Büyüklük / Ücret / Momentum / −Risk / −Haber)")
        for _, r in selected.iterrows():
            console.print(
                f"  {escape(str(r['fon_kodu']))}  {_format_contributions(r)}"
            )
        console.print(
            "\n[bold]Fon verileri[/bold]  (vade dönemlerinin yıllıklandırılmış ortalama getirisi / yönetim ücreti / fon büyüklüğü)"
        )
        for _, r in selected.iterrows():
            console.print(f"  {escape(str(r['fon_kodu']))}  {_format_figures(r)}")

    if llm_mode and "llm_reason" in selected.columns:
        console.print("\n[bold]LLM gerekçeleri[/bold]")
        for _, r in selected.iterrows():
            console.print(
                f"  {escape(str(r['fon_kodu']))}  {escape(str(r['llm_reason']))}",
                soft_wrap=True,
            )
        replaced = selection_meta.get("replaced") or []
        if replaced:
            codes = ", ".join(escape(item["fon_kodu"]) for item in replaced)
            console.print(f"\nLLM'in çıkardığı kantitatif seçimler: {codes}")

    if news:
        console.print(
            "\n[bold red]📰 Olumsuz haberle penalize edilen fonlar "
            "(portföyde kaldı):[/bold red]"
        )
        for code, items in news.items():
            for item in items:
                published = f", {item['published']:%Y-%m-%d}" if item.get("published") else ""
                console.print(f"  {escape(code)} — \"{escape(item['title'])}\"  ({escape(item['source'])}{published})")
                console.print(f"        {escape(item['url'])}")

    if news_meta and news_meta.get("displaced"):
        console.print(
            "\n[bold red]⛔ Habere takılıp portföyden düşen fonlar:[/bold red]"
        )
        for idx, entry in enumerate(news_meta["displaced"]):
            if idx > 0:
                console.print()
            if entry["hits"]:
                console.print(
                    f"  {escape(entry['fon_kodu'])} — habersiz skor {entry['score_pre']:.2f} "
                    f"→ penalize edince {entry['score_post']:.2f}"
                )
                for hit in entry["hits"]:
                    published = f", {hit['published']:%Y-%m-%d}" if hit.get("published") else ""
                    console.print(f"        ↳ \"{escape(hit['title'])}\"  ({escape(hit['source'])}{published})")
                    console.print(f"        ↳ {escape(hit['url'])}")
            else:
                console.print(
                    f"  {escape(entry['fon_kodu'])} — {entry['score_pre']:.2f} "
                    f"(Başka bir fonun düşmesiyle sektör/strateji limitine takıldı)"
                )
