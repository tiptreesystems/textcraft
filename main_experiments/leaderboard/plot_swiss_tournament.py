#!/usr/bin/env python3
"""Plot cumulative score matrices and Bradley-Terry estimates for Swiss runs."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Dict, List

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import Normalize  # noqa: E402
from matplotlib.textpath import TextPath  # noqa: E402


def load_completed_swiss_report(path: Path) -> Dict[str, Any]:
    report = json.loads(path.read_text(encoding="utf-8"))
    if report.get("format") != "swiss":
        raise ValueError("report is not a Swiss tournament report")
    rounds = report.get("rounds")
    matrices = report.get("cumulative_matrices")
    if not isinstance(rounds, list) or not rounds:
        raise ValueError("Swiss report contains no completed rounds")
    if report.get("rounds_completed") != len(rounds):
        raise ValueError("rounds_completed does not match the report round list")
    if not isinstance(matrices, list) or len(matrices) != len(rounds):
        raise ValueError("Swiss report lacks one cumulative matrix per round")
    if not report.get("final_standings"):
        raise ValueError("Swiss report has no final standings")
    bradley_terry = report.get("bradley_terry") or {}
    if not bradley_terry.get("expected_score_probabilities"):
        raise ValueError("Swiss report lacks Bradley-Terry probabilities")
    for index, round_data in enumerate(rounds, start=1):
        if round_data.get("round") != index:
            raise ValueError("Swiss report rounds are not contiguous from round 1")
        if not round_data.get("standings_after"):
            raise ValueError(f"Swiss round {index} is incomplete")
    return report


def _short_label(value: str, width: int = 28) -> str:
    if len(value) <= width:
        return value
    return f"{value[: width - 9]}…{value[-8:]}"


def _format_score(value: float) -> str:
    return f"{value:.0f}" if float(value).is_integer() else f"{value:.1f}"


def _write_score_csv(
    path: Path,
    matrix: Dict[str, Any],
    *,
    include_bye: bool,
) -> None:
    players = list(matrix["players"])
    columns = players + (["Bye"] if include_bye else []) + ["Total"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Player", *columns])
        for row in players:
            values: List[str] = []
            for column in players:
                score = matrix["scores"][row][column]
                if row == column:
                    values.append("—")
                elif score is None:
                    values.append("-")
                else:
                    values.append(_format_score(float(score)))
            if include_bye:
                values.append(_format_score(float(matrix["bye_points"][row])))
            values.append(_format_score(float(matrix["totals"][row])))
            writer.writerow([row, *values])


def plot_score_matrix(
    matrix: Dict[str, Any],
    output: Path,
    *,
    include_bye: bool,
    tournament_title: str,
    dpi: int,
) -> Path:
    players = list(matrix["players"])
    columns = players + (["Bye"] if include_bye else []) + ["Total"]
    rows = len(players)
    cols = len(columns)
    highlighted = {
        (left, right) for left, right in matrix.get("highlighted_cells", [])
    }
    cell_colors: List[List[str]] = []
    cell_text: List[List[str]] = []
    for row in players:
        row_colors: List[str] = []
        row_text: List[str] = []
        for column in players:
            score = matrix["scores"][row][column]
            if row == column:
                row_text.append("—")
                row_colors.append("#eaeef2")
            elif score is None:
                row_text.append("-")
                row_colors.append("#ffffff")
            else:
                row_text.append(_format_score(float(score)))
                row_colors.append(
                    "#fff1b8" if (row, column) in highlighted else "#f6f8fa"
                )
        if include_bye:
            row_text.append(_format_score(float(matrix["bye_points"][row])))
            row_colors.append(
                "#d8f5dc"
                if matrix.get("highlighted_bye") == row
                else "#f0fff4"
            )
        row_text.append(_format_score(float(matrix["totals"][row])))
        row_colors.append("#ddf4ff")
        cell_text.append(row_text)
        cell_colors.append(row_colors)

    fig_width = max(8.0, cols * 1.15 + 3.0)
    fig_height = max(4.8, rows * 0.62 + 2.8)
    fig, ax = plt.subplots(figsize=(fig_width, fig_height))
    ax.axis("off")
    table = ax.table(
        cellText=cell_text,
        cellColours=cell_colors,
        rowLabels=[_short_label(player) for player in players],
        colLabels=[_short_label(column) for column in columns],
        cellLoc="center",
        rowLoc="right",
        loc="center",
    )
    table.auto_set_font_size(False)
    table.set_fontsize(max(6.5, 9.5 - max(0, rows - 8) * 0.25))
    table.scale(1.0, 1.55)
    for (row_index, _column_index), cell in table.get_celld().items():
        cell.set_edgecolor("#8c959f")
        cell.set_linewidth(0.7)
        if row_index == 0:
            cell.set_facecolor("#24292f")
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
    round_number = int(matrix["through_round"])
    ax.set_title(
        f"{tournament_title}\nCumulative Swiss Score Matrix through Round "
        f"{round_number}\nYellow/green cells were added in this round",
        fontsize=14,
        fontweight="bold",
        pad=20,
    )
    fig.tight_layout()
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def _write_bradley_terry_csv(path: Path, report: Dict[str, Any]) -> None:
    players = _ranked_bradley_terry_players(report)
    bradley_terry = report["bradley_terry"]
    probabilities = bradley_terry["expected_score_probabilities"]
    abilities = bradley_terry["abilities"]
    ratings = bradley_terry["ratings"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Rank", "Player", "Ability", "Rating", *players])
        for rank, row in enumerate(players, start=1):
            writer.writerow(
                [
                    rank,
                    row,
                    f"{float(abilities[row]):.8f}",
                    f"{float(ratings[row]):.4f}",
                    *[
                        f"{float(probabilities[row][column]):.6f}"
                        for column in players
                    ],
                ]
            )


def _ranked_bradley_terry_players(report: Dict[str, Any]) -> List[str]:
    """Order players from strongest to weakest, stably breaking rating ties."""

    players = list(report["players"])
    ratings = report["bradley_terry"]["ratings"]
    initial_position = {player: index for index, player in enumerate(players)}
    return sorted(
        players,
        key=lambda player: (
            -float(ratings[player]),
            initial_position[player],
        ),
    )


def _format_ability(value: float) -> str:
    if value == 0.0 or 0.001 <= abs(value) < 1000.0:
        return f"{value:.4f}"
    return f"{value:.3e}"


def plot_bradley_terry_matrix(
    report: Dict[str, Any],
    output: Path,
    *,
    tournament_title: str,
    dpi: int,
) -> Path:
    players = _ranked_bradley_terry_players(report)
    bradley_terry = report["bradley_terry"]
    probabilities = bradley_terry["expected_score_probabilities"]
    values = [
        [float(probabilities[row][column]) for column in players]
        for row in players
    ]
    size = max(6.5, len(players) * 0.8 + 2.5)
    fig, ax = plt.subplots(figsize=(size, size), constrained_layout=True)
    image = ax.imshow(values, cmap="RdYlGn", norm=Normalize(vmin=0.0, vmax=1.0))
    ax.set_xticks(range(len(players)), players)
    ax.set_yticks(range(len(players)), players)
    plt.setp(ax.get_xticklabels(), rotation=45, ha="right", rotation_mode="anchor")
    for row_index, row in enumerate(players):
        for column_index, column in enumerate(players):
            value = float(probabilities[row][column])
            ax.text(
                column_index,
                row_index,
                f"{value:.1%}",
                ha="center",
                va="center",
                fontsize=max(6.0, 9.0 - max(0, len(players) - 8) * 0.2),
                color="white" if value < 0.18 or value > 0.82 else "#24292f",
            )
    ax.set_xlabel("Column player")
    ax.set_ylabel("Row player")
    colorbar = fig.colorbar(image, ax=ax, fraction=0.046, pad=0.04)
    colorbar.set_label("Expected score")
    ax.set_title(
        f"{tournament_title}\nBradley–Terry Expected Score of Row vs Column"
        f"\nThrough Round {report['rounds_completed']}",
        fontsize=14,
        fontweight="bold",
        pad=18,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def plot_bradley_terry_ratings(
    report: Dict[str, Any],
    output: Path,
    *,
    tournament_title: str,
    dpi: int,
) -> Path:
    """Render a separate ratings table with unabridged, width-fitted names."""
    players = _ranked_bradley_terry_players(report)
    abilities = report["bradley_terry"]["abilities"]
    ratings = report["bradley_terry"]["ratings"]
    font_size = 11
    # Measure labels in points, then allow for the player cells' padding.
    label_width = max(
        TextPath((0, 0), player, size=font_size).get_extents().width
        for player in players
    ) / 72.0
    column_widths = [0.65, max(4.0, label_width / 0.9 + 0.2), 1.25, 1.25]
    table_width = sum(column_widths)
    fig_width = table_width + 0.5
    fig_height = max(3.2, (len(players) + 1) * 0.38 + 1.4)
    fig, ax = plt.subplots(figsize=(fig_width, fig_height))
    fig.subplots_adjust(
        left=0.25 / fig_width,
        right=1.0 - 0.25 / fig_width,
        bottom=0.25 / fig_height,
        top=1.0 - 1.15 / fig_height,
    )
    ax.axis("off")
    score_rows = [
        [
            rank,
            player,
            _format_ability(float(abilities[player])),
            f"{float(ratings[player]):.1f}",
        ]
        for rank, player in enumerate(players, start=1)
    ]
    score_table = ax.table(
        cellText=score_rows,
        colLabels=["Rank", "Player", "Ability", "Rating"],
        cellLoc="center",
        colLoc="center",
        bbox=[0, 0, 1, 1],
        colWidths=[width / table_width for width in column_widths],
    )
    score_table.auto_set_font_size(False)
    score_table.set_fontsize(font_size)
    for (row_index, column_index), cell in score_table.get_celld().items():
        cell.set_edgecolor("#8c959f")
        cell.set_linewidth(0.7)
        if column_index == 1:
            cell.get_text().set_ha("left")
            cell.PAD = 0.05
        if row_index == 0:
            cell.set_facecolor("#24292f")
            cell.get_text().set_color("white")
            cell.get_text().set_fontweight("bold")
        elif row_index == 1:
            cell.set_facecolor("#dafbe1")
        elif row_index == len(players):
            cell.set_facecolor("#ffebe9")
        elif row_index % 2 == 0:
            cell.set_facecolor("#f6f8fa")
    fig.suptitle(
        f"{tournament_title}\nBradley–Terry Scores and Ratings"
        f" through Round {report['rounds_completed']}\nStrongest → Weakest",
        fontsize=14,
        fontweight="bold",
        y=1.0 - 0.18 / fig_height,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output, dpi=dpi, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return output


def plot_swiss_report(
    report_path: Path,
    output_dir: Path | None = None,
    *,
    title: str | None = None,
    dpi: int = 160,
) -> List[Path]:
    report = load_completed_swiss_report(report_path)
    output_dir = output_dir or report_path.parent
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = report_path.stem
    tournament_title = title or f"Swiss Tournament: {report['name']}"
    include_bye = any(round_data.get("bye") for round_data in report["rounds"])
    outputs: List[Path] = []
    for matrix in report["cumulative_matrices"]:
        round_number = int(matrix["through_round"])
        png = output_dir / f"{stem}_round_{round_number:02d}_score_matrix.png"
        csv_path = output_dir / f"{stem}_round_{round_number:02d}_score_matrix.csv"
        plot_score_matrix(
            matrix,
            png,
            include_bye=include_bye,
            tournament_title=tournament_title,
            dpi=dpi,
        )
        _write_score_csv(csv_path, matrix, include_bye=include_bye)
        outputs.extend([png, csv_path])
    bt_png = output_dir / f"{stem}_bradley_terry_matrix.png"
    bt_ratings_png = output_dir / f"{stem}_bradley_terry_ratings.png"
    bt_csv = output_dir / f"{stem}_bradley_terry_matrix.csv"
    plot_bradley_terry_matrix(
        report,
        bt_png,
        tournament_title=tournament_title,
        dpi=dpi,
    )
    plot_bradley_terry_ratings(
        report,
        bt_ratings_png,
        tournament_title=tournament_title,
        dpi=dpi,
    )
    _write_bradley_terry_csv(bt_csv, report)
    outputs.extend([bt_png, bt_ratings_png, bt_csv])
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--title", default=None)
    parser.add_argument("--dpi", type=int, default=160)
    args = parser.parse_args()
    outputs = plot_swiss_report(
        args.report,
        args.output_dir,
        title=args.title,
        dpi=args.dpi,
    )
    for output in outputs:
        print(output)


if __name__ == "__main__":
    main()
