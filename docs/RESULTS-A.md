# Model results

<!-- agency:S&P:start -->
## S&P
| Train n | Train firms | Train years | Test n | Categories train | Categories test | Floors |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 10842 | 1 | 7 | no |
| 179 | 179 | 2 | 10664 | 6 | 7 | no |
| 841 | 668 | 3 | 10002 | 7 | 7 | no |
| 1587 | 778 | 4 | 9256 | 7 | 7 | no |
| 2367 | 844 | 5 | 8476 | 7 | 7 | yes |
| 3183 | 918 | 6 | 7660 | 7 | 7 | no |
| 3990 | 968 | 7 | 6853 | 7 | 7 | no |
| 4821 | 1026 | 8 | 6022 | 7 | 7 | no |
| 5648 | 1080 | 9 | 5195 | 7 | 7 | no |
| 6484 | 1129 | 10 | 4359 | 7 | 7 | no |
| 7287 | 1156 | 11 | 3556 | 7 | 7 | no |
| 8066 | 1202 | 12 | 2777 | 7 | 7 | no |
| 8923 | 1280 | 13 | 1920 | 7 | 7 | no |
| 9778 | 1316 | 14 | 1065 | 7 | 7 | no |
| 10625 | 1341 | 15 | 218 | 7 | 6 | no |
| 10843 | 1346 | 16 | 0 | 7 | 0 | no |
| Agency | Model | Input set | Selected | F(0) | DC | ADC | std(Y) | Category exact | Category within one | Off-by-two+ | Log loss | ECE | CCC ratio | Baseline log loss | Baseline off-by-two+ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| S&P | baseline | acct | no | 0.103078358209 | n/a | 3.72376399254 | n/a | 0.342117537313 | 0.865904850746 | 0.134095149254 | 1.47921161975 | n/a | n/a | n/a | 0.134095149254 |
| S&P | ordered_probit | acct | no | 0.154384328358 | 1.36275652985 | 2.61135727612 | 3.18037622951 | 0.392723880597 | 0.830223880597 | 0.169776119403 | 1.39951564182 | 0.0256101605281 | 0.635804704533 | 1.47921161975 | 0.134095149254 |
| S&P | random_forest | acct | yes | 0.17922108209 | 0.0478078358209 | 2.19309701493 | 2.95572109172 | 0.454524253731 | 0.886427238806 | 0.113572761194 | 1.73265642671 | 0.126306444321 | 0.727089671307 | 1.47921161975 | 0.134095149254 |
Model inputs: accounting only (interest coverage pieces, operating margin, long-term and total debt to assets); no market inputs, so any current filer can be graded.
<!-- agency:S&P:end -->

<!-- agency:Fitch:start -->
## Fitch
| Train n | Train firms | Train years | Test n | Categories train | Categories test | Floors |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 3471 | 1 | 7 | no |
| 210 | 210 | 2 | 3262 | 6 | 7 | no |
| 441 | 240 | 3 | 3031 | 6 | 7 | no |
| 672 | 250 | 4 | 2800 | 6 | 7 | no |
| 918 | 266 | 5 | 2554 | 7 | 7 | yes |
| 1178 | 283 | 6 | 2294 | 7 | 7 | no |
| 1448 | 300 | 7 | 2024 | 7 | 7 | no |
| 1729 | 324 | 8 | 1743 | 7 | 7 | no |
| 2017 | 346 | 9 | 1455 | 7 | 7 | no |
| 2308 | 367 | 10 | 1164 | 7 | 7 | no |
| 2636 | 409 | 11 | 836 | 7 | 7 | no |
| 3000 | 449 | 12 | 472 | 7 | 7 | no |
| 3383 | 475 | 13 | 89 | 7 | 6 | no |
| 3472 | 482 | 14 | 0 | 7 | 0 | no |
| Agency | Model | Input set | Selected | F(0) | DC | ADC | std(Y) | Category exact | Category within one | Off-by-two+ | Log loss | ECE | CCC ratio | Baseline log loss | Baseline off-by-two+ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Fitch | baseline | acct | no | 0.186055323986 | n/a | 2.25350511557 | n/a | 0.481621826449 | 0.858658582797 | 0.141341417203 | 1.40369951423 | n/a | n/a | n/a | 0.141341417203 |
| Fitch | ordered_probit | acct | no | 0.236074270557 | -0.912087912088 | 2.11254262978 | 2.80607285433 | 0.46835922698 | 0.851837817355 | 0.148162182645 | 1.3320707093 | 0.0211995437396 | 0.926744134261 | 1.40369951423 | 0.141341417203 |
| Fitch | random_forest | acct | yes | 0.245926487306 | -0.0560818491853 | 2.0848806366 | 2.96101356314 | 0.490337248958 | 0.890867752937 | 0.109132247063 | 2.15560134675 | 0.131930134844 | 1.284 | 1.40369951423 | 0.141341417203 |
Model inputs: accounting only (interest coverage pieces, operating margin, long-term and total debt to assets); no market inputs, so any current filer can be graded.
<!-- agency:Fitch:end -->

<!-- agency:Moody's:start -->
## Moody's
| Train n | Train firms | Train years | Test n | Categories train | Categories test | Floors |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 7041 | 1 | 7 | no |
| 3 | 3 | 2 | 7039 | 2 | 7 | no |
| 453 | 453 | 3 | 6589 | 7 | 7 | no |
| 978 | 551 | 4 | 6064 | 7 | 7 | no |
| 1537 | 616 | 5 | 5505 | 7 | 7 | yes |
| 2097 | 660 | 6 | 4945 | 7 | 7 | no |
| 2682 | 709 | 7 | 4360 | 7 | 7 | no |
| 3274 | 765 | 8 | 3768 | 7 | 7 | no |
| 3874 | 802 | 9 | 3168 | 7 | 7 | no |
| 4465 | 837 | 10 | 2577 | 7 | 7 | no |
| 5037 | 877 | 11 | 2005 | 7 | 7 | no |
| 5661 | 939 | 12 | 1381 | 7 | 7 | no |
| 6292 | 979 | 13 | 750 | 7 | 7 | no |
| 6929 | 1009 | 14 | 113 | 7 | 7 | no |
| 7042 | 1012 | 15 | 0 | 7 | 0 | no |
| Agency | Model | Input set | Selected | F(0) | DC | ADC | std(Y) | Category exact | Category within one | Off-by-two+ | Log loss | ECE | CCC ratio | Baseline log loss | Baseline off-by-two+ |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Moody's | baseline | acct | no | 0.15107785498 | n/a | 2.34188491003 | n/a | 0.348654908249 | 0.841261357563 | 0.158738642437 | 1.35150732817 | n/a | n/a | n/a | 0.158738642437 |
| Moody's | ordered_probit | acct | no | 0.223053625512 | 0.822732941386 | 2.01852841618 | 2.78586117694 | 0.495100659184 | 0.894174238375 | 0.105825761625 | 1.28944705013 | 0.0474692375399 | 0.793416635475 | 1.35150732817 | 0.158738642437 |
| Moody's | random_forest | acct | yes | 0.217174416533 | 0.231783360057 | 2.04792446107 | 2.96530954958 | 0.541599857474 | 0.899340815963 | 0.100659184037 | 2.2659226193 | 0.0882788134646 | 0.912374561589 | 1.35150732817 | 0.158738642437 |
Moody's test window ends 2024-11-15 (last rating action date in 17g-7 data; histories are published with a lag)
Moody's rows filed after 2024-11-15 dropped (no known grade after the data end).
Model inputs: accounting only (interest coverage pieces, operating margin, long-term and total debt to assets); no market inputs, so any current filer can be graded.
<!-- agency:Moody's:end -->
