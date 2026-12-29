|Route|Round|CPU vs α2 %|CPU vs PUT %|RX vs PUT %|TX vs PUT %|Write vs PUT %|Open p95 vs PUT %|Fsync p95 vs PUT %|Total p95 vs PUT %|Total p95 vs α2 %|
|---|---|---|---|---|---|---|---|---|---|---|
|N1|1|0.434|0.631|-45.886|-45.886|0.067|4.695|12.489|10.893|10.220|
|N1|2|2.811|1.067|-45.897|-45.897|0.055|6.070|-12.298|-6.322|-8.390|
|A|1|36.322|34.170|-5.964|26.996|—|2.157|3.656|0.050|-1.212|
|A|2|35.273|36.746|-5.930|27.046|—|1.398|-3.144|0.437|4.072|
|proxy|1|33.833|34.265|-5.903|27.058|—|3.990|-3.847|-1.147|-1.965|
|proxy|2|33.851|34.330|-5.899|27.058|—|3.558|-5.668|-1.932|-1.683|

## Phases of the save at total rank 29 / 总耗时第 29 位的各阶段（ms）

|Route|Round|Method|Rep|Open|Write|Fsync|Close|Total|
|---|---|---|---|---|---|---|---|---|
|N1|1|base|12|164.208|0.452|343.770|0.017|508.447|
|N1|1|put|21|156.283|0.522|348.525|0.031|505.362|
|N1|1|dsync|18|167.829|0.433|392.126|0.022|560.410|
|N1|2|base|12|162.816|0.531|353.105|0.038|516.490|
|N1|2|put|13|153.172|0.527|351.372|0.018|505.089|
|N1|2|dsync|25|165.934|0.515|306.664|0.045|473.158|
|A|1|base|7|617.267|1.028|696.037|0.158|1314.489|
|A|1|put|8|601.774|1.068|694.938|0.130|1297.910|
|A|1|dsync|31|588.208|0.908|709.160|0.284|1298.561|
|A|2|base|31|555.256|0.978|651.965|0.030|1208.228|
|A|2|put|29|539.520|0.973|711.421|0.036|1251.950|
|A|2|dsync|4|547.922|64.459|644.502|0.538|1257.421|
|proxy|1|base|26|789.204|0.817|460.755|0.085|1250.862|
|proxy|1|put|29|787.140|1.045|452.280|0.035|1240.500|
|proxy|1|dsync|8|782.071|1.078|442.987|0.141|1226.276|
|proxy|2|base|5|770.669|0.903|456.020|0.033|1227.625|
|proxy|2|put|3|772.031|0.957|457.719|0.033|1230.740|
|proxy|2|dsync|22|770.416|0.861|434.042|1.646|1206.966|

## Recovery observations / 恢复观测

|Stage|Injection|Errno|Journal|Remote|Pending before cleanup|Cases|
|---|---|---|---|---|---|---|
|copy|reject|116|aborted|original|0|6|
|copy|lost|5|aborted|original|0|6|
|copy|kill|103|parts|original|1|6|
|upload|reject|116|aborted|original|0|6|
|upload|lost|5|aborted|original|0|6|
|upload|kill|103|parts|original|1|6|
|complete|reject|116|aborted|external|0|6|
|complete|lost|5|completing|draft|0|6|
|complete|kill|103|completing|draft|0|6|
|abort|reject|116|aborting|original|1|6|
|abort|lost|116|aborting|original|0|6|
|abort|kill|103|aborting|original|0|6|
