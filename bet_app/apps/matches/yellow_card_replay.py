from collections import Counter
from statistics import mean

from .yellow_card_regimes import EARLY_THRESHOLD
from .yellow_card_regimes import HALFTIME_MINUTE
from .yellow_card_regimes import V2_END
from .yellow_card_regimes import V3_START
from .yellow_card_regimes import evaluate_regimes
from .yellow_cards import ALERT_PROBABILITY
from .yellow_cards import ANCHOR_MINUTE
from .yellow_cards import estimate_yellow_cards
from .yellow_cards import league_card_baseline
from .yellow_cards import team_yellow_cards

VARIANTS = ("Legacy", "V2", "V3", "Dual")


def compare_regimes(matches, stdout):
    scores = {name: [] for name in VARIANTS}
    alerts = {name: [] for name in VARIANTS}
    gates = {name: Counter() for name in VARIANTS}
    for match in matches:
        first_estimates, first_alerts = replay_match(match, gates)
        for name in VARIANTS:
            scores[name].extend(
                (chance - (match.total_cards >= int(target))) ** 2
                for target, chance in first_estimates[name].items()
            )
            if name in first_alerts:
                target, minute = first_alerts[name]
                alerts[name].append((match.total_cards >= target, minute))

    for name in VARIANTS:
        pairs, signals = scores[name], alerts[name]
        brier = f"{mean(pairs):.4f}" if pairs else "n/a"
        minute = f"{mean(minute for _, minute in signals):.1f}" if signals else "n/a"
        hits = sum(hit for hit, _ in signals)
        stdout.write(
            f"{name}: {hits}/{len(signals)} alerts hit. "
            f"Average trigger minute: {minute}. Brier: {brier} ({len(pairs)} pairs)."
        )
        stdout.write(f"  Gates: {dict(gates[name])}")


def replay_match(match, gates):
    baseline = league_card_baseline(match)
    history = []
    first_estimates = {name: {} for name in VARIANTS}
    first_alerts = {}
    samples = match.live_samples.filter(
        elapsed_minute__range=(HALFTIME_MINUTE, V2_END),
    ).order_by("captured_at", "pk")
    for sample in samples:
        if sample.fixture.get("fixture", {}).get("status", {}).get("short") != "2H":
            continue
        counts = team_yellow_cards(sample, match=match)
        if counts is None:
            continue
        if sample.elapsed_minute >= V3_START:
            candidates = compare_sample(sample, counts, history, baseline, gates)
            for name, probabilities in candidates.items():
                for target, chance in probabilities.items():
                    first_estimates[name].setdefault(target, chance)
                threshold = (
                    EARLY_THRESHOLD
                    if name != "Legacy" and sample.elapsed_minute < ANCHOR_MINUTE
                    else ALERT_PROBABILITY
                )
                qualified = [int(t) for t, p in probabilities.items() if p >= threshold]
                gates[name]["QUALIFIED" if qualified else "BELOW_THRESHOLD"] += 1
                if qualified:
                    first_alerts.setdefault(
                        name, (max(qualified), sample.elapsed_minute)
                    )
        history.append((sample.elapsed_minute, counts))
    return first_estimates, first_alerts


def compare_sample(sample, counts, history, baseline, gates):
    regimes = evaluate_regimes(sample.elapsed_minute, counts, history, baseline)
    forecast = estimate_yellow_cards(sample, baseline=baseline)
    candidates = {}
    if forecast:
        candidates["Legacy"] = forecast["probabilities"]
    else:
        gates["Legacy"]["NO_FORECAST"] += 1
    for name, result in regimes.items():
        if isinstance(result, str):
            gates[name][result] += 1
        else:
            candidates[name] = result["probabilities"]
            if result["low_history"]:
                gates[name]["LOW_HIST_SAMPLE"] += 1
    if candidates.keys() & regimes.keys():
        dual = {}
        for name in regimes:
            for target, probability in candidates.get(name, {}).items():
                dual[target] = max(dual.get(target, 0), probability)
        candidates["Dual"] = dual
    else:
        gates["Dual"]["NO_TRIGGER"] += 1
    return candidates
