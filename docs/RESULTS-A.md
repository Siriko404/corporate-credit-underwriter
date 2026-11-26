# A: model results (set1, market inputs) - aggregates only

**This is the second read of the test years.** The first read (lock `a-official`, main efc62b1) tested the accounting-only model (acct), which is not the owner's model: the owner asked for market inputs ("With market"). The second read tests the set1 model (seven accounting inputs plus size, beta and se) under a new lock `a-set1-final` (2026-11-26 23:19Z, main 7bac7ea); the old lock and outputs are kept. There is no third read: a miss is reported as a miss; nothing was refitted after it.

## Set-up
- Labels: S&P, Moody's (labels end 2024-11-15; the test window ends there) and Fitch agency ratings. Inputs: SEC first-filed 10-K facts and the licensed daily stock file (to 2024-12-30), panel code at main (panels built 2026-11-26 21:30-22:20Z).
- Strict temporal split; model chosen on the validation year only (random forest for all three agencies); test probabilities calibrated with one temperature per candidate fitted on the validation year only (random forest T = 0.729 S&P, 0.708 Fitch, 0.729 Moody's).
- Library versions recorded with the models: scikit-learn 1.5.2, joblib 1.6.0, numpy 2.5.5, scipy 1.18.1, python 3.13.

| Agency | Train years | Validation | Test years | Test rows |
|---|---|---|---|---|
| S&P | 2009-2013 | 2013 | 2014-2024 | 8576 |
| Fitch | 2010-2015 | 2015 | 2016-2024 | 2639 |
| Moody's | 2010-2014 | 2014 | 2015-2024 | 5613 |

## The bar
- As recorded: `src/crmodel/bar.json` (sha256 5880a704e7f1243a3aaa65d4d0700f7c7c570393c15facb12ac3349edbf750bd; relay A-BAR.md), fixed 2026-11-26 21:31Z before any set1 test read. All four criteria are relative (no numeric threshold was found in an opened source).
- As amended: `src/crmodel/bar_amended.json` (sha256 8851a3481e593c37606d8f8777af60012102ffb044617b0d4214e43f9f6015e5; relay A-BAR-ADDENDUM.md). The addendum was written after validation numbers were seen and before any test read, with the control table as the reason (no model of any agency had validation ECE no higher than the naive baseline's). It changes criterion 4 only: log loss and Brier against naive decide; ECE is reported, not scored. The BCBS paper says the Brier score is not a pure calibration measure, so under the addendum no pure calibration measure is scored: log loss and Brier judge overall probability quality, and ECE is a number only.

## Results on the test years (chosen model = random forest)

| Agency | Model | Exact notch | Within one notch | Category within one | 7-cat log loss | 7-cat Brier | ECE (reported) | AUC IG vs rest | AUC weakest vs rest |
|---|---|---|---|---|---|---|---|---|---|
| S&P | random forest | 0.2816 | 0.6391 | 0.9743 | 0.9952 | 0.5110 | 0.0665 | 0.9414 | 0.9473 |
| S&P | ordered probit | 0.2563 | 0.6240 | 0.9769 | 0.9629 | 0.5300 | 0.0450 | 0.9305 | 0.9448 |
| S&P | naive | 0.1031 | 0.2726 | 0.8659 | 1.4792 | 0.7408 | 0.0455 | 0.5 | 0.5 |
| Fitch | random forest | 0.3164 | 0.6196 | 0.9424 | 1.1309 | 0.5315 | 0.0869 | 0.8814 | 0.9168 |
| Fitch | ordered probit | 0.2774 | 0.5889 | 0.9572 | 1.0172 | 0.5441 | 0.0693 | 0.8812 | 0.8898 |
| Fitch | naive | 0.1861 | 0.4816 | 0.8587 | 1.4037 | 0.6968 | 0.0467 | 0.5 | 0.5 |
| Moody's | random forest | 0.3046 | 0.6522 | 0.9608 | 1.1994 | 0.4834 | 0.0779 | 0.8838 | 0.9362 |
| Moody's | ordered probit | 0.3127 | 0.6572 | 0.9562 | 1.0011 | 0.4929 | 0.0199 | 0.8652 | 0.9408 |
| Moody's | naive | 0.1511 | 0.4388 | 0.8413 | 1.3515 | 0.6737 | 0.0688 | 0.5 | 0.5 |

## Verdicts

| Agency | 1 beats naive and ordered probit | 2 rank ordering | 3 notch accuracy | 4 calibration as recorded (log loss, Brier, ECE) | 4 as amended (log loss, Brier) | Bar as recorded | Bar as amended |
|---|---|---|---|---|---|---|---|
| S&P | miss (beats naive; not the probit) | pass | pass | miss (ECE) | pass | MISS | MISS |
| Fitch | miss (beats naive; not the probit) | pass | pass | miss (ECE) | pass | MISS | MISS |
| Moody's | pass | miss (weakest-category AUC below the probit) | miss (within-one-notch below the probit) | miss (ECE) | pass | MISS | MISS |

In plain words: the market-input random forest is far better than the naive baseline on every scored measure in every agency, but it is not better than the simpler ordered probit, so it misses the fixed bar in all three agencies, as recorded and as amended.
The simpler ordered probit did better than the chosen forest on the test years on several measures (log loss in all three agencies; category within-one accuracy for S&P and Fitch; within-one-notch accuracy and weakest-category AUC for Moody's). Switching to the probit now would be choosing the model on test data, so it was not done: the model chosen on the validation year stays the model.

## Run-time grade (skill)
- No public price source is used (owner ruling 2026-11-26: no paid price data; the free Tiingo plan's own Terms of Use, sections 1.6(a) and 1.7(c), forbid storing derived values and operating a model on its data, so the Tiingo key is not used).
- A filer is graded from its latest fiscal year that the licensed prices cover (fiscal year end on or before 2024-12-31 within 14 days of the last price row), from that year's first-filed 10-K in the bulk SEC companyfacts file, with the training panel's own code; the review says "as of FY<year> (licensed market data ends 2024-12-30)". A filer with no licensed price row (no stock link, or listed after the data end) gets "no licensed market data for any fiscal year to 2024". An absent input takes the training median, as in training, and the review says so.
- Limit: the grade check recomputes with the same code and the same SEC bulk file as training, so it proves the grade is reproducible and matches how the model was trained, not that every SEC tag choice is right. Train/serve parity on 8 used firms with a training row: 9 of 10 inputs identical; size differs by at most 0.012 (log units) because training stored one CPI value per fiscal year.
