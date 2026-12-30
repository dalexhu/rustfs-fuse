## Writer A / 入口 A

# RustFS · conditional PUT (ms)

|Layout|Round|Control p50|Control p95|Trace p50|Trace p95|Trace Δ p50 %|Sync windows /30|Calls p50|Union p50|Union at trace p95|
|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|25.562|39.385|37.381|49.462|46.237|30|24.000|19.220|26.272|
|volumes|2|26.918|40.028|36.520|53.418|35.672|30|24.000|19.474|36.168|

## Trace · union within each PUT / 请求内同步区间并集 (ms)

|Layout|Round|fdatasync calls|fsync calls|fdatasync p50|fsync p50|Union p95|Union share p50 %|Sum / union p50|
|---|---|---|---|---|---|---|---|---|
|volumes|1|12.000|12.000|16.130|12.091|31.825|51.349|2.943|
|volumes|2|12.000|12.000|16.210|11.341|33.816|54.543|2.976|

## Control · device and scheduling / 无跟踪的设备与调度窗口

|Layout|Round|Span p50 ms|Block KiB p50|Writes /30|Flushes|Device write ms/op|Weighted ms/ms|Quiet ms/ms|CPU p50 ms|Runqueue p50 ms|Runqueue p95 ms|Throttle ms|Steal %|Quiet steal %|Churn|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|28.032|2136.000|30|95|0.368|0.898|0.007|18.903|16.256|21.018|0.000|0.221|0.071|0|
|volumes|2|28.568|2136.000|30|93|0.530|1.032|0.014|16.487|13.640|18.643|0.000|0.203|0.000|0|

## Control · paired counters / 同窗口关联

|Layout|Round|PUT p95 ms|Wait at p95 ms|CPU at p95 ms|Device writes at p95|Weighted ms at p95|Wait r|Device write ms r|Steal ticks|Quiet steal ticks|
|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|39.385|17.743|25.879|58|49|0.200|0.905|3|1|
|volumes|2|40.028|13.003|18.453|43|67|-0.242|0.983|3|0|

## Metadata · all traced windows / 全部跟踪窗口

|Round|Path|Calls|Windows|Union p50 ms|Exclusive p50 ms|Exclusive p95 ms|
|---|---|---|---|---|---|---|
|1|meta_object|120|30|8.561|1.820|4.074|
|1|meta_other|12|3|0.000|0.000|1.687|
|1|meta_tmp|120|30|5.369|0.647|1.612|
|2|meta_object|120|30|8.528|1.730|3.933|
|2|meta_other|4|1|0.000|0.000|0.000|
|2|meta_tmp|120|30|6.450|0.718|1.575|

## Per-node order · median ms / 节点内顺序与中位数

|Round|Windows|Wave|Tmp|Object|Other|Arrival spread|Longest|Span|Span minus longest|Finish spread|Gap to next wave|Non-overlap count|
|---|---|---|---|---|---|---|---|---|---|---|---|---|
|1|27|1|108|0|0|7.114|2.793|10.084|6.264|8.701|-4.926|0|
|1|27|2|0|108|0|5.676|4.082|10.460|4.926|6.187|–|–|
|2|29|1|116|0|0|8.451|3.501|10.837|7.138|9.156|-6.140|0|
|2|29|2|0|116|0|6.745|3.685|9.822|5.410|6.013|–|–|

## Per node · median ms / 节点内时序

|Round|Node|N|Tmp start|Tmp duration|Local gap|Object start|Object duration|Tmp first start|Tmp last start|Object last finish|
|---|---|---|---|---|---|---|---|---|---|---|
|1|1|27|16.724|1.564|3.012|21.309|2.765|27|0|1|
|1|2|27|24.426|2.363|0.443|27.003|2.389|0|8|6|
|1|3|27|22.878|2.307|0.439|26.591|3.742|0|12|9|
|1|4|27|23.530|2.351|0.329|26.827|3.250|0|7|12|
|2|1|29|15.998|1.609|2.959|21.076|3.514|29|0|1|
|2|2|29|22.832|2.499|0.399|27.007|2.370|0|7|7|
|2|3|29|22.888|2.439|0.381|26.797|2.789|0|12|10|
|2|4|29|22.809|2.475|0.353|27.337|2.605|0|11|11|
## Writer B / 入口 B

# RustFS · conditional PUT (ms)

|Layout|Round|Control p50|Control p95|Trace p50|Trace p95|Trace Δ p50 %|Sync windows /30|Calls p50|Union p50|Union at trace p95|
|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|27.800|62.209|41.991|59.250|51.046|30|24.000|19.061|42.872|
|volumes|2|26.735|46.301|39.781|83.945|48.798|30|24.000|18.500|68.524|

## Trace · union within each PUT / 请求内同步区间并集 (ms)

|Layout|Round|fdatasync calls|fsync calls|fdatasync p50|fsync p50|Union p95|Union share p50 %|Sum / union p50|
|---|---|---|---|---|---|---|---|---|
|volumes|1|12.000|12.000|15.660|9.992|42.872|45.626|2.932|
|volumes|2|12.000|12.000|14.959|10.363|51.854|51.456|2.796|

## Control · device and scheduling / 无跟踪的设备与调度窗口

|Layout|Round|Span p50 ms|Block KiB p50|Writes /30|Flushes|Device write ms/op|Weighted ms/ms|Quiet ms/ms|CPU p50 ms|Runqueue p50 ms|Runqueue p95 ms|Throttle ms|Steal %|Quiet steal %|Churn|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|30.412|2136.000|30|90|0.473|0.732|0.009|26.231|23.346|31.481|0.000|0.884|0.354|0|
|volumes|2|29.409|2140.000|30|93|0.525|0.949|0.000|21.113|20.781|37.157|0.000|0.712|0.535|0|

## Control · paired counters / 同窗口关联

|Layout|Round|PUT p95 ms|Wait at p95 ms|CPU at p95 ms|Device writes at p95|Weighted ms at p95|Wait r|Device write ms r|Steal ticks|Quiet steal ticks|
|---|---|---|---|---|---|---|---|---|---|---|
|volumes|1|62.209|17.791|21.532|43|96|0.476|0.860|14|6|
|volumes|2|46.301|15.349|19.138|53|68|0.116|0.799|10|8|

## Metadata · all traced windows / 全部跟踪窗口

|Round|Path|Calls|Windows|Union p50 ms|Exclusive p50 ms|Exclusive p95 ms|
|---|---|---|---|---|---|---|
|1|meta_object|120|30|6.563|1.601|3.455|
|1|meta_other|8|2|0.000|0.000|1.133|
|1|meta_tmp|120|30|4.957|0.893|2.519|
|2|meta_object|120|30|6.118|1.241|2.694|
|2|meta_other|12|3|0.000|0.000|0.241|
|2|meta_tmp|120|30|4.175|0.819|3.060|

## Per-node order · median ms / 节点内顺序与中位数

|Round|Windows|Wave|Tmp|Object|Other|Arrival spread|Longest|Span|Span minus longest|Finish spread|Gap to next wave|Non-overlap count|
|---|---|---|---|---|---|---|---|---|---|---|---|---|
|1|28|1|112|0|0|7.609|2.526|9.800|7.249|8.295|-4.300|0|
|1|28|2|0|112|0|4.835|3.166|7.754|4.044|4.399|–|–|
|2|27|1|108|0|0|9.777|2.359|10.657|9.093|9.678|-4.685|0|
|2|27|2|0|108|0|5.384|3.864|7.220|3.941|4.324|–|–|

## Per node · median ms / 节点内时序

|Round|Node|N|Tmp start|Tmp duration|Local gap|Object start|Object duration|Tmp first start|Tmp last start|Object last finish|
|---|---|---|---|---|---|---|---|---|---|---|
|1|1|28|28.513|2.013|0.524|31.314|2.082|0|11|11|
|1|2|28|19.959|1.329|3.283|27.151|2.503|28|0|3|
|1|3|28|28.883|1.954|0.480|32.327|1.948|0|9|8|
|1|4|28|28.974|1.871|0.419|32.000|1.872|0|8|7|
|2|1|27|30.700|1.571|0.538|32.436|1.805|0|10|12|
|2|2|27|20.241|1.377|4.934|27.936|2.718|27|0|2|
|2|3|27|30.134|1.607|0.465|31.956|1.891|0|9|4|
|2|4|27|30.718|1.797|0.507|32.214|1.687|0|8|9|
