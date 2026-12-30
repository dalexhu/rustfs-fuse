# RustFS · conditional PUT (ms)

|Layout|Round|Control p50|Control p95|Trace p50|Trace p95|Trace Δ p50 %|Sync windows /30|Calls p50|Union p50|Union at trace p95|
|---|---|---|---|---|---|---|---|---|---|---|
|single|1|9.898|15.721|14.398|17.639|45.469|30|4.000|6.353|7.156|
|volumes|1|37.936|49.254|61.103|118.136|61.071|30|24.000|25.093|30.948|
|single|2|10.021|18.143|15.335|19.684|53.030|30|4.000|6.650|10.369|
|volumes|2|38.377|48.834|74.920|175.219|95.224|30|24.000|26.162|56.738|

## Trace · union within each PUT / 请求内同步区间并集 (ms)

|Layout|Round|fdatasync calls|fsync calls|fdatasync p50|fsync p50|Union p95|Union share p50 %|Sum / union p50|
|---|---|---|---|---|---|---|---|---|
|single|1|2.000|2.000|3.317|2.943|10.313|44.123|1.000|
|volumes|1|12.000|12.000|20.779|13.848|46.332|40.373|2.583|
|single|2|2.000|2.000|3.647|2.945|12.156|45.045|1.000|
|volumes|2|12.000|12.000|21.564|13.736|59.966|37.428|2.362|

## Control · device and scheduling / 无跟踪的设备与调度窗口

|Layout|Round|Span p50 ms|Block KiB p50|Writes /30|Flushes|Device write ms/op|Weighted ms/ms|Quiet ms/ms|CPU p50 ms|Runqueue p50 ms|Runqueue p95 ms|Throttle ms|Steal %|Quiet steal %|Churn|
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
|single|1|13.149|16.000|30|0|0.377|0.432|0.022|3.345|0.949|2.493|0.000|0.784|0.000|0|
|volumes|1|40.512|2140.000|30|97|0.423|0.806|0.020|37.707|26.483|42.810|0.000|0.895|0.343|0|
|single|2|11.851|16.000|30|0|0.420|0.471|0.009|3.070|0.870|2.018|0.000|0.336|0.297|0|
|volumes|2|41.146|2132.000|30|84|0.514|0.797|0.012|34.952|27.555|42.872|0.000|0.945|0.243|0|

## Control · paired counters / 同窗口关联

|Layout|Round|PUT p95 ms|Wait at p95 ms|CPU at p95 ms|Device writes at p95|Weighted ms at p95|Wait r|Device write ms r|Steal ticks|Quiet steal ticks|
|---|---|---|---|---|---|---|---|---|---|---|
|single|1|15.721|0.647|7.806|21|8|0.116|0.773|5|0|
|volumes|1|49.254|30.892|45.667|60|52|0.510|0.709|17|7|
|single|2|18.143|0.854|2.798|13|15|0.240|0.863|2|2|
|volumes|2|48.834|20.967|38.392|51|38|0.477|0.809|18|5|

## Sync roles · ms / 同步对象分组

|Layout|Round|Role|Present /30|Calls p50|Union p50|Exclusive p50|Exclusive p95|Exclusive at traced PUT p95|
|---|---|---|---|---|---|---|---|---|
|single|1|meta fdatasync|30|1.000|1.430|1.430|4.036|1.871|
|single|1|object fsync|30|1.000|1.389|1.389|2.527|1.526|
|single|1|other fsync|30|1.000|1.450|1.450|3.262|1.488|
|single|1|tmp fdatasync|30|1.000|1.742|1.684|3.710|2.271|
|volumes|1|meta fdatasync|30|8.000|15.390|5.822|12.234|6.938|
|volumes|1|object fsync|30|4.000|6.369|2.163|4.714|4.134|
|volumes|1|other fsync|30|4.000|1.973|0.003|4.191|0.731|
|volumes|1|part fdatasync|30|4.000|6.869|2.990|6.745|6.745|
|volumes|1|tmp fdatasync|4|0.000|0.000|0.000|2.968|0.000|
|volumes|1|tmp fsync|30|4.000|6.934|1.079|4.987|4.987|
|single|2|meta fdatasync|30|1.000|1.565|1.518|2.645|2.166|
|single|2|object fsync|30|1.000|1.486|1.477|2.466|2.367|
|single|2|other fsync|30|1.000|1.387|1.387|4.144|1.778|
|single|2|tmp fdatasync|30|1.000|2.031|1.909|4.058|4.058|
|volumes|2|meta fdatasync|30|8.000|15.215|7.252|13.582|9.021|
|volumes|2|object fsync|30|4.000|6.917|2.753|7.498|4.801|
|volumes|2|other fsync|30|4.000|0.405|0.000|2.992|0.955|
|volumes|2|part fdatasync|30|4.000|8.622|3.522|11.642|8.650|
|volumes|2|tmp fdatasync|5|0.000|0.000|0.000|3.757|4.700|
|volumes|2|tmp fsync|30|4.000|6.607|1.301|5.516|4.379|

## Modal sync pattern only · p50 ms / 仅保留最常见同步组合

|Layout|Round|N|Meta exclusive|Before first|Between syncs|After last|Object ends last|
|---|---|---|---|---|---|---|---|
|single|1|26|1.409|4.232|1.359|2.352|26|
|volumes|1|26|5.697|15.155|14.235|5.485|26|
|single|2|28|1.518|4.319|1.395|2.447|28|
|volumes|2|25|6.797|16.779|17.819|5.370|25|
