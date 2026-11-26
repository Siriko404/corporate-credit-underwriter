import math
from collections import Counter

CATEGORIES = ((1, 4), (5, 7), (8, 10), (11, 13), (14, 16), (17, 19), (20, 21))
CCC_LO = 17
CCC_HI = 21


def category(notch):
    for i, (lo, hi) in enumerate(CATEGORIES):
        if lo <= notch <= hi:
            return i
    raise ValueError(notch)


def category_probs(vec):
    return [sum(vec[lo - 1:hi]) for lo, hi in CATEGORIES]


def category_freq(train_y, n):
    total = len(train_y)
    return [sum(1 for y in train_y if category(y) == c) / total for c in range(n)]



def roc_auc(labels, score_vals):
    """Exact rank-based ROC AUC (Mann-Whitney U); returns None if only one class."""
    pairs = sorted(zip(score_vals, labels), key=lambda x: x[0])
    pos = sum(1 for _, y in pairs if y == 1)
    neg = len(pairs) - pos
    if pos == 0 or neg == 0:
        return None
    rank_sum = 0.0
    i = 0
    n = len(pairs)
    while i < n:
        j = i
        while j + 1 < n and pairs[j + 1][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        pos_in_tie = sum(1 for k in range(i, j + 1) if pairs[k][1] == 1)
        rank_sum += pos_in_tie * avg_rank
        i = j + 1
    return (rank_sum - pos * (pos + 1) / 2.0) / (pos * neg)


def scores(proba, y_true, train_y):
    n = len(y_true)
    pred_notch = [max(range(21), key=lambda j, v=v: v[j]) + 1 for v in proba]
    diffs = [p - t for p, t in zip(pred_notch, y_true)]

    f0 = sum(1 for d in diffs if d == 0) / n
    f_w1 = sum(1 for d in diffs if abs(d) <= 1) / n
    dc = sum(diffs) / n
    adc = sum(abs(d) for d in diffs) / n
    std_y = math.sqrt(sum((d - dc) ** 2 for d in diffs) / n)
    f_table = {i: sum(1 for d in diffs if d == i) / n for i in range(-20, 21)}

    cat_p = [category_probs(v) for v in proba]
    pred_cat = [max(range(len(cp)), key=lambda c, cp=cp: cp[c]) for cp in cat_p]
    true_cat = [category(t) for t in y_true]
    cat_exact = sum(int(p == t) for p, t in zip(pred_cat, true_cat)) / n
    cat_w1 = sum(int(abs(p - t) <= 1) for p, t in zip(pred_cat, true_cat)) / n
    off2plus = sum(int(abs(p - t) >= 2) for p, t in zip(pred_cat, true_cat)) / n

    log_loss7 = -sum(
        math.log(max(cp[t], 1e-15)) for cp, t in zip(cat_p, true_cat)
    ) / n

    bins = [[] for _ in range(10)]
    for cp, t in zip(cat_p, true_cat):
        conf = max(cp)
        bins[min(int(conf * 10), 9)].append((conf, int(cp.index(conf) == t)))
    ece10 = sum(
        (len(group) / n)
        * abs(
            sum(int(ok) for _, ok in group) / len(group)
            - sum(conf for conf, _ in group) / len(group)
        )
        for group in bins
        if group
    )

    ccc_num = sum(sum(v[CCC_LO - 1:CCC_HI]) for v in proba)
    ccc_den = sum(1 for t in y_true if CCC_LO <= t <= CCC_HI)
    ccc_ratio = ccc_num / ccc_den if ccc_den else None

    train_freq = category_freq(train_y, len(CATEGORIES))
    base_log_loss = -sum(
        math.log(max(train_freq[t], 1e-15)) for t in true_cat
    ) / n

    brier7 = sum(
        sum((cp[c] - (1.0 if c == t else 0.0)) ** 2 for c in range(len(CATEGORIES)))
        for cp, t in zip(cat_p, true_cat)
    ) / n
    hy_scores = [sum(v[10:21]) for v in proba]
    hy_labels = [1 if t >= 11 else 0 for t in y_true]
    auc_ig_hy = roc_auc(hy_labels, hy_scores)
    weak_scores = [sum(v[CCC_LO - 1:CCC_HI]) for v in proba]
    weak_labels = [1 if CCC_LO <= t <= CCC_HI else 0 for t in y_true]
    auc_weakest = roc_auc(weak_labels, weak_scores)

    return {
        "F0": f0,
        "F_w1": f_w1,
        "brier7": brier7,
        "auc_ig_hy": auc_ig_hy,
        "auc_weakest": auc_weakest,
        "DC": dc,
        "ADC": adc,
        "stdY": std_y,
        "F_table": f_table,
        "cat_exact": cat_exact,
        "cat_w1": cat_w1,
        "off2plus": off2plus,
        "log_loss7": log_loss7,
        "ece10": ece10,
        "ccc_ratio": ccc_ratio,
        "base_log_loss": base_log_loss,
    }


def baseline(train_y, y_true):
    counts = Counter(train_y)
    notch = counts.most_common(1)[0][0]
    train_cats = [category(y) for y in train_y]
    cat = Counter(train_cats).most_common(1)[0][0]
    freq = category_freq(train_y, len(CATEGORIES))
    true_cats = [category(y) for y in y_true]
    total = len(y_true)
    return {
        "notch": notch,
        "category": cat,
        "freq": freq,
        "F0": sum(int(y == notch) for y in y_true) / total,
        "F_w1": sum(int(abs(int(y) - notch) <= 1) for y in y_true) / total,
        "brier7": sum(
            sum((freq[c] - (1.0 if c == tc else 0.0)) ** 2 for c in range(len(CATEGORIES)))
            for tc in true_cats
        ) / total,
        "auc_ig_hy": 0.5,
        "auc_weakest": 0.5,
        "cat_exact": sum(int(c == cat) for c in true_cats) / total,
        "cat_w1": sum(int(abs(c - cat) <= 1) for c in true_cats) / total,
        "ADC": sum(abs(int(y) - notch) for y in y_true) / total,
        "off2plus": sum(int(abs(c - cat) >= 2) for c in true_cats) / total,
        "log_loss7": -sum(math.log(max(freq[c], 1e-15)) for c in true_cats)
        / total,
        # Naive ten-bin calibration error: one confidence (the top training frequency) for every row.
        "ece10": abs(
            sum(int(c == max(range(len(freq)), key=lambda k: freq[k])) for c in true_cats) / total
            - max(freq)
        ),
    }
